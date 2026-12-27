// Rugby union CUP title engine (built 2026-12-14): Rugby World Cup (men's) + European Rugby Champions Cup (incl. the Heineken Cup era).
// House pattern of union.mjs (which stays untouched -- shared with the live site): recency-weighted ridge ratings on game margins + home edge,
// P(win) = Phi(margin / sigma), Monte-Carlo sim of each edition's real format, match settings tuned on the FIRST half of the editions only.
//   RWC: team strength from ALL men's test matches (ESPN: World Cup, Six Nations, Rugby Championship/Tri Nations, test matches 2015+, Nations
//        Championship 2026; Wikipedia raw wikitext: mid-year + end-of-year internationals 2000-26 and the 48 'History of rugby union matches
//        between X and Y' pages for the pre-2004 tours). Home edge only when the venue is in that team's country (World Cup: the host).
//   ECC: club strength from URC + Premiership + Top 14 + Champions Cup + Challenge Cup (ESPN), one rating scale linked by the European games.
// Cache: %TEMP%/pro_bp_cache/rugbycups (union.mjs's caches for urc/premrugby/top14 are READ, never written). NO KALSHI / POLYMARKET / sportsbook
// sites; prices only as typed by the user (--book or the FanDuel board below).
//   node rugbycups.mjs <rwc|ecc> check | backtest | dump (ecc only) | live [--sims N] [--book "Team:+250,..."] [--export file (ecc)]
import fs from 'node:fs'; import os from 'node:os'; import path from 'node:path'; import {rankRows, score as tierScore, cutLabel} from './tiers.mjs';

const [comp, mode = 'live', ...rest] = process.argv.slice(2);
if (!['rwc', 'ecc'].includes(comp)) { console.log('usage: node rugbycups.mjs <rwc|ecc> [check|backtest|live] [--sims N] [--book "Team:+250,..."]'); process.exit(1); }
const arg = k => { const i = rest.indexOf(k); return i >= 0 ? rest[i + 1] : null; };
const CACHE = path.join(os.tmpdir(), 'pro_bp_cache', 'rugbycups'), SHARED = path.join(os.tmpdir(), 'pro_bp_cache'); fs.mkdirSync(path.join(CACHE, 'wp'), {recursive: true});
const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36', WUA = 'RugbyBlueprintResearch/1.0 (personal research script)';
const sleep = ms => new Promise(r => setTimeout(r, ms));
const mean = a => a.length ? a.reduce((s, v) => s + v, 0) / a.length : NaN;
const NOW = new Date().toLocaleDateString('en-CA'), today = process.env.BP_TODAY || NOW, TODAY_Y = +NOW.slice(0, 4);
const NSIM = +(arg('--sims') || 20000);
const ts = d => Date.parse(d + 'T12:00:00Z'), addDays = (d, n) => new Date(ts(d) + n * 864e5).toISOString().slice(0, 10);

// ---------- fetch + cache ----------
async function getJSON(url, file, ttlH, alt) {
  const f = path.join(CACHE, file); fs.mkdirSync(path.dirname(f), {recursive: true});
  if (fs.existsSync(f) && (ttlH === Infinity || Date.now() - fs.statSync(f).mtimeMs < ttlH * 3600e3)) { try { return JSON.parse(fs.readFileSync(f, 'utf8')); } catch {} }
  if (alt && ttlH === Infinity && fs.existsSync(alt)) { try { const j = JSON.parse(fs.readFileSync(alt, 'utf8')); fs.writeFileSync(f, JSON.stringify(j)); return j; } catch {} }   // union.mjs cache, read only
  for (let a = 0; a < 4; a++) {
    try { const r = await fetch(url, {headers: {'User-Agent': UA}, signal: AbortSignal.timeout(60e3)});
      if (r.ok) { const j = await r.json(); fs.writeFileSync(f, JSON.stringify(j)); return j; } if (r.status === 404) return null; } catch {}
    await sleep(1500 * (a + 1));
  }
  return fs.existsSync(f) ? JSON.parse(fs.readFileSync(f, 'utf8')) : null;
}
async function wikitext(t) {   // Wikipedia raw wikitext, cached forever (polite: one request every ~2 s)
  const f = path.join(CACHE, 'wp', t.replace(/[^\w\-]+/g, '_') + '.json');
  if (fs.existsSync(f)) return JSON.parse(fs.readFileSync(f, 'utf8'));
  for (let a = 0; a < 5; a++) {
    await sleep(2200);
    try { const r = await fetch('https://en.wikipedia.org/w/api.php?action=parse&format=json&prop=wikitext&redirects=1&page=' + encodeURIComponent(t), {headers: {'User-Agent': WUA}, signal: AbortSignal.timeout(60e3)});
      const s = await r.text(); let j; try { j = JSON.parse(s); } catch { await sleep(15000 * (a + 1)); continue; }
      const out = j.parse ? {title: j.parse.title, w: j.parse.wikitext['*']} : {missing: true}; fs.writeFileSync(f, JSON.stringify(out)); return out; } catch { await sleep(5000); }
  }
  return {missing: true, err: true};
}

// ---------- ESPN ----------
const SITE = id => `https://site.api.espn.com/apis/site/v2/sports/rugby/${id}`, CORE = id => `https://sports.core.api.espn.com/v2/sports/rugby/leagues/${id}`;
const UNION_DIR = {270557: 'urc', 267979: 'premrugby', 270559: 'top14'};
function tries(det, H, A) {   // copied from union.mjs: tries from the play list, trusted only when the scoring plays add up to the score
  if (!det?.length) return null;
  const pts = {[H.id]: 0, [A.id]: 0}, tr = {[H.id]: 0, [A.id]: 0};
  for (const x of det) { const t = x.team?.id, k = x.type?.text; if (!(t in pts)) continue;
    if (k === 'try') { tr[t]++; pts[t] += 5; } else if (k === 'penalty try') { tr[t]++; pts[t] += 7; } else if (k === 'conversion') pts[t] += 2; else if (k === 'penalty goal' || k === 'drop goal') pts[t] += 3; }
  return Math.abs(pts[H.id] - +H.score) <= 2 && Math.abs(pts[A.id] - +A.score) <= 2 ? [tr[H.id], tr[A.id]] : null;
}
const scored = x => x != null && x !== '';
function parseEv(e, lg) {
  const c = e.competitions?.[0]; if (!c || !e.date) return null;
  const H = c.competitors?.find(x => x.homeAway === 'home'), A = c.competitors?.find(x => x.homeAway === 'away'); if (!H || !A) return null;
  const st = c.status?.type || e.status?.type || {}, fin = !!st.completed && scored(H.score) && scored(A.score), ad = c.venue?.address || {}, tr = fin ? tries(c.details, H, A) : null;
  return {eid: e.id, lg, d: e.date.slice(0, 10), t: e.date, hid: H.team.id, aid: A.team.id, hN: H.team.displayName, aN: A.team.displayName, hs: fin ? +H.score : null, as: fin ? +A.score : null,
    fin, ven: c.venue?.id || c.venue?.fullName || '', vtxt: [c.venue?.fullName, ad.city, ad.state, ad.country].filter(Boolean).join(', '), head: c.notes?.[0]?.headline || '', ht: tr?.[0] ?? null, at: tr?.[1] ?? null, Y: e.season?.year};
}
function parseSum(j, eid, lg) {
  const c = j?.header?.competitions?.[0]; if (!c || !c.date) return null;
  const H = c.competitors?.find(x => x.homeAway === 'home'), A = c.competitors?.find(x => x.homeAway === 'away'); if (!H || !A) return null;
  const st = c.status?.type || {}, fin = (!!st.completed || st.name === 'STATUS_FINAL') && scored(H.score) && scored(A.score), v = j.gameInfo?.venue, ad = v?.address || {};
  return {eid, lg, d: c.date.slice(0, 10), t: c.date, hid: H.team.id, aid: A.team.id, hN: H.team.displayName, aN: A.team.displayName, hs: fin ? +H.score : null, as: fin ? +A.score : null,
    fin, ven: v?.id || v?.fullName || '', vtxt: [v?.fullName, ad.city, ad.state, ad.country].filter(Boolean).join(', '), head: '', ht: null, at: null, Y: j.header.season?.year};
}
async function espn(id, years, gapSeasons = []) {
  const ev = new Map(), ud = UNION_DIR[id];
  for (const cy of years) {
    const j = await getJSON(`${SITE(id)}/scoreboard?dates=${cy}&limit=1000`, `${id}/sb${cy}.json`, cy < TODAY_Y ? Infinity : 6, ud && path.join(SHARED, ud, `sb${cy}.json`));
    for (const e of j?.events || []) { const g = parseEv(e, id); if (g) ev.set(g.eid, g); }
  }
  for (const Y of gapSeasons) {   // ESPN's calendar-year scoreboard misses some events (Champions Cup 2013): fill from the core event list
    const live = Y >= TODAY_Y, core = await getJSON(`${CORE(id)}/seasons/${Y}/types/1/events?limit=1000`, `${id}/core${Y}.json`, live ? 6 : Infinity, ud && path.join(SHARED, ud, `core${Y}.json`));
    for (const it of core?.items || []) { const eid = it.$ref?.match(/events\/(\d+)/)?.[1]; if (!eid || ev.has(eid)) continue;
      const j = await getJSON(`${SITE(id)}/summary?event=${eid}`, `${id}/ev${eid}.json`, live ? 6 : Infinity, ud && path.join(SHARED, ud, `ev${eid}.json`)), g = j && parseSum(j, eid, id); if (g) ev.set(eid, g); }
  }
  return [...ev.values()].sort((x, y) => x.t.localeCompare(y.t));
}

// ---------- nations ----------
const CODES = {NZL: 'New Zealand', NZ: 'New Zealand', AUS: 'Australia', RSA: 'South Africa', SAF: 'South Africa', ENG: 'England', FRA: 'France', IRE: 'Ireland', IRL: 'Ireland', WAL: 'Wales', SCO: 'Scotland',
  ARG: 'Argentina', ITA: 'Italy', FIJ: 'Fiji', SAM: 'Samoa', WSM: 'Samoa', TON: 'Tonga', JPN: 'Japan', JAP: 'Japan', GEO: 'Georgia', CAN: 'Canada', USA: 'USA', ROM: 'Romania', ROU: 'Romania', URU: 'Uruguay',
  NAM: 'Namibia', POR: 'Portugal', ESP: 'Spain', RUS: 'Russia', CHI: 'Chile', CHL: 'Chile', HKG: 'Hong Kong', ZIM: 'Zimbabwe', CIV: "Ivory Coast", KOR: 'South Korea', NED: 'Netherlands', BEL: 'Belgium',
  GER: 'Germany', BRA: 'Brazil', KEN: 'Kenya', PAR: 'Paraguay', MAR: 'Morocco', TUN: 'Tunisia', UGA: 'Uganda', SUI: 'Switzerland', POL: 'Poland', CZE: 'Czech Republic', SWE: 'Sweden', UKR: 'Ukraine',
  MDA: 'Moldova', SRB: 'Serbia', CRO: 'Croatia', LTU: 'Lithuania', MLT: 'Malta', ISR: 'Israel', TPE: 'Chinese Taipei', SIN: 'Singapore', SGP: 'Singapore', MAS: 'Malaysia', SRI: 'Sri Lanka', CHN: 'China',
  PHI: 'Philippines', COL: 'Colombia', MEX: 'Mexico', VEN: 'Venezuela', PER: 'Peru', ZAM: 'Zambia', BOT: 'Botswana', SEN: 'Senegal', MAD: 'Madagascar', ALG: 'Algeria', PNG: 'Papua New Guinea', COK: 'Cook Islands',
  NIU: 'Niue', TAH: 'Tahiti', KAZ: 'Kazakhstan', UAE: 'United Arab Emirates', TRI: 'Trinidad and Tobago', JAM: 'Jamaica', BER: 'Bermuda', CAY: 'Cayman Islands', GUY: 'Guyana', BAH: 'Bahamas', DEN: 'Denmark',
  NOR: 'Norway', FIN: 'Finland', AUT: 'Austria', HUN: 'Hungary', SLO: 'Slovenia', BUL: 'Bulgaria', LAT: 'Latvia', EST: 'Estonia', LUX: 'Luxembourg', AND: 'Andorra', MON: 'Monaco', GRE: 'Greece', CYP: 'Cyprus',
  TUR: 'Turkey', BIH: 'Bosnia and Herzegovina', ARM: 'Armenia', AZE: 'Azerbaijan', SOV: 'Soviet Union', URS: 'Soviet Union', TCH: 'Czechoslovakia', YUG: 'Yugoslavia', FRG: 'Germany', GDR: 'East Germany'};
const ALIAS = {'united states of america': 'USA', 'united states': 'USA', 'usa': 'USA', 'western samoa': 'Samoa', 'manu samoa': 'Samoa', "côte d'ivoire": 'Ivory Coast', "cote d'ivoire": 'Ivory Coast',
  'korea': 'South Korea', 'republic of korea': 'South Korea', 'turkiye': 'Turkey', 'türkiye': 'Turkey', 'czechia': 'Czech Republic', 'ussr': 'Soviet Union', 'hong kong china': 'Hong Kong', 'hong kong, china': 'Hong Kong'};
const NOTNAT = /barbarian|lions|\bxv\b|invitational|islanders|world|\ba$|selection|emerging|ma[oā]ori|junior|\bu-?\d\d|under|president|classic|legends|nomads|anzac|south sea|development|students|universit|\bwomen|sevens|7s\b/i;
function nat(name) {
  if (!name) return null; const s = name.replace(/\s+/g, ' ').trim(); if (!s || NOTNAT.test(s)) return null;
  if (CODES[s.toUpperCase()]) return CODES[s.toUpperCase()];
  return ALIAS[s.toLowerCase()] || s;
}
// country of a venue from its text (ESPN 'stadium, city, state'; Wikipedia stadium cell). Ordered: specific names first.
const VENUES = [['Canada', /hamilton, ontario|victoria, british/i], ['Scotland', /perth, scotland/i], ['Argentina', /santiago del estero/i], ['USA', /georgia, us|kennesaw|atlanta/i],
  ['New Zealand', /new zealand|auckland|wellington|christchurch|dunedin|hamilton|napier|eden park|carisbrook|lancaster park|athletic park|forsyth barr|waikato|westpac|sky stadium|nelson|new plymouth|invercargill|rotorua|whangarei|palmerston north|north harbour|wanganui|timaru|masterton|gisborne|tauranga|mclean park/i],
  ['Australia', /australia|sydney|brisbane|melbourne|perth|adelaide|canberra|ballymore|lang park|suncorp|darwin|gold coast|townsville|cricket ground|docklands|etihad|optus|robina|parramatta|gosford|hobart|concord oval|bruce stadium|marvel stadium|aami park|cbus/i],
  ['South Africa', /south africa|johannesburg|pretoria|cape town|durban|bloemfontein|port elizabeth|gqeberha|east london|ellis park|loftus|newlands|kings park|free state|boet erasmus|nelspruit|mbombela|polokwane|rustenburg|kimberley|potchefstroom|soweto|fnb stadium|cape town stadium/i],
  ['Wales', /wales|cardiff|swansea|llanelli|wrexham|newport|arms park|millennium stadium|principality|bridgend|neath|pontypridd|parc y scarlets|racecourse|st helen|stradey/i],
  ['Scotland', /scotland|edinburgh|murrayfield|glasgow|aberdeen|kilmarnock|hampden|scotstoun|pittodrie|inverness|rugby park|mcdiarmid/i],
  ['Ireland', /ireland|dublin|lansdowne|aviva|croke park|belfast|ravenhill|kingspan|limerick|thomond|cork|musgrave|galway|donnybrook/i],
  ['England', /england|twickenham|london|leicester|gloucester|bristol|wembley|manchester|newcastle upon tyne|kingsholm|welford road|otley|huddersfield|sandy park|exeter|\bbath\b|northampton|milton keynes|brighton|coventry|birmingham|leeds|sunderland|richmond|crystal palace|elland road|stadium mk|ashton gate|st james|leicester/i],
  ['France', /france|paris|toulouse|nantes|lyon|marseille|bordeaux|lille|montpellier|\bnice\b|saint-[eé]tienne|\blens\b|grenoble|clermont|brive|bayonne|biarritz|perpignan|b[eé]ziers|colombes|stade de france|parc des princes|la rochelle|toulon|strasbourg|le havre|rennes|\btours\b|\bpau\b|agen|narbonne|auxerre|\bdax\b|limoges|annecy|valence|chamb[eé]ry|\bmetz\b|nancy|reims|lorient|vannes|brest|caen|amiens|besan[cç]on|villeneuve-d'ascq/i],
  ['Argentina', /argentina|buenos aires|mendoza|rosario|tucum|c[oó]rdoba|salta|santa fe|san juan|la plata|v[eé]lez|ferro carril|amalfitani|mar del plata|neuqu|resistencia|bah[ií]a blanca|paran[aá]/i],
  ['Italy', /italy|italia|\brome\b|\broma\b|padova|padua|treviso|milan|genoa|rovigo|l.aquila|catania|brescia|naples|napoli|florence|firenze|ascoli|prato|calvisano|biella|udine|parma|bologna|monza|reggio|ancona|benevento|verona|trieste|piacenza|modena|bergamo|lecce|bari|perugia|palermo|stadio olimpico|flaminio|monigo|san siro|cesena|como|asti|viadana|cremona|vicenza/i],
  ['Fiji', /fiji|suva|lautoka|nadi|labasa|churchill park/i], ['Samoa', /samoa|apia/i], ['Tonga', /tonga|nuku/i],
  ['Japan', /japan|tokyo|osaka|yokohama|nagoya|fukuoka|sapporo|kobe|kumamoto|oita|kamaishi|shizuoka|toyota|chichibu|hanazono|kyoto|sendai|niigata|kagoshima|hiroshima/i],
  ['Georgia', /georgia|tbilisi|batumi|kutaisi|rustavi/i],
  ['Canada', /canada|vancouver|toronto|ottawa|edmonton|calgary|langford|kingston|winnipeg|halifax|montreal|burnaby|markham|st\. john|saskatoon|regina/i],
  ['USA', /united states|\busa\b|california|san diego|los angeles|carson|chicago|houston|new york|new jersey|harrison|philadelphia|sacramento|denver|glendale|colorado|salt lake|utah|seattle|washington|san francisco|boston|dallas|texas|florida|san jose|soldier field|frisco|commerce city|infinity park|nashville|columbus|hartford|charlotte|pennsylvania|illinois|ohio|virginia|maryland|arizona|nevada|las vegas|oregon|portland|minnesota|missouri|kansas|wisconsin|indiana|tennessee|carolina/i],
  ['Romania', /romania|bucharest|bucure|constan|timi|cluj|bra[sș]ov|baia mare|arcul de triumf|ia[sș]i/i], ['Uruguay', /uruguay|montevideo|charr[uú]a|maldonado|punta del este/i],
  ['Namibia', /namibia|windhoek/i], ['Portugal', /portugal|lisbon|lisboa|porto|coimbra|jamor|estoril|braga/i],
  ['Spain', /spain|españa|madrid|barcelona|valladolid|sevill|seville|valencia|bilbao|m[aá]laga|san sebasti|alcobendas|santander|oviedo|zamora|badajoz|murcia/i],
  ['Russia', /russia|moscow|krasnoyarsk|sochi|kaliningrad|kazan|zelenograd/i], ['Chile', /chile|santiago|valpara|vi[nñ]a del mar|concepci|temuco|la pintana/i],
  ['Hong Kong', /hong kong|so kon po|kowloon/i], ['Zimbabwe', /zimbabwe|harare|bulawayo/i]];
const venueCountry = s => { if (!s) return null; for (const [c, re] of VENUES) if (re.test(s)) return c; return null; };

// ---------- wikitext parsing ----------
const unlink = s => s.replace(/\[\[(?:[^\]|]*\|)?([^\]]*)\]\]/g, '$1');
const MON = {january: 1, february: 2, march: 3, april: 4, may: 5, june: 6, july: 7, august: 8, september: 9, october: 10, november: 11, december: 12};
const iso = (y, m, d) => `${y}-${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
function parseDate(s) {
  if (!s) return null; let m;
  if ((m = s.match(/\{\{\s*(?:dts|start date|date)\s*\|\s*(?:format=[^|]*\|\s*)?(\d{4})\s*\|\s*(\d{1,2})\s*\|\s*(\d{1,2})/i))) return iso(m[1], m[2], m[3]);
  const t = unlink(s);
  if ((m = t.match(/(\d{1,2})\s+(january|february|march|april|may|june|july|august|september|october|november|december)\s+(\d{4})/i))) return iso(m[3], MON[m[2].toLowerCase()], m[1]);
  if ((m = t.match(/(january|february|march|april|may|june|july|august|september|october|november|december)\s+(\d{1,2}),?\s+(\d{4})/i))) return iso(m[3], MON[m[1].toLowerCase()], m[2]);
  if ((m = t.match(/(\d{4})-(\d{2})-(\d{2})/))) return iso(m[1], m[2], m[3]);
  return null;
}
// a team cell: exactly one {{ru|X}} flag and nothing else (a 'name=England XV' or trailing 'XV' = not a test)
function teamCell(s) {
  if (!s) return undefined;
  const re = /\{\{\s*ru(?:-rt|t)?\s*\|([^}]*)\}\}/gi, all = [...s.matchAll(re)]; if (all.length !== 1) return undefined;
  const parts = all[0][1].split('|').map(x => x.trim()), named = parts.find(x => /^name\s*=/.test(x));
  const restTxt = unlink(s.replace(all[0][0], '')).replace(/<ref[^>]*\/>|<ref[\s\S]*?<\/ref>|'''|''|\(c\)|<[^>]+>/g, '').trim();
  if (restTxt && /\bxv\b|\ba\b|u-?\d\d|select|invitat/i.test(restTxt)) return null;
  if (named && NOTNAT.test(named)) return null;
  return nat(parts[0]);
}
function templates(w, name) {   // bodies of every {{name ...}} template (brace-matched)
  const out = [], re = new RegExp('\\{\\{\\s*' + name + '\\b', 'gi'); let m;
  while ((m = re.exec(w))) { let i = m.index, depth = 0;
    for (; i < w.length - 1; i++) { if (w[i] === '{' && w[i + 1] === '{') { depth++; i++; } else if (w[i] === '}' && w[i + 1] === '}') { depth--; i++; if (!depth) break; } }
    out.push(w.slice(m.index, i + 1)); }
  return out;
}
const field = (b, k) => { const m = b.match(new RegExp('\\|\\s*' + k + '\\s*=([\\s\\S]*?)(?=\\n\\s*\\||\\}\\}\\s*$)', 'i')); return m ? m[1].trim() : null; };
const SCORE = /(\d{1,3})\s*[–\-−—]\s*(\d{1,3})/;
const ent = w => w.replace(/&ndash;|&#8211;|&mdash;/g, '–').replace(/&nbsp;|&#160;/g, ' ');
function rugbyboxes(w, src) {
  const out = []; w = ent(w);
  for (const b of templates(w, 'rugbybox')) {
    const d = parseDate(field(b, 'date')), h = teamCell(field(b, 'home') ?? field(b, 'team1')), a = teamCell(field(b, 'away') ?? field(b, 'team2')), sc = unlink(field(b, 'score') || '').match(SCORE);
    if (!d || !h || !a || !sc || h === a) continue;
    out.push({d, h, a, hs: +sc[1], as: +sc[2], vc: venueCountry(unlink(field(b, 'stadium') || '')), src, def: 'home'});
  }
  return out;
}
function tableRows(w) {   // wikitable rows -> arrays of cell strings (attributes stripped)
  const rows = [];
  for (const chunk of w.split(/\n\|-[^\n]*/)) {
    const cells = [];
    for (const line of chunk.split('\n')) { if (!/^[|!]/.test(line) || /^\{\||^\|\}|^\|\+/.test(line)) continue;
      for (let c of line.slice(1).split(/\|\||!!/)) { const am = c.match(/^([^|[{]*=[^|[{]*)\|(?!\|)([\s\S]*)$/); if (am) c = am[2]; cells.push(c.trim()); } }
    if (cells.length) rows.push(cells);
  }
  return rows;
}
function pairPage(w, A, B, src) {   // 'History of rugby union matches between A and B': rows date | venue | score (home first) | winner | ...
  const out = [], st = {rows: 0, ok: 0, bad: 0};
  for (const r of tableRows(ent(w))) {
    const di = r.findIndex(c => parseDate(c)), si = r.findIndex(c => /^\s*\d{1,3}\s*[–\-−—]\s*\d{1,3}\s*$/.test(unlink(c).replace(/'''/g, '')));
    if (di < 0 || si < 0) continue; st.rows++;
    if (r.some(c => /name\s*=[^}]*(xv|u-?\d\d)/i.test(c))) continue;   // not a test (XV side)
    const d = parseDate(r[di]), sc = unlink(r[si]).match(SCORE), x = +sc[1], y = +sc[2];
    const fl = r.map((c, i) => [i, teamCell(c)]).filter(([, t]) => t !== undefined);
    if (fl.some(([, t]) => t === null)) continue;
    const before = fl.filter(([i]) => i < si), after = fl.filter(([i]) => i > si);
    if (before.length && after.length) {   // home | score | away layout
      const h = before[before.length - 1][1], a = after[0][1], vc = venueCountry(unlink(r.filter((_, i) => i !== di && i !== si && !fl.some(([j]) => j === i)).join(' ')));
      if (h && a && h !== a) { out.push({d, h, a, hs: x, as: y, vc, src, def: 'home'}); st.ok++; } continue;
    }
    const draw = r.some(c => /draw/i.test(c)), win = fl.length ? fl[fl.length - 1][1] : null;
    if (!draw && (!win || (win !== A && win !== B))) { st.bad++; continue; }
    const vc = venueCountry(unlink(r[si - 1] || '')), other = t => t === A ? B : A;
    if (vc === A || vc === B) {   // venue in one team's country: score is home-away
      const h = vc, a = other(vc);
      if (!draw && ((x > y && win !== h) || (x < y && win !== a))) { st.bad++; continue; }
      if (draw && x !== y) { st.bad++; continue; }
      out.push({d, h, a, hs: x, as: y, vc, src, def: 'home'}); st.ok++;
    } else {   // neutral (or unknown venue): orient by the winner
      if (draw) out.push({d, h: A, a: B, hs: x, as: y, vc, src, def: 'neutral'});
      else out.push({d, h: win, a: other(win), hs: Math.max(x, y), as: Math.min(x, y), vc, src, def: 'neutral'});
      st.ok++;
    }
  }
  return {out, st};
}
const PAIRS = ['Ireland|South Africa', 'South Africa|Wales', 'New Zealand|South Africa', 'France|New Zealand', 'England|New Zealand', 'England|South Africa', 'Ireland|New Zealand', 'New Zealand|Scotland',
  'New Zealand|Wales', 'Australia|New Zealand', 'Scotland|South Africa', 'France|South Africa', 'Italy|New Zealand', 'Argentina|New Zealand', 'Australia|South Africa', 'Italy|South Africa', 'Argentina|South Africa',
  'England|France', 'Australia|England', 'Argentina|England', 'Australia|Wales', 'Argentina|Australia', 'England|Scotland', 'England|Wales', 'Australia|Scotland', 'England|Ireland', 'Australia|Ireland',
  'Australia|France', 'England|Italy', 'Australia|Italy', 'Australia|Fiji', 'Argentina|France', 'Argentina|Ireland', 'Argentina|Wales', 'Italy|Wales', 'France|Wales', 'Scotland|Wales', 'Ireland|Wales',
  'France|Scotland', 'Ireland|Italy', 'France|Ireland', 'France|Italy', 'Ireland|Scotland', 'Fiji|Wales', 'Argentina|Scotland', 'Argentina|Italy', 'Italy|Scotland', 'Fiji|Samoa'];

// ---------- ratings (union.mjs pattern: weighted ridge on capped margins, Gauss-Seidel; home edge same-region Hs / travelling Hi) ----------
// g.e: 0 neutral, 1 = h is at home vs a same-region visitor, 2 = h at home vs a travelling visitor
function fit(G, asOf, P, winDays) {
  const t0 = ts(asOf), lo = t0 - winDays * 864e5, sel = [];
  for (const g of G) { if (g.ts >= t0) break; if (g.fin && g.ts >= lo) sel.push(g); }
  const id = new Map(), tk = [], n = sel.length, hI = new Int32Array(n), aI = new Int32Array(n), w = new Float64Array(n), m = new Float64Array(n), ty = new Uint8Array(n);
  sel.forEach((g, i) => { for (const t of [g.h, g.a]) if (!id.has(t)) { id.set(t, tk.length); tk.push(t); }
    hI[i] = id.get(g.h); aI[i] = id.get(g.a); w[i] = Math.pow(0.5, (t0 - g.ts) / 864e5 / P.half); m[i] = Math.max(-P.cap, Math.min(P.cap, g.hs - g.as)); ty[i] = g.e; });
  const K = tk.length, start = new Int32Array(K + 1), gp = new Int32Array(K);
  for (let i = 0; i < n; i++) { gp[hI[i]]++; gp[aI[i]]++; }
  for (let t = 0; t < K; t++) start[t + 1] = start[t] + gp[t];
  const adj = new Int32Array(2 * n), fill = start.slice(0, K);
  for (let i = 0; i < n; i++) { adj[fill[hI[i]]++] = i; adj[fill[aI[i]]++] = i; }
  const r = new Float64Array(K); let Hs = 3, Hi = 4;
  for (let it = 0; it < 40; it++) {
    for (let t = 0; t < K; t++) { let den = P.lam, num = 0;
      for (let k = start[t]; k < start[t + 1]; k++) { const i = adj[k], e = ty[i] === 0 ? 0 : ty[i] === 2 ? Hi : Hs;
        if (hI[i] === t) num += w[i] * (m[i] - e + r[aI[i]]); else num += w[i] * (-(m[i] - e) + r[hI[i]]); den += w[i]; }
      r[t] = num / den; }
    let mu = 0; for (let t = 0; t < K; t++) mu += r[t]; mu /= K || 1; for (let t = 0; t < K; t++) r[t] -= mu;
    let ss = 0, ws = 0, si = 0, wi = 0;
    for (let i = 0; i < n; i++) { if (!ty[i]) continue; const res = m[i] - (r[hI[i]] - r[aI[i]]); if (ty[i] === 2) { si += w[i] * res; wi += w[i]; } else { ss += w[i] * res; ws += w[i]; } }
    Hi = wi > 3 ? si / wi : Hi; Hs = ws > 3 ? ss / ws : Hi;
  }
  return {r: new Map(tk.map((t, i) => [t, r[i]])), gp: new Map(tk.map((t, i) => [t, gp[i]])), Hs, Hi};
}
function erf(x) { const t = 1 / (1 + 0.3275911 * Math.abs(x)), y = 1 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * Math.exp(-x * x); return x >= 0 ? y : -y; }
const Phi = x => 0.5 * (1 + erf(x / Math.SQRT2));
const edgeOf = (M, e) => e === 2 ? M.Hi : e === 1 ? M.Hs : 0;
const pm = (M, h, a, e) => (M.r.get(h) ?? 0) - (M.r.get(a) ?? 0) + edgeOf(M, e);
const LLf = (p, y) => -(y * Math.log(Math.max(p, 1e-6)) + (1 - y) * Math.log(Math.max(1 - p, 1e-6)));
const randn = () => { let u = 0, v = 0; while (!u) u = Math.random(); while (!v) v = Math.random(); return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v); };
const pois = lam => { const L0 = Math.exp(-lam); let k = 0, p = 1; do { k++; p *= Math.random(); } while (p > L0); return k - 1; };
let TRYMED = new Map(), TRYMU = 3;
function buildTry(G) { const by = new Map(), all = [];
  for (const g of G) if (g.fin && g.ht != null) for (const [p, t] of [[g.hs, g.ht], [g.as, g.at]]) { if (!by.has(p)) by.set(p, []); by.get(p).push(t); all.push(t); }
  TRYMED = new Map([...by].map(([p, a]) => [p, a.sort((x, y) => x - y)[a.length >> 1]])); TRYMU = mean(all) || 3; }
const estT = p => TRYMED.get(p) ?? Math.round(p / 7);
const trOf = g => g.ht != null ? [g.ht, g.at] : [estT(g.hs), estT(g.as)];

// ---------- pools, tables, brackets ----------
function components(games) {   // pools = connected groups of the pool-stage fixtures
  const par = new Map(), f = x => { while (par.get(x) !== x) { par.set(x, par.get(par.get(x))); x = par.get(x); } return x; };
  for (const g of games) for (const t of [g.h, g.a]) if (!par.has(t)) par.set(t, t);
  for (const g of games) par.set(f(g.h), f(g.a));
  const by = new Map(); for (const t of par.keys()) { const r = f(t); if (!by.has(r)) by.set(r, []); by.get(r).push(t); }
  return [...by.values()].map(a => a.sort()).sort((x, y) => x[0].localeCompare(y[0]));
}
// scheme: w2 (2 a win, 1 a draw), w3 (3/2/1), bp (4/2/0 + try bonus 4+ + losing bonus <= 7)
function addRes(T, h, a, hs, as, ht, at, scheme) {
  const H = T.get(h), A = T.get(a); if (!H || !A) return;
  H.gp++; A.gp++; H.pf += hs; H.pa += as; A.pf += as; A.pa += hs; H.tf += ht; H.ta += at; A.tf += at; A.ta += ht;
  if (scheme === 'bp') { if (ht >= 4) H.pts++; if (at >= 4) A.pts++; if (hs > as && hs - as <= 7) A.pts++; if (as > hs && as - hs <= 7) H.pts++; }
  const W = scheme === 'w2' ? [2, 1, 0] : scheme === 'w3' ? [3, 2, 1] : [4, 2, 0];
  if (hs > as) { H.pts += W[0]; A.pts += W[2]; H.w++; } else if (hs < as) { A.pts += W[0]; H.pts += W[2]; A.w++; } else { H.pts += W[1]; A.pts += W[1]; }
  H.res.set(a, (H.res.get(a) || 0) + hs - as); A.res.set(h, (A.res.get(h) || 0) + as - hs);
}
const blankT = teams => new Map(teams.map(t => [t, {t, pts: 0, pf: 0, pa: 0, tf: 0, ta: 0, w: 0, gp: 0, res: new Map()}]));
function order(rows) {   // points, head-to-head (2-way ties), points difference, tries, points for
  return rows.slice().sort((x, y) => y.pts - x.pts || (rows.filter(r => r.pts === x.pts).length === 2 && x.res.has(y.t) ? Math.sign(-(x.res.get(y.t) || 0)) : 0)
    || (y.pf - y.pa) - (x.pf - x.pa) || y.tf - x.tf || y.pf - x.pf);
}
const xorder = rows => rows.slice()   // across pools, and within a Champions Cup pool (EPCR: points difference before head-to-head)
  .sort((x, y) => y.pts - x.pts || (y.pf - y.pa) - (x.pf - x.pa) || y.tf - x.tf || y.pf - x.pf);   // across pools
// actual knock-out games -> bracket tree (two-legged ties merged, bronze final skipped); leaves = teams
function buildTree(ko) {
  const ties = [];
  for (const g of ko.filter(g => g.fin)) { const t = ties.find(x => x.pair === [g.h, g.a].sort().join('|') && Math.abs(g.ts - x.games[0].ts) < 15 * 864e5);
    if (t) t.games.push(g); else ties.push({pair: [g.h, g.a].sort().join('|'), games: [g]}); }
  const cur = new Map(), lost = new Set(); let root = null;
  for (const t of ties) { const g = t.games[0];
    if (lost.has(g.h) && lost.has(g.a)) continue;   // third-place play-off
    let sh = 0; for (const x of t.games) sh += x.h === g.h ? x.hs - x.as : x.as - x.hs;
    let w = sh > 0 ? g.h : sh < 0 ? g.a : null;
    if (!w) { const last = t.games[t.games.length - 1]; w = last.wonBy || (last.hs >= last.as ? last.h : last.a); }
    const node = {k: [cur.get(g.h) || {team: g.h}, cur.get(g.a) || {team: g.a}], legs: t.games.length, g, win: w};
    cur.set(g.h, node); cur.set(g.a, node); lost.add(w === g.h ? g.a : g.h); root = node; }
  return root;
}
const leaves = n => n.team ? [n.team] : n.slot ? [n.slot] : n.k.flatMap(leaves);
// finish classes from a finished bracket: W champion, F runner-up, SF, QF, R16 (by the depth of the round lost), P pool exit, N absent
const CLS = ['W', 'F', 'SF', 'QF', 'R16', 'R32'];
function finishClass(root, poolTeams) {
  const m = new Map(poolTeams.map(t => [t, 'P']));
  const go = (n, d) => { if (n.team) return; const w0 = n.k[0].team ?? n.k[0].win, w1 = n.k[1].team ?? n.k[1].win; m.set(n.win === w0 ? w1 : w0, CLS[d + 1] || 'P'); n.k.forEach(k => go(k, d + 1)); };
  go(root, 0); m.set(root.win, 'W'); return m;
}
function playTree(n, ctx) { if (n.team) return n.team; if (n.slot) return ctx.slot(n.slot); const x = playTree(n.k[0], ctx), y = playTree(n.k[1], ctx); return ctx.match(x, y, n); }
function koWin(M, P, x, y, e, legs) {   // e: edge type for x hosting (negative = y hosts); legs 2 = home-and-away tie (edges cancel)
  const d = (M.r.get(x) ?? 0) - (M.r.get(y) ?? 0);
  const p = legs === 2 ? Phi(Math.SQRT2 * d / P.sig) : Phi((d + (e > 0 ? edgeOf(M, e) : e < 0 ? -edgeOf(M, -e) : 0)) / P.sig);
  return Math.random() < p ? x : y;
}
function simPool(T, M, P, left, scheme) {   // play the unplayed pool games once
  for (const g of left) { const x = Math.round(pm(M, g.h, g.a, g.e) + P.sig * randn()), ht = pois(Math.max(0.15, TRYMU + x / 14)), at = pois(Math.max(0.15, TRYMU - x / 14)), lo = Math.max(3, 7 * Math.min(ht, at) + 3);
    addRes(T, g.h, g.a, x >= 0 ? lo + x : lo, x >= 0 ? lo : lo - x, ht, at, scheme); }
}
const cloneT = T => new Map([...T].map(([k, v]) => [k, {...v, res: new Map(v.res)}]));
const rankOf = (Pm, t) => 1 + [...Pm.values()].filter(v => v > (Pm.get(t) || 0)).length;
const Lg = p => -Math.log(Math.max(p, 1e-4));
const amToDec = s => { const v = +String(s).replace('+', ''); return v > 0 ? 1 + v / 100 : 1 + 100 / -v; };
const decToAm = d => d >= 2 ? '+' + Math.round((d - 1) * 100) : String(Math.round(-100 / (d - 1)));
const pct = (p, k = 1) => (100 * p).toFixed(k) + '%';

// =====================================================================================================================================
// RUGBY WORLD CUP
// =====================================================================================================================================
const RWC = {1987: {host: ['New Zealand', 'Australia'], sch: 'w2', champ: 'New Zealand'}, 1991: {host: ['England'], sch: 'w3', champ: 'Australia'}, 1995: {host: ['South Africa'], sch: 'w3', champ: 'South Africa'},
  1999: {host: ['Wales'], sch: 'w3', champ: 'Australia'}, 2003: {host: ['Australia'], sch: 'bp', champ: 'England'}, 2007: {host: ['France'], sch: 'bp', champ: 'South Africa'},
  2011: {host: ['New Zealand'], sch: 'bp', champ: 'New Zealand'}, 2015: {host: ['England'], sch: 'bp', champ: 'New Zealand'}, 2019: {host: ['Japan'], sch: 'bp', champ: 'South Africa'},
  2023: {host: ['France'], sch: 'bp', champ: 'South Africa'}, 2027: {host: ['Australia'], sch: 'bp'}};
const KO_RE = /final|quarter|semi|play-?off|round of 16|bronze|3rd|third/i;
// games ESPN lacks (record books): 1999 quarter-final play-offs
const RWC_ADD = [{d: '1999-10-20', h: 'England', a: 'Fiji', hs: 45, as: 24, vc: 'England', ko: true}, {d: '1999-10-20', h: 'Scotland', a: 'Samoa', hs: 35, as: 20, vc: 'Scotland', ko: true}];
const RWC19_OFF = [['New Zealand', 'Italy'], ['England', 'France'], ['Namibia', 'Canada']].map(([h, a]) => ({d: '2019-10-12', ts: ts('2019-10-12'), h, a, hs: 0, as: 0, fin: true, ht: 0, at: 0, e: 0, rwc: 2019, off: true}));
const POOLS27 = {A: ['New Zealand', 'Australia', 'Chile', 'Hong Kong'], B: ['South Africa', 'Italy', 'Georgia', 'Romania'], C: ['Argentina', 'Fiji', 'Spain', 'Canada'],
  D: ['Ireland', 'Scotland', 'Uruguay', 'Portugal'], E: ['France', 'Japan', 'USA', 'Samoa'], F: ['England', 'Wales', 'Tonga', 'Zimbabwe']};
// 2027 round of 16 in bracket order (Wikipedia 2027 Men's Rugby World Cup, World Rugby draw format): '3@A1' = the best-third team drawn against A1
const R16_27 = [['A1', '3@A1'], ['B1', '3@B1'], ['C2', 'F2'], ['E1', 'D2'], ['A2', 'E2'], ['F1', 'B2'], ['C1', '3@C1'], ['D1', '3@D1']];
const THIRDS27 = {ABCD: 'CDAB', ABCE: 'CEAB', ABCF: 'CFAB', ABDE: 'EDAB', ABDF: 'FDAB', ABEF: 'EFAB', ACDE: 'CDAE', ACDF: 'CDAF', ACEF: 'CEAF', ADEF: 'EDAF', BCDE: 'CDEB', BCDF: 'CDFB', BCEF: 'CEFB', BDEF: 'EDFB', CDEF: 'CDEF'};
const RWC_BOOK = 'South Africa:+210,France:+350,New Zealand:+400,England:+650,Ireland:+700,Australia:+900,Argentina:+2000,Scotland:+3500,Wales:+6500,Fiji:+8000,Japan:+15000,Italy:+15000,Samoa:+25000,Georgia:+50000,Tonga:+70000,Uruguay:+100000,Spain:+100000,USA:+150000,Portugal:+150000,Chile:+200000,Romania:+250000,Canada:+250000,Hong Kong:+350000,Zimbabwe:+350000';

async function rwcData() {
  const G = [], keyMap = new Map(), stats = {espn: 0, rb: 0, pair: 0, dup: 0, mism: 0, nonnat: 0, pages: 0, pageMissing: [], pairSt: {}};
  const near = (h, a, d) => { const k = [h, a].sort().join('|'); return (keyMap.get(k) || []).find(x => Math.abs(ts(x.d) - ts(d)) <= 2 * 864e5); };
  const add = (g, src) => {
    const ex = near(g.h, g.a, g.d);
    if (ex) { stats.dup++; if (ex.fin && g.fin) { const same = ex.h === g.h ? ex.hs === g.hs && ex.as === g.as : ex.hs === g.as && ex.as === g.hs; const flip = ex.hs - ex.as === g.as - g.hs || ex.hs - ex.as === g.hs - g.as; if (!same && !flip) stats.mism++; } return; }
    g.src = src; g.ts = ts(g.d); G.push(g); const k = [g.h, g.a].sort().join('|'); if (!keyMap.has(k)) keyMap.set(k, []); keyMap.get(k).push(g); stats[src]++;
  };
  const yrs = (a, b) => Array.from({length: b - a + 1}, (_, i) => a + i);
  const L = [[164205, Object.keys(RWC).map(Number), Object.keys(RWC).map(Number)], [180659, yrs(1980, TODAY_Y + 1)], [244293, yrs(1996, TODAY_Y + 1)], [289234, yrs(2015, TODAY_Y + 1)], [17567, yrs(2026, TODAY_Y + 1)], [289274, [2020]]];
  const fixtures = [];
  for (const [id, ys, gap] of L) for (const e of await espn(id, ys, gap)) {
    const h = nat(e.hN), a = nat(e.aN); if (!h || !a || h === a) { stats.nonnat++; continue; }
    const Y = +e.d.slice(0, 4), rwcY = id === 164205 && RWC[Y] ? Y : null;
    if (e.fin && e.hs + e.as === 0) continue;   // ESPN junk 0-0 'finals'
    let vc = venueCountry(e.vtxt); if (!vc && rwcY) vc = RWC[rwcY].host.includes(h) ? h : RWC[rwcY].host.includes(a) ? a : 'neutral';
    const g = {d: e.d, h, a, hs: e.hs, as: e.as, fin: e.fin, vc, ht: e.ht, at: e.at, rwc: rwcY, ko: rwcY ? KO_RE.test(e.head) : false, head: e.head, t: e.t};
    if (!e.fin) { if (rwcY) fixtures.push({...g, ts: ts(g.d)}); continue; }
    add(g, 'espn');
  }
  for (const x of RWC_ADD) add({...x, fin: true, rwc: 1999, ht: null, at: null, t: x.d + 'T14:00Z'}, 'espn');
  const pages = [];
  for (let y = 2000; y <= TODAY_Y; y++) pages.push(`${y} mid-year rugby union internationals`, `${y} end-of-year rugby union internationals`);
  for (const y of [2003, 2007, 2011, 2015, 2019, 2023]) pages.push(`${y} Rugby World Cup warm-up matches`);
  pages.push('2020 Autumn Nations Cup');
  for (const t of pages) { const p = await wikitext(t); if (p.missing) { stats.pageMissing.push(t); continue; } stats.pages++;
    for (const g of rugbyboxes(p.w, 'rb')) add({...g, fin: true, ht: null, at: null, t: g.d + 'T12:00Z'}, 'rb'); }
  for (const pr of PAIRS) { const [A, B] = pr.split('|'), p = await wikitext(`History of rugby union matches between ${A} and ${B}`); if (p.missing) { stats.pageMissing.push(pr); continue; } stats.pages++;
    const {out, st} = pairPage(p.w, A, B, 'pair'); stats.pairSt[pr] = st; for (const g of out) add({...g, fin: true, ht: null, at: null, t: g.d + 'T12:00Z'}, 'pair'); }
  // home edge: only when the venue is in that team's country; unknown venue = ESPN/rugbybox home side keeps it, pair-page rows = neutral
  for (const g of G) {
    if (g.vc && g.vc === g.a) { [g.h, g.a, g.hs, g.as, g.ht, g.at] = [g.a, g.h, g.as, g.hs, g.at, g.ht]; }
    g.e = g.vc ? (g.vc === g.h ? 2 : 0) : g.def === 'neutral' ? 0 : 2;
  }
  for (const g of fixtures) { if (g.vc === g.a) [g.h, g.a] = [g.a, g.h]; g.e = g.vc === g.h ? 2 : 0; }
  G.sort((x, y) => x.ts - y.ts || x.t.localeCompare(y.t));
  return {G, fixtures, stats};
}
function rwcEdition(D, Y) {   // pool games / KO games / pools / bracket of one World Cup
  const all = D.G.filter(g => g.rwc === Y).concat(D.fixtures.filter(g => g.rwc === Y)).sort((x, y) => x.ts - y.ts);
  const hasHead = all.some(g => g.head && KO_RE.test(g.head));
  let ko = [];
  if (hasHead) { const k0 = all.filter(g => g.ko).map(g => g.d).sort()[0]; ko = all.filter(g => g.d >= k0); }   // everything from the first knock-out date on
  else if (Y !== 2027) ko = all.filter(g => g.fin).slice(-8);
  const pool = all.filter(g => !ko.includes(g)).concat(Y === 2019 ? RWC19_OFF : []);   // 2019 typhoon: 3 pool games called off = 0-0 draws (2 points each), tables only
  const pools = Y === 2027 ? Object.values(POOLS27) : components(pool);
  const field = pools.flat(), tree = ko.length ? buildTree(ko) : null;
  return {Y, all, ko, pool, pools, field, tree, champ: tree?.win || null, first: all[0]?.d, koFirst: ko.filter(g => g.fin)[0]?.d};
}
function rwcTables(E, asOf, sch) {   // pool tables from games played before asOf
  return E.pools.map(p => { const T = blankT(p); for (const g of E.pool) if (g.fin && g.d < asOf) { const [ht, at] = trOf(g); addRes(T, g.h, g.a, g.hs, g.as, ht, at, sch); } return T; });
}
// bracket template for the pre-tournament sim: the actual bracket with each team replaced by its pool slot ('0:1' = pool 0 winner; 'T1' = best third)
function rwcTemplate(E) {
  if (E.Y === 2027) {
    const L = Object.keys(POOLS27), slot = s => ({slot: s});
    const r16 = R16_27.map(([x, y]) => ({k: [slot(x), slot(y)], legs: 1}));
    const pair = a => a.reduce((o, n, i) => (i % 2 ? o[o.length - 1].k.push(n) : o.push({k: [n], legs: 1}), o), []);
    return {tree: pair(pair(pair(r16)))[0], letters: L};
  }
  const tabs = rwcTables(E, '9999-12-31', RWC[E.Y].sch).map(T => order([...T.values()]));
  const slotOf = new Map(); tabs.forEach((rows, i) => rows.forEach((r, j) => slotOf.set(r.t, `${i}:${j + 1}`)));
  const thirds = xorder(tabs.map(rows => rows[2]).filter(Boolean)), lv = leaves(E.tree), probs = [];
  thirds.forEach((r, i) => { if (lv.includes(r.t) && E.Y === 1999) slotOf.set(r.t, `T${i + 1}`); });
  const conv = n => n.team ? {slot: slotOf.get(n.team)} : {k: n.k.map(conv), legs: n.legs};
  const tree = conv(E.tree), sl = leaves(tree);
  if (new Set(sl).size !== sl.length || sl.some(s => !s || (/:(\d)/.test(s) && +s.split(':')[1] > 2))) probs.push(`slots ${sl.join(',')}`);
  return {tree, probs};
}
function simRWC(E, M, P, asOf, N, tpl) {   // full tournament from asOf: unplayed pool games + bracket
  const sch = RWC[E.Y].sch, base = rwcTables(E, asOf, sch), left = E.pool.filter(g => !(g.fin && g.d < asOf)), host = RWC[E.Y].host, cnt = new Map();
  const leftBy = base.map(T => left.filter(g => T.has(g.h)));
  const match = (x, y) => koWin(M, P, x, y, host.includes(x) ? 2 : host.includes(y) ? -2 : 0, 1);
  for (let s = 0; s < N; s++) {
    const tabs = base.map((T, i) => { const C = cloneT(T); simPool(C, M, P, leftBy[i], sch); return order([...C.values()]); });
    let slot;
    if (E.Y === 2027) {
      const L = tpl.letters, byL = Object.fromEntries(L.map(l => [l, tabs[E.pools.findIndex(p => p.includes(POOLS27[l][0]))]]));
      const best = xorder(L.map(l => ({...byL[l][2], l}))).slice(0, 4).map(r => r.l).sort().join(''), opp = THIRDS27[best];
      slot = s => s.startsWith('3@') ? byL[opp['ABCD'.indexOf(s[2])]][2].t : byL[s[0]][+s[1] - 1].t;
    } else {
      const thirds = xorder(tabs.map(r => r[2]).filter(Boolean));
      slot = s => s[0] === 'T' ? thirds[+s.slice(1) - 1].t : tabs[+s.split(':')[0]][+s.split(':')[1] - 1].t;
    }
    const ch = playTree(tpl.tree, {slot, match}); cnt.set(ch, (cnt.get(ch) || 0) + 1);
  }
  return new Map(E.field.map(t => [t, (cnt.get(t) || 0) / N]));
}
function simTree(root, M, P, N, matchFn) { const cnt = new Map(); for (let s = 0; s < N; s++) { const ch = playTree(root, {match: matchFn}); cnt.set(ch, (cnt.get(ch) || 0) + 1); }
  return new Map(leaves(root).map(t => [t, (cnt.get(t) || 0) / N])); }
const RWC_WIN = 8 * 365;
function tuneMatches(G, P, from, to, refit, winDays) {   // match log-loss with the model refit at each refit date (games on/after it unseen)
  const ev = G.filter(g => g.fin && g.d >= from && g.d < to), byK = new Map();
  for (const g of ev) { const k = refit(g.d); if (!byK.has(k)) byK.set(k, []); byK.get(k).push(g); }
  const out = [];
  for (const [k, gs] of byK) { const M = fit(G, k, P, winDays); for (const g of gs) { if ((M.gp.get(g.h) || 0) < 5 || (M.gp.get(g.a) || 0) < 5) continue; out.push([pm(M, g.h, g.a, g.e), g.hs > g.as ? 1 : g.hs < g.as ? 0 : 0.5]); } }
  return out;   // [predicted margin, result]
}
const llAt = (pr, sig) => mean(pr.map(([m, y]) => LLf(Phi(m / sig), y)));
function bestSig(pr) { let b = null; for (let s = 6; s <= 24; s += 1) { const l = llAt(pr, s); if (!b || l < b.l) b = {s, l}; } return b; }

async function runRWC() {
  const D = await rwcData(); buildTry(D.G);
  const EDS = Object.keys(RWC).map(Number), E = Object.fromEntries(EDS.map(Y => [Y, rwcEdition(D, Y)]));
  const done = EDS.filter(Y => E[Y].champ), evalY = done.filter(Y => Y >= 1991), H1 = evalY.filter(Y => Y <= 2007), H2 = evalY.filter(Y => Y > 2007);
  const P0 = loadP('rwc') || {half: 365, lam: 3, cap: 999, sig: 14};
  if (mode === 'check') {
    const s = D.stats;
    console.log(`RUGBY WORLD CUP data check · today ${today}`);
    console.log(`test matches kept: ${D.G.length} (ESPN ${s.espn}, Wikipedia year pages ${s.rb}, Wikipedia head-to-head pages ${s.pair}) · duplicates skipped ${s.dup} (score clashes ${s.mism}) · non-national rows dropped ${s.nonnat}`);
    console.log(`Wikipedia pages read ${s.pages}; missing: ${s.pageMissing.join(' | ') || 'none'}`);
    console.log(`head-to-head pages parsed rows (ok/unparsed): ${Object.entries(s.pairSt).map(([k, v]) => `${k.replace('|', '-')} ${v.ok}/${v.bad}`).join(', ')}`);
    const byY = new Map(); for (const g of D.G) { const y = +g.d.slice(0, 4); if (!byY.has(y)) byY.set(y, {n: 0, t1: 0, src: {}}); const b = byY.get(y); b.n++; b.src[g.src] = (b.src[g.src] || 0) + 1; }
    console.log('\ntests per year (all / by source):'); console.log([...byY].filter(([y]) => y >= 1983).map(([y, b]) => `${y} ${b.n} (${Object.entries(b.src).map(([k, v]) => k + ' ' + v).join(', ')})`).join('\n'));
    const T1 = ['New Zealand', 'South Africa', 'Australia', 'England', 'France', 'Ireland', 'Wales', 'Scotland', 'Argentina', 'Italy'];
    console.log('\ntier-1 v tier-1 tests per 4-year cycle (before each World Cup):');
    for (const Y of EDS) { const g = D.G.filter(g => g.ts < ts(E[Y].first || `${Y}-09-01`) && g.ts >= ts(E[Y].first || `${Y}-09-01`) - 4 * 365 * 864e5);
      console.log(`  ${Y}: ${g.length} tests, ${g.filter(x => T1.includes(x.h) && T1.includes(x.a)).length} tier-1 v tier-1, ${g.filter(x => T1.includes(x.h) && T1.includes(x.a) && ['New Zealand', 'South Africa', 'Australia', 'Argentina'].includes(x.h) !== ['New Zealand', 'South Africa', 'Australia', 'Argentina'].includes(x.a)).length} north v south`); }
    console.log('\nWorld Cups:');
    for (const Y of EDS) { const e = E[Y], tpl = e.tree || Y === 2027 ? rwcTemplate(e) : null, ok = e.champ ? (e.champ === RWC[Y].champ ? '✓' : `✗ (record books ${RWC[Y].champ})`) : '';
      console.log(`  ${Y}: ${e.all.length} games (${e.pool.length} pool${e.pool.some(g => !g.fin) ? `, ${e.pool.filter(g => !g.fin).length} to play` : ''}, ${e.ko.length} knock-out), ${e.pools.length} pools of ${e.pools.map(p => p.length).join('/')}, ${e.field.length} teams · champion ${e.champ || '—'} ${ok}${tpl?.probs?.length ? ' · TEMPLATE PROBLEM ' + tpl.probs.join(';') : ''}`);
      if (e.tree) console.log(`      bracket leaves: ${leaves(e.tree).join(', ')} · template slots: ${leaves(tpl.tree).join(',')}`); }
    return;
  }
  if (mode === 'backtest') {
    console.log(`RUGBY WORLD CUP backtest · ${evalY.length} editions ${evalY[0]}-${evalY[evalY.length - 1]} (1987 = warm-up: no earlier World Cup to seed the baseline, almost no southern-hemisphere data before it)`);
    console.log(`halves: 1st ${H1.join(',')} | 2nd ${H2.join(',')} -- ${H1.length} + ${H2.length} editions: FAR too few for a two-half test to mean much; read it as a sanity check, not proof.`);
    // 1) match settings tuned on tests before the end of the 2007 World Cup (1st half) only
    const mref = d => d.slice(0, 7) + '-01', cut = E[2007].all[E[2007].all.length - 1].d;
    let best = null; const grid = [];
    for (const half of [180, 365, 730]) for (const lam of [1, 3, 10]) for (const cap of [30, 50, 999]) {
      const P = {half, lam, cap}, pr = tuneMatches(D.G, P, '1990-01-01', cut, mref, RWC_WIN), b = bestSig(pr); grid.push({...P, ...b, n: pr.length});
      if (!best || b.l < best.l) best = {P: {...P, sig: b.s}, l: b.l, n: pr.length}; }
    const P = best.P; saveP('rwc', P);
    const prH2 = tuneMatches(D.G, P, cut, '2023-11-01', mref, RWC_WIN), prH1 = tuneMatches(D.G, P, '1990-01-01', cut, mref, RWC_WIN);
    const coin = pr => mean(pr.map(([, y]) => LLf(0.5, y))), favRate = pr => mean(pr.map(([m, y]) => m === 0 ? 0.5 : (m > 0) === (y === 1) ? 1 : y === 0.5 ? 0.5 : 0));
    console.log(`\nMATCHES (all tests, model refit monthly, both teams >= 5 games in the 8-year window): tuned on 1990..${cut} -> half-life ${P.half} d, shrink ${P.lam}, margin cap ${P.cap}, sigma ${P.sig}`);
    console.log(`  1st half ${prH1.length} tests: LL ${llAt(prH1, P.sig).toFixed(4)} vs coin ${coin(prH1).toFixed(4)} (favourite won ${pct(favRate(prH1))}) · 2nd half (held out) ${prH2.length} tests: LL ${llAt(prH2, P.sig).toFixed(4)} vs coin ${coin(prH2).toFixed(4)} (favourite won ${pct(favRate(prH2))})`);
    console.log(`  grid (1st half LL): ${grid.sort((a, b) => a.l - b.l).slice(0, 6).map(g => `hl${g.half}/lam${g.lam}/cap${g.cap}/sig${g.s} ${g.l.toFixed(4)}`).join(' · ')}`);
    // 2) titles
    const rows = [];
    for (const Y of done) {
      const e = E[Y], tpl = rwcTemplate(e), pre = simRWC(e, fit(D.G, e.first, P, RWC_WIN), P, e.first, NSIM, tpl);
      const Mk = fit(D.G, e.koFirst, P, RWC_WIN), host = RWC[Y].host, alive = leaves(e.tree);
      const post = simTree(e.tree, Mk, P, NSIM, (x, y) => koWin(Mk, P, x, y, host.includes(x) ? 2 : host.includes(y) ? -2 : 0, 1));
      const prev = E[Y - 4]?.tree ? finishClass(E[Y - 4].tree, E[Y - 4].field) : null, ch = e.champ;
      const pos = new Map(); rwcTables(e, '9999-12-31', RWC[Y].sch).forEach(T => order([...T.values()]).forEach((r, i) => pos.set(r.t, i + 1)));
      rows.push({Y, ch, field: e.field, alive, pre, post, prev, pos, nF: e.field.length, nA: alive.length, rPre: rankOf(pre, ch), rPost: rankOf(post, ch),
        topPre: [...pre].sort((a, b) => b[1] - a[1])[0], topPost: [...post].sort((a, b) => b[1] - a[1])[0]});
    }
    // baselines: (b) previous World Cup finish -> title rate of that finish class in the OTHER editions (leave-one-out), normalised over the field;
    // (b') title share: titles won in EARLIER World Cups (+0.5 each), normalised over the field
    const clsOf = (r, t) => r.prev ? (r.prev.get(t) || 'N') : 'N';
    const clsRate = (Y, c) => { const o = rows.filter(r => r.Y !== Y && r.prev); let w = 0, n = 0; for (const r of o) for (const t of r.field) if (clsOf(r, t) === c) { n++; if (t === r.ch) w++; } return (w + 0.5) / (n + 1); };
    const bPrev = (r, set) => { const z = set.reduce((s, t) => s + clsRate(r.Y, clsOf(r, t)), 0); return clsRate(r.Y, clsOf(r, r.ch)) / z; };
    const share = (r, set) => { const tit = t => rows.filter(x => x.Y < r.Y && x.ch === t).length + 0.5; return tit(r.ch) / set.reduce((s, t) => s + tit(t), 0); };
    const posRate = (Y, k) => { const o = rows.filter(r => r.Y !== Y); let w = 0, n = 0; for (const r of o) for (const t of r.alive) if (r.pos.get(t) === k) { n++; if (t === r.ch) w++; } return (w + 0.5) / (n + 1); };
    const bPos = r => posRate(r.Y, r.pos.get(r.ch)) / r.alive.reduce((s, t) => s + posRate(r.Y, r.pos.get(t)), 0);
    console.log(`\nTITLE ODDS per edition -- PRE = day before the opening game (full sim: pools + the real bracket) | POST = after the pool stage (real bracket)`);
    for (const r of rows) console.log(`  ${r.Y} ${r.ch.padEnd(13)} PRE ${pct(r.pre.get(r.ch)).padStart(6)} (#${r.rPre} of ${r.nF}; fav ${r.topPre[0]} ${pct(r.topPre[1], 0)}) prev-finish base ${r.prev ? pct(bPrev(r, r.field)) : '—'} [${clsOf(r, r.ch)}] share ${pct(share(r, r.field))}`
      + ` | POST ${pct(r.post.get(r.ch)).padStart(6)} (#${r.rPost} of ${r.nA}; fav ${r.topPost[0]} ${pct(r.topPost[1], 0)}) prev-finish ${r.prev ? pct(bPrev(r, r.alive)) : '—'} pool-pos ${pct(bPos(r))}`);
    const S = (Ys) => { const rs = rows.filter(r => Ys.includes(r.Y));
      return {n: rs.length, pre: mean(rs.map(r => Lg(r.pre.get(r.ch)))), eqPre: mean(rs.map(r => Math.log(r.nF))), bPre: mean(rs.map(r => Lg(bPrev(r, r.field)))), shPre: mean(rs.map(r => Lg(share(r, r.field)))),
        post: mean(rs.map(r => Lg(r.post.get(r.ch)))), eqPost: mean(rs.map(r => Math.log(r.nA))), bPost: mean(rs.map(r => Lg(bPrev(r, r.alive)))), posPost: mean(rs.map(r => Lg(bPos(r)))), shPost: mean(rs.map(r => Lg(share(r, r.alive)))),
        one: rs.filter(r => r.rPre === 1).length, oneP: rs.filter(r => r.rPost === 1).length, avg: mean(rs.map(r => r.rPre)), avgP: mean(rs.map(r => r.rPost)), top3: rs.filter(r => r.rPre <= 3).length}; };
    printSummary('RWC', [['ALL', evalY], ['1st half', H1], ['2nd half', H2]], S, true);
    return;
  }
  // live board: World Cup 2027 from today's data
  const P = P0, e = E[2027], M = fit(D.G, today, P, RWC_WIN), tpl = rwcTemplate(e), pre = simRWC(e, M, P, today, NSIM, tpl);
  console.log(`RUGBY WORLD CUP 2027 board · ratings from every test before ${today} (half-life ${P.half} d, shrink ${P.lam}, cap ${P.cap}, sigma ${P.sig}) · home edge ${M.Hi.toFixed(1)} pts (host Australia in Australia) · ${NSIM} sims of the real format (6 pools of 4, top 2 + 4 best thirds, round of 16)`);
  board(pre, arg('--book') || RWC_BOOK, t => `${t} (r ${(M.r.get(t) ?? 0).toFixed(1)}, ${M.gp.get(t) || 0} tests in 8 yrs)`);
}

// =====================================================================================================================================
// EUROPEAN RUGBY CHAMPIONS CUP (Heineken Cup to 2013-14)
// =====================================================================================================================================
const ECC_ID = 271937, CLUB_LG = [[271937, 'ECC'], [272073, 'Challenge Cup'], [270557, 'URC'], [267979, 'Premiership'], [270559, 'Top 14']];
const ECC_KNOWN = {2008: 'Munster', 2009: 'Leinster', 2010: 'Toulous', 2011: 'Leinster', 2012: 'Leinster', 2013: 'Toulon', 2014: 'Toulon', 2015: 'Toulon', 2016: 'Saracens', 2017: 'Saracens',
  2018: 'Leinster', 2019: 'Saracens', 2020: 'Exeter', 2021: 'Toulous', 2022: 'La Rochelle', 2023: 'La Rochelle', 2024: 'Toulous', 2025: 'Bordeaux'};
// format by season (the year it ENDS): hc6 = 6 pools of 4, 6 winners + 2 best runners-up -> QF; cc5 = 5 pools, 5 winners + 3 runners-up -> QF;
// p12 = 2 pools of 12, top 8 each -> round of 16 (2021 single legs; 2022 two legs; 2023 single); p6 = 4 pools of 6, top 4 each -> round of 16
const eccFmt = Y => Y <= 2014 ? 'hc6' : Y <= 2020 ? 'cc5' : Y <= 2023 ? 'p12' : 'p6';
const ECC_BOOK = 'Toulouse:+200,Bordeaux:+225,Leinster:+550,Northampton:+1200,La Rochelle:+1200,Glasgow Warriors:+1200,Bulls:+1400,Montpellier:+1600,Stormers:+2500,Bath:+2500,Munster:+4000,Racing 92:+10000,Sale Sharks:+15000,Leicester:+15000,Connacht:+15000,Saracens:+25000,Pau:+25000,Gloucester:+50000,Exeter Chiefs:+50000,Bristol:+80000,Stade Francais:+100000,Lions:+100000,Clermont:+100000,Cardiff:+100000';
const REG_URC = n => /leinster|munster|ulster|connacht/i.test(n) ? 'IRE' : /glasgow|edinburgh/i.test(n) ? 'SCO' : /benetton|treviso|zebre|aironi|viadana|calvisano|petrarca|rovigo|parma/i.test(n) ? 'ITA'
  : /bulls|lions|sharks|stormers|cheetahs|kings/i.test(n) ? 'RSA' : /cardiff|ospreys|scarlets|dragons|newport|llanelli|neath|swansea/i.test(n) ? 'WAL' : null;
const seasonOf = d => +d.slice(5, 7) >= 8 ? +d.slice(0, 4) + 1 : +d.slice(0, 4);
const NAMES = new Map();
const LIGHT = mode === 'live' && rest.includes('--export');   // (2026-12-14) the site's bot: only the last 4 seasons (the fit window is 3 years) -> a quick first run with an empty cache
async function eccData() {
  const seen = new Set(), G = [], fixtures = [], REG = new Map(), stats = {};
  const yrs = Array.from({length: TODAY_Y - 2004 + 1}, (_, i) => 2005 + i - 1).filter(y => y <= TODAY_Y && (!LIGHT || y >= TODAY_Y - 4));
  for (const [id, lab] of CLUB_LG) {
    const gap = id === 271937 || id === 272073 ? Array.from({length: TODAY_Y + 1 - 2008 + 1}, (_, i) => 2008 + i).filter(y => !LIGHT || y >= TODAY_Y - 3) : [];
    const ev = await espn(id, yrs, gap); stats[lab] = {n: 0, by: {}};
    for (const e of ev) { if (seen.has(e.eid)) continue; seen.add(e.eid);
      NAMES.set(e.hid, e.hN); NAMES.set(e.aid, e.aN);
      for (const [t, n] of [[e.hid, e.hN], [e.aid, e.aN]]) if (!REG.has(t)) { const r = id === 267979 ? 'ENG' : id === 270559 ? 'FRA' : id === 270557 ? REG_URC(n) : null; if (r) REG.set(t, r); }
      const Y = e.Y || seasonOf(e.d), g = {d: e.d, t: e.t, ts: ts(e.d), h: e.hid, a: e.aid, hs: e.hs, as: e.as, fin: e.fin, ht: e.ht, at: e.at, lg: lab, Y, ven: e.ven};
      if (e.fin && e.hs + e.as === 0) continue;
      if (lab === 'ECC') g.ko = e.d >= `${Y}-02-01`;
      if (!e.fin) { if (lab === 'ECC') fixtures.push(g); continue; }
      G.push(g); stats[lab].n++; stats[lab].by[Y] = (stats[lab].by[Y] || 0) + 1; }
  }
  // clubs only seen in the cups: region by name (French/English/Celtic clubs outside our leagues' window), else their own region
  const guess = n => /toulouse|toulousain|toulon|clermont|perpignan|biarritz|bourgoin|castres|stade fran|montpellier|racing|bayonne|brive|agen|montauban|bordeaux|la rochelle|lyon|pau|grenoble|oyonnax|vannes|beziers|narbonne|dax|albi/i.test(n) ? 'FRA'
    : /saracens|wasps|leicester|gloucester|bath|bristol|harlequins|london|sale|northampton|newcastle|worcester|exeter|leeds|rotherham/i.test(n) ? 'ENG' : REG_URC(n);
  const regOf = t => REG.get(t) || guess(NAMES.get(t) || '') || 'X' + t;
  // home edge: neutral when the home club hosts at that ground fewer than twice a season (finals, Super Rounds); else same country Hs / travelling Hi
  const host = new Map(); for (const g of G.concat(fixtures)) { const k = g.Y + '|' + g.h + '|' + g.ven; host.set(k, (host.get(k) || 0) + 1); }
  for (const g of G.concat(fixtures)) g.e = g.ven && (host.get(g.Y + '|' + g.h + '|' + g.ven) || 0) < 2 ? 0 : regOf(g.h) === regOf(g.a) ? 1 : 2;
  G.sort((x, y) => x.ts - y.ts || x.t.localeCompare(y.t));
  return {G, fixtures, stats, regOf};
}
async function eccOfficial(Y) {   // ESPN's official pool tables: pool membership (2021-23 teams met only 2 pool rivals) + final points (awarded games included)
  const j = await getJSON(`https://site.api.espn.com/apis/v2/sports/rugby/${ECC_ID}/standings?season=${Y}`, `${ECC_ID}/st${Y}.json`, Y >= seasonOf(NOW) ? 6 : Infinity), pools = [], st = new Map();
  for (const c of j?.children || []) { const ids = []; for (const e of c.standings?.entries || []) { const s = Object.fromEntries((e.stats || []).map(x => [x.name, x.value])); ids.push(e.team.id);
    st.set(e.team.id, {pts: s.points, pf: s.pointsFor, pa: s.pointsAgainst, gp: s.gamesPlayed}); } if (ids.length) pools.push(ids.sort()); }
  return pools.length ? {pools, st} : null;
}
function eccEdition(D, Y, off) {
  const all = D.G.filter(g => g.lg === 'ECC' && g.Y === Y).concat(D.fixtures.filter(g => g.Y === Y)).sort((x, y) => x.ts - y.ts);
  const pool = all.filter(g => !g.ko), ko = all.filter(g => g.ko), comp = components(pool), tree = ko.length ? buildTree(ko) : null;
  const NP = {hc6: 6, cc5: 5, p12: 2, p6: 4}[eccFmt(Y)];
  const pools = off && off.pools.length === NP && new Set(off.pools.map(p => p.length)).size === 1 && comp.flat().every(t => off.pools.some(p => p.includes(t))) ? off.pools.map(p => p.filter(t => comp.flat().includes(t))) : comp;
  const champ = tree && ko.length >= 7 && ko.every(g => g.fin) ? tree.win : null;
  return {Y, fmt: eccFmt(Y), all, pool, ko, pools, field: pools.flat(), tree, champ, first: all[0]?.d, koFirst: ko[0]?.d, off, poolsFrom: pools === comp ? 'fixtures' : 'ESPN standings'};
}
function eccTables(E, asOf) {   // from the games played before asOf; once the pool stage is over the official points replace ours (awarded / cancelled games)
  const T0 = E.pools.map(p => { const T = blankT(p); for (const g of E.pool) if (g.fin && g.d < asOf) { const [ht, at] = trOf(g); addRes(T, g.h, g.a, g.hs, g.as, ht, at, 'bp'); } return T; });
  if (E.off && E.koFirst && asOf >= E.koFirst) for (const T of T0) for (const r of T.values()) { const o = E.off.st.get(r.t); if (o && o.pts != null) { r.pts = o.pts; r.pf = o.pf ?? r.pf; r.pa = o.pa ?? r.pa; } }
  return T0;
}
// every-champion profile (2026-12-27): each pool team's numbers from the pool games played before asOf + the engine's rating then and before the pools.
// Pool position / seed come from eccTables (official points once the pools are over). Tries = ESPN's play list where it adds up, else the median for that score.
const ECC_CANDS = [{k: 'wp', dir: 1, label: 'Pool win %', value: true, dec: 3}, {k: 'ppg', dir: 1, label: 'Pool points/game', value: true, dec: 2},
  {k: 'mgn', dir: 1, label: 'Points diff/game', value: true, dec: 1}, {k: 'pfpg', dir: 1, label: 'Points for/game', value: true, dec: 1}, {k: 'papg', dir: -1, label: 'Points against/game', value: true, dec: 1},
  {k: 'tfpg', dir: 1, label: 'Tries for/game', value: true, dec: 2}, {k: 'tapg', dir: -1, label: 'Tries against/game', value: true, dec: 2}, {k: 'bppg', dir: 1, label: 'Bonus points/game', value: true, dec: 2},
  {k: 'ppos', dir: -1, label: 'Pool position', value: true, rank: false, dec: 0}, {k: 'seed', dir: -1, label: 'Knock-out seed', value: true, rank: false, dec: 0},
  {k: 'rtg', dir: 1, label: 'Rating', value: true, dec: 1}, {k: 'prertg', dir: 1, label: 'Pre-season rating', value: true, dec: 1}];
function eccProfile(D, E, asOf, P) {
  const A = new Map(E.field.map(t => [t, {id: t, gp: 0, w: 0, d: 0, pf: 0, pa: 0, tf: 0, ta: 0, bp: 0, lp: 0}]));
  for (const g of E.pool) { if (!(g.fin && g.d < asOf)) continue; const [ht, at] = trOf(g);
    for (const [me, f, a, tf, ta] of [[g.h, g.hs, g.as, ht, at], [g.a, g.as, g.hs, at, ht]]) { const r = A.get(me); if (!r) continue;
      r.gp++; r.pf += f; r.pa += a; r.tf += tf; r.ta += ta; if (f > a) { r.w++; r.lp += 4; } else if (f === a) { r.d++; r.lp += 2; }
      if (tf >= 4) r.bp++; if (a > f && a - f <= 7) r.bp++; } }
  const tabs = eccTables(E, asOf).map(T => xorder([...T.values()])), ppos = new Map(), seeds = eccSeeds(E.fmt, tabs);
  tabs.forEach(rows => rows.forEach((r, i) => ppos.set(r.t, i + 1)));
  const M = fit(D.G, asOf, P, ECC_WIN), M0 = fit(D.G, E.first, P, ECC_WIN), per = (r, k) => r.gp ? r[k] / r.gp : null;
  return [...A.values()].map(r => ({id: r.id, gp: r.gp, wp: r.gp ? (r.w + 0.5 * r.d) / r.gp : null, ppg: r.gp ? (r.lp + r.bp) / r.gp : null, mgn: r.gp ? (r.pf - r.pa) / r.gp : null,
    pfpg: per(r, 'pf'), papg: per(r, 'pa'), tfpg: per(r, 'tf'), tapg: per(r, 'ta'), bppg: per(r, 'bp'), ppos: ppos.get(r.id) ?? null,
    seed: seeds.includes(r.id) ? seeds.indexOf(r.id) + 1 : null, rtg: M.r.get(r.id) ?? 0, prertg: M0.r.get(r.id) ?? 0}));
}
// 2026-12-27 (user: "create checklist based on past champs where there are 1 champ or 500" -- an every-champion checklist on every board, however few
// champions): `node rugbycups.mjs ecc dump` -> study/criteria.mjs ecc --kmin 2 --kmax 5, 18 champions 2008-09..2025-26 at the end of the pools (the bet
// checkpoint). All 18 cleared all 3: top 8 in points for/game, top 9 in points against/game (pool games) and top 7 in the rating, of the 20-24 pool
// teams; ~3.2 of the ~10.6 knock-out teams a season do. Honest test (whole search re-run without each season): hidden champion cleared all 3 in 15/18
// (7/9 | 8/9), ~3.0 teams through per hidden season; log-loss beat a coin flip over the knock-out field in both halves (1.964 vs 2.079 | 1.454 vs 2.534).
// Misses: 2009 Leinster, 2010 Toulouse, 2022 La Rochelle. The 4- and 5-check rules (+ pool points/game >= 3.33, + pool win % top-6) let fewer teams
// through (2.8) but lost to the coin flip in the 1st half (2.277 / 2.253 vs 2.079) and caught 14/18 -> not used. CONTEXT ONLY (tiers): the title odds
// are unchanged. Cutoffs FIXED (all seasons); live they run on the pool games played so far (noisy before the pools end); no pool game yet = only the rating.
const ECC_FEATS = [{k: 'pfpg', dir: 1, kind: 'rank', label: 'Points for/game', cut: 8}, {k: 'papg', dir: -1, kind: 'rank', label: 'Points against/game', cut: 9},
  {k: 'rtg', dir: 1, kind: 'rank', label: 'Rating', cut: 7}];
function eccChecks(D, E, asOf, P) {
  const rows = rankRows(eccProfile(D, E, asOf, P), ECC_FEATS), cuts = ECC_FEATS.map(f => f.cut);
  for (const r of rows) { tierScore(r, ECC_FEATS, cuts); if (!r.gp) { r.q = r.q.map((x, i) => ECC_FEATS[i].k === 'rtg' && x); r.score = r.q.filter(Boolean).length; } }
  const fv = (k, v) => v == null || !isFinite(v) ? '—' : k === 'rtg' ? (v >= 0 ? '+' : '') + v.toFixed(1) : v.toFixed(1);
  for (const r of rows) r.vals = ECC_FEATS.map(f => r[f.k] == null ? '—' : `${fv(f.k, r[f.k])} #${r['r_' + f.k]}`);
  return {map: new Map(rows.map(r => [r.id, r])), cats: ECC_FEATS.map(f => cutLabel(f, f.cut)), labels: ECC_FEATS.map(f => f.label)};
}
function eccSeeds(fmt, tabs) {   // ordered tables per pool -> seeds 1..N
  if (fmt === 'hc6' || fmt === 'cc5') { const W = xorder(tabs.map(t => t[0])), R = xorder(tabs.map(t => t[1])).slice(0, 8 - tabs.length); return W.concat(R).map(r => r.t); }
  if (fmt === 'p12') { const [A, B] = tabs[0][0].pts >= tabs[1][0].pts ? [tabs[0], tabs[1]] : [tabs[1], tabs[0]], s = []; for (let i = 0; i < 8; i++) s.push(A[i].t, B[i].t); return s; }
  const s = []; for (let k = 0; k < 4; k++) s.push(...xorder(tabs.map(t => t[k])).map(r => r.t)); return s;
}
const B8 = [[[1, 8], [4, 5]], [[2, 7], [3, 6]]], B16 = [[[[1, 16], [8, 9]], [[4, 13], [5, 12]]], [[[2, 15], [7, 10]], [[3, 14], [6, 11]]]];
const mkTree = (b, legsR1) => Array.isArray(b[0]) ? {k: b.map(x => mkTree(x, legsR1)), legs: 1} : {k: [{slot: b[0]}, {slot: b[1]}], legs: legsR1};
function eccMatch(M, P, seedRank, regOf, root) {   // higher seed hosts every round except the final (neutral); actual first-round hosts kept
  return (x, y, n) => {
    if (n === root) return koWin(M, P, x, y, 0, 1);
    if (n.g && ((n.g.h === x && n.g.a === y) || (n.g.h === y && n.g.a === x))) { const e = n.g.e || 0; return koWin(M, P, x, y, n.g.h === x ? e : -e, n.legs); }
    const hx = (seedRank.get(x) ?? 99) <= (seedRank.get(y) ?? 99), e = regOf(x) === regOf(y) ? 1 : 2;
    return koWin(M, P, x, y, hx ? e : -e, n.legs);
  };
}
function simECC(E, M, P, asOf, N, regOf) {
  const base = eccTables(E, asOf), left = E.pool.filter(g => !(g.fin && g.d < asOf)), leftBy = base.map(T => left.filter(g => T.has(g.h))), cnt = new Map();
  const nS = E.fmt === 'hc6' || E.fmt === 'cc5' ? 8 : 16, tree = mkTree(nS === 8 ? B8 : B16, E.Y === 2022 ? 2 : 1);
  for (let s = 0; s < N; s++) {
    const tabs = base.map((T, i) => { const C = cloneT(T); simPool(C, M, P, leftBy[i], 'bp'); return xorder([...C.values()]); });
    const seeds = eccSeeds(E.fmt, tabs), sr = new Map(seeds.map((t, i) => [t, i]));
    const ch = playTree(tree, {slot: k => seeds[k - 1], match: eccMatch(M, P, sr, regOf, tree)}); cnt.set(ch, (cnt.get(ch) || 0) + 1);
  }
  return new Map(E.field.map(t => [t, (cnt.get(t) || 0) / N]));
}
const ECC_WIN = 3 * 365;
async function runECC() {
  const D = await eccData(); buildTry(D.G);
  const cur = seasonOf(today), EDS = Array.from({length: cur - 2008 + 1}, (_, i) => 2008 + i), E = {};
  for (const Y of EDS) if (!LIGHT || Y === cur) E[Y] = eccEdition(D, Y, await eccOfficial(Y));
  const done = EDS.filter(Y => E[Y]?.champ), evalY = done.filter(Y => Y >= 2009), half = Math.ceil(evalY.length / 2), H1 = evalY.slice(0, half), H2 = evalY.slice(half);
  const nm = t => NAMES.get(t) || t;
  if (mode === 'check') {
    console.log(`EUROPEAN RUGBY CHAMPIONS CUP data check · today ${today}`);
    for (const [lab, s] of Object.entries(D.stats)) console.log(`  ${lab.padEnd(13)} ${s.n} games · by season: ${Object.entries(s.by).map(([y, n]) => `${y}:${n}`).join(' ')}`);
    for (const Y of EDS) { const e = E[Y], tabs = eccTables(e, e.koFirst || '9999-12-31').map(T => xorder([...T.values()])), seeds = e.pools.length ? eccSeeds(e.fmt, tabs) : [];
      const r1 = e.tree ? (() => { const out = []; const go = n => { if (n.team) return; if (n.k.every(k => k.team)) out.push(n); else n.k.forEach(go); }; go(e.tree); return out; })() : [];
      const hostOK = r1.filter(n => seeds.indexOf(n.g.h) >= 0 && seeds.indexOf(n.g.h) < seeds.indexOf(n.g.a)).length, inSeeds = r1.flatMap(n => [n.g.h, n.g.a]).filter(t => seeds.includes(t)).length;
      const kn = ECC_KNOWN[Y], ok = e.champ ? (kn ? (nm(e.champ).includes(kn) ? '✓' : `✗ (record books ${kn})`) : '(no record-book entry here)') : '';
      console.log(`  ${Y - 1}-${String(Y).slice(2)} [${e.fmt}] ${e.all.length} games (${e.pool.length} pool${e.pool.some(g => !g.fin) ? `, ${e.pool.filter(g => !g.fin).length} unplayed` : ''}, ${e.ko.length} KO), ${e.pools.length} pools of ${e.pools.map(p => p.length).join('/')} (${e.poolsFrom}) · champion ${e.champ ? nm(e.champ) : '—'} ${ok}`
        + (r1.length ? ` · our seeds = KO teams ${inSeeds}/${2 * r1.length}, our higher seed hosted ${hostOK}/${r1.length} first-round ties` : ''));
    }
    if (rest.includes('--seeds')) for (const Y of [2025, 2026]) { const e = E[Y], tabs = eccTables(e, e.koFirst).map(T => xorder([...T.values()])), ko = new Set(leaves(e.tree));
      console.log(Y, tabs.map(rows => rows.map(r => `${nm(r.t)}${ko.has(r.t) ? '*' : ''} ${r.pts} (${r.pf - r.pa})`).join(', ')).join('\n   ')); }
    const R = new Map(); for (const g of D.G) if (g.lg === 'ECC') for (const t of [g.h, g.a]) R.set(D.regOf(t), (R.get(D.regOf(t)) || 0) + 1);
    console.log(`  regions of Champions Cup appearances: ${[...R].map(([k, v]) => `${k} ${v}`).join(', ')}`);
    return;
  }
  const P0 = loadP('ecc') || {half: 365, lam: 1, cap: 40, sig: 11};   // = the 2026-12-14 backtest's tuned params (the site's bot has no params file)
  if (mode === 'dump') {   // (2026-12-27) every pool team's profile at the end of the pools (the day of the first knock-out game) -> study/data/ecc.json for study/criteria.mjs
    const out = {sport: 'ecc', label: 'Champions Cup title', when: 'end of the pool stage (before the first knock-out game)', fieldLabel: 'the knock-out teams',
      universeLabel: 'every pool-stage team', cands: ECC_CANDS, seasons: []};
    for (const Y of evalY) { const e = E[Y], rows = eccProfile(D, e, e.koFirst, P0);
      out.seasons.push({Y, champ: e.champ, champName: nm(e.champ), field: leaves(e.tree), rows: rows.map(r => ({...r, name: nm(r.id)}))}); }
    fs.mkdirSync('C:/Users/User/baseball-blueprint/study/data', {recursive: true});
    fs.writeFileSync('C:/Users/User/baseball-blueprint/study/data/ecc.json', JSON.stringify(out));
    console.log(`dumped ${out.seasons.length} seasons -> study/data/ecc.json · champs: ${out.seasons.map(s => { const c = s.rows.find(r => r.id === s.champ);
      return `${s.Y} ${s.champName} (pool #${c.ppos}, seed ${c.seed ?? '—'}, ${c.gp} games, field ${s.field.length} of ${s.rows.length})`; }).join(', ')}`);
    return;
  }
  if (mode === 'backtest') {
    console.log(`CHAMPIONS CUP backtest · ${evalY.length} editions ${evalY[0] - 1}-${String(evalY[0]).slice(2)} .. ${evalY[evalY.length - 1] - 1}-${String(evalY[evalY.length - 1]).slice(2)} (2007-08 = warm-up: no earlier season in the data)`);
    console.log(`halves: 1st ${H1.join(',')} | 2nd ${H2.join(',')} (season = the year it ends)`);
    const eccG = Y0 => D.G.filter(g => g.lg === 'ECC' && evalY.includes(g.Y) && (Y0 === 1 ? H1 : H2).includes(g.Y));
    const prOf = (P, Ys) => { const byD = new Map(); for (const g of D.G.filter(g => g.lg === 'ECC' && Ys.includes(g.Y))) { if (!byD.has(g.d)) byD.set(g.d, []); byD.get(g.d).push(g); }
      const out = []; for (const [d, gs] of byD) { const M = fit(D.G, d, P, ECC_WIN); for (const g of gs) if ((M.gp.get(g.h) || 0) >= 5 && (M.gp.get(g.a) || 0) >= 5) out.push([pm(M, g.h, g.a, g.e), g.hs > g.as ? 1 : g.hs < g.as ? 0 : 0.5]); } return out; };
    let best = null; const grid = [];
    for (const half of [90, 180, 365, 730]) for (const lam of [1, 3, 10]) for (const cap of [40, 999]) { const P = {half, lam, cap}, pr = prOf(P, H1), b = bestSig(pr); grid.push({...P, ...b}); if (!best || b.l < best.l) best = {P: {...P, sig: b.s}, l: b.l}; }
    const P = best.P; saveP('ecc', P);
    const p1 = prOf(P, H1), p2 = prOf(P, H2), coin = pr => mean(pr.map(([, y]) => LLf(0.5, y)));
    const hb = pr => { const hr = mean(pr.map(([, y]) => y)); return mean(pr.map(([, y]) => LLf(hr, y))); };
    console.log(`\nCUP MATCHES (pool + knock-out, refit on each match day; ratings from URC + Premiership + Top 14 + both European cups, 3-year window): tuned on the 1st half -> half-life ${P.half} d, shrink ${P.lam}, cap ${P.cap}, sigma ${P.sig}`);
    const Ml = fit(D.G, E[H2[H2.length - 1]].koFirst, P, ECC_WIN);
    console.log(`  home edge (latest fit): ${Ml.Hs.toFixed(1)} same country / ${Ml.Hi.toFixed(1)} travelling · 1st half ${p1.length} games LL ${llAt(p1, P.sig).toFixed(4)} vs home-rate ${hb(p1).toFixed(4)} vs coin ${coin(p1).toFixed(4)} · 2nd half (held out) ${p2.length} games LL ${llAt(p2, P.sig).toFixed(4)} vs ${hb(p2).toFixed(4)} vs ${coin(p2).toFixed(4)}`);
    console.log(`  grid (1st half LL): ${grid.sort((a, b) => a.l - b.l).slice(0, 6).map(g => `hl${g.half}/lam${g.lam}/cap${g.cap}/sig${g.s} ${g.l.toFixed(4)}`).join(' · ')}`);
    const rows = [];
    for (const Y of done) {
      const e = E[Y], pre = simECC(e, fit(D.G, e.first, P, ECC_WIN), P, e.first, NSIM, D.regOf);
      const Mk = fit(D.G, e.koFirst, P, ECC_WIN), tabs = eccTables(e, e.koFirst).map(T => xorder([...T.values()])), seeds = eccSeeds(e.fmt, tabs), sr = new Map(seeds.map((t, i) => [t, i]));
      const post = simTree(e.tree, Mk, P, NSIM, eccMatch(Mk, P, sr, D.regOf, e.tree)), alive = leaves(e.tree), ch = e.champ;
      const prev = E[Y - 1]?.champ ? finishClass(E[Y - 1].tree, E[Y - 1].field) : null;
      const seed = new Map(alive.map(t => [t, seeds.includes(t) ? seeds.indexOf(t) + 1 : alive.length]));
      rows.push({Y, ch, field: e.field, alive, pre, post, prev, seed, nF: e.field.length, nA: alive.length, rPre: rankOf(pre, ch), rPost: rankOf(post, ch),
        topPre: [...pre].sort((a, b) => b[1] - a[1])[0], topPost: [...post].sort((a, b) => b[1] - a[1])[0]});
    }
    const clsOf = (r, t) => r.prev ? (r.prev.get(t) || 'N') : 'N';
    const clsRate = (Y, c) => { const o = rows.filter(r => r.Y !== Y && r.prev); let w = 0, n = 0; for (const r of o) for (const t of r.field) if (clsOf(r, t) === c) { n++; if (t === r.ch) w++; } return (w + 0.5) / (n + 1); };
    const bPrev = (r, set) => clsRate(r.Y, clsOf(r, r.ch)) / set.reduce((s, t) => s + clsRate(r.Y, clsOf(r, t)), 0);
    const seedRate = (Y, nA, k) => { const o = rows.filter(r => r.Y !== Y && r.nA === nA); return (o.filter(r => r.seed.get(r.ch) === k).length + 0.5) / (o.length + 0.5 * nA); };
    const bSeed = r => seedRate(r.Y, r.nA, r.seed.get(r.ch)) / r.alive.reduce((s, t) => s + seedRate(r.Y, r.nA, r.seed.get(t)), 0);
    console.log(`\nTITLE ODDS per edition -- PRE = day before the first pool game (full sim of pools + seeding + bracket) | POST = after the pools (real bracket, seeds known)`);
    for (const r of rows) console.log(`  ${r.Y - 1}-${String(r.Y).slice(2)} ${nm(r.ch).padEnd(18)} PRE ${pct(r.pre.get(r.ch)).padStart(6)} (#${r.rPre} of ${r.nF}; fav ${nm(r.topPre[0])} ${pct(r.topPre[1], 0)}) prev-finish base ${r.prev ? pct(bPrev(r, r.field)) : '—'} [${clsOf(r, r.ch)}]`
      + ` | POST ${pct(r.post.get(r.ch)).padStart(6)} (#${r.rPost} of ${r.nA}, seed ${r.seed.get(r.ch)}; fav ${nm(r.topPost[0])} ${pct(r.topPost[1], 0)}) seed base ${pct(bSeed(r))}`);
    const S = Ys => { const rs = rows.filter(r => Ys.includes(r.Y));
      return {n: rs.length, pre: mean(rs.map(r => Lg(r.pre.get(r.ch)))), eqPre: mean(rs.map(r => Math.log(r.nF))), bPre: mean(rs.map(r => Lg(bPrev(r, r.field)))),
        post: mean(rs.map(r => Lg(r.post.get(r.ch)))), eqPost: mean(rs.map(r => Math.log(r.nA))), bPost: mean(rs.map(r => Lg(bSeed(r)))), bPost2: mean(rs.map(r => Lg(bPrev(r, r.alive)))),
        one: rs.filter(r => r.rPre === 1).length, oneP: rs.filter(r => r.rPost === 1).length, avg: mean(rs.map(r => r.rPre)), avgP: mean(rs.map(r => r.rPost)), top3: rs.filter(r => r.rPre <= 3).length}; };
    printSummary('ECC', [['ALL', evalY], ['1st half', H1], ['2nd half', H2]], S, false);
    return;
  }
  const P = P0, e = E[cur], M = fit(D.G, today, P, ECC_WIN), pre = simECC(e, M, P, today, NSIM, D.regOf);
  const played = e.pool.filter(g => g.fin && g.d < today).length;
  console.log(`CHAMPIONS CUP ${cur - 1}-${String(cur).slice(2)} board · ${played} of ${e.pool.length} pool games played (as of ${today}) · ratings: half-life ${P.half} d, shrink ${P.lam}, cap ${P.cap}, sigma ${P.sig} · home edge ${M.Hi.toFixed(1)} travelling / ${M.Hs.toFixed(1)} same country · ${NSIM} sims (rest of the pools, seeding 1-16, round of 16 at the higher seed, neutral final)`);
  const tabs = eccTables(e, today).map(T => xorder([...T.values()]));
  console.log('  pools now: ' + tabs.map((rows, i) => `P${i + 1}: ` + rows.map(r => `${nm(r.t)} ${r.pts}`).join(', ')).join(' | '));
  const named = new Map([...pre].map(([t, p]) => [nm(t), p])), rt = new Map([...M.r].map(([t, v]) => [nm(t), v]));
  if (!arg('--export')) { const CK = eccChecks(D, e, today, P);
    console.log(`  checklist (every champion 2008-09 to 2025-26 cleared all ${ECC_FEATS.length}; context only, on the pool games so far): ${CK.cats.join(' · ')}`);
    board(named, arg('--book') || ECC_BOOK, t => { const id = [...CK.map.keys()].find(k => nm(k) === t), c = CK.map.get(id); return `${t} (r ${(rt.get(t) ?? 0).toFixed(1)}${c ? `, ${c.score}/${ECC_FEATS.length}` : ''})`; }); }
  if (arg('--export')) {   // (2026-12-14) the site's board (blueprint-dashboard build_footy shape). Pools under way = 'regular' (value plays only once
    // every pool game is played -- the tested checkpoint; before that it lost to last season's finish), knockouts under way = 'finals' (odds frozen
    // at the end of the pools), final played = 'done'
    const koPlayed = e.ko.some(g => g.fin && g.d < today), stage = e.champ && e.ko.every(g => g.fin && g.d < today) ? 'done' : koPlayed ? 'finals' : 'regular';
    const asOf = stage === 'regular' ? today : e.koFirst, Mf = stage === 'regular' ? M : fit(D.G, asOf, P, ECC_WIN), T = stage === 'regular' ? pre : simECC(e, Mf, P, asOf, NSIM, D.regOf);
    const playedP = e.pool.filter(g => g.fin && g.d < today).length, poolsDone = playedP === e.pool.length && e.pool.length > 0;
    const tabsNow = eccTables(e, stage === 'regular' ? today : asOf), row = new Map(), poolOf = new Map();
    tabsNow.forEach((Tb, i) => { const rows = xorder([...Tb.values()]); rows.forEach((r, k) => { row.set(r.t, r); poolOf.set(r.t, [i + 1, k + 1]); }); });
    const R = e.field.map(t => Mf.r.get(t) ?? 0), lo = Math.min(...R), hi = Math.max(...R);
    const out = new Set(); if (stage !== 'regular') { const inKO = new Set(e.tree ? leaves(e.tree) : []); for (const t of e.field) if (inKO.size && !inKO.has(t)) out.add(t);
      for (const g of e.ko) if (g.fin && g.d < today) out.add(g.hs > g.as ? g.a : g.h); }
    const CK = eccChecks(D, e, asOf, P);   // (2026-12-27) every-champion checklist (ECC_FEATS), context only
    const teams = e.field.map(t => { const r = row.get(t) || {w: 0, gp: 0, pf: 0, pa: 0, pts: 0}, d = 0, rating = Mf.r.get(t) ?? 0, [pn, pp] = poolOf.get(t) || [null, null], c = CK.map.get(t);
      return {name: nm(t), pool: pn, w: r.w, l: r.gp - r.w, d, gp: r.gp, pf: r.pf, pa: r.pa, pts: r.pts, score: c?.score ?? 0, q: c?.q ?? ECC_FEATS.map(() => false), vals: c?.vals ?? ECC_FEATS.map(() => '—'),
        idx: hi > lo ? Math.round(1000 * (rating - lo) / (hi - lo)) / 10 : 50, rtg: Math.round(10 * rating) / 10, reg: null, p: T.get(t) || 0, pos: pp, minor: null, alive: stage === 'regular' ? null : !out.has(t)}; });
    fs.writeFileSync(arg('--export'), JSON.stringify({stage, season: cur - 1, season_label: `${cur - 1}-${String(cur).slice(2)}`, profile_season: cur - 1, teams, cats: CK.cats, labels: CK.labels,
      games_left: stage === 'regular' ? e.pool.length - playedP : 0, sims: NSIM, sig: P.sig, hfa: null, pools_done: poolsDone,
      gp_now: [Math.min(...teams.map(t => t.gp)), Math.max(...teams.map(t => t.gp))], pct: stage === 'regular' ? Math.round(100 * playedP / Math.max(1, e.pool.length)) : 100,
      first_game: e.first, pools_end: e.pool.map(g => g.d).sort().at(-1) || null, frac: playedP / Math.max(1, e.pool.length), first_final: e.koFirst || `${cur}-04-02`, premier: stage === 'done' ? nm(e.champ) : null}));
  }
}

// ---------- shared output ----------
function printSummary(lab, halves, S, rwc) {
  const res = Object.fromEntries(halves.map(([k, Ys]) => [k, S(Ys)]));
  console.log(`\nTITLE LOG-LOSS (lower = better) -- model vs (a) equal odds over the field vs (b) no-model baseline`);
  const bl = rwc ? 'previous-World-Cup finish (LOO title rate by finish class)' : 'previous-season Champions Cup finish (LOO title rate by finish class)';
  const bl2 = rwc ? 'previous-World-Cup finish over the 8 left' : 'knock-out seed (LOO title share by seed)';
  console.log(`  (b) PRE = ${bl}; (b) POST = ${bl2}${rwc ? '; also shown: title share in earlier World Cups, pool position' : '; also shown: previous-season finish over the teams left'}`);
  for (const [k] of halves) { const r = res[k];
    console.log(`  ${k.padEnd(8)} (${r.n}) PRE  model ${r.pre.toFixed(3)} | equal ${r.eqPre.toFixed(3)} | (b) ${r.bPre.toFixed(3)}${rwc ? ` | share ${r.shPre.toFixed(3)}` : ''} · model #1 won ${r.one}/${r.n}, champ top-3 ${r.top3}/${r.n}, champ avg rank #${r.avg.toFixed(2)}`);
    console.log(`  ${''.padEnd(8)}      POST model ${r.post.toFixed(3)} | equal ${r.eqPost.toFixed(3)} | (b) ${r.bPost.toFixed(3)}${rwc ? ` | prev-finish ${r.bPost.toFixed(3)} | pool-pos ${r.posPost.toFixed(3)} | share ${r.shPost.toFixed(3)}` : ` | prev-finish ${r.bPost2.toFixed(3)}`} · model #1 won ${r.oneP}/${r.n}, champ avg rank #${r.avgP.toFixed(2)}`); }
  const ok = (h, c) => { const r = res[h]; return c === 'PRE' ? [r.pre < r.eqPre, r.pre < r.bPre] : [r.post < r.eqPost, r.post < r.bPost]; };
  console.log(`\nHOUSE BAR (beat (a) AND (b) in BOTH halves at BOTH checkpoints):`);
  let all = true;
  for (const c of ['PRE', 'POST']) for (const h of ['1st half', '2nd half']) { const [a, b] = ok(h, c); all = all && a && b; console.log(`  ${c.padEnd(4)} ${h}: vs equal ${a ? 'BEAT' : 'lost'} · vs baseline ${b ? 'BEAT' : 'lost'}`); }
  const extra = rwc ? [['share PRE', 'shPre', 'pre'], ['pool-pos POST', 'posPost', 'post'], ['share POST', 'shPost', 'post']] : [['prev-finish POST', 'bPost2', 'post']];
  for (const [n, k, m] of extra) console.log(`  (info) vs ${n}: ${halves.slice(1).map(([h]) => `${h} ${res[h][m] < res[h][k] ? 'beat' : 'lost'}`).join(', ')}`);
  console.log(`VERDICT ${lab}: ${all ? '🟡 fair (passes the house bar)' : '❌ fails the house bar'}${rwc ? ' -- and with 5 + 4 editions the test has almost no power either way' : ''}`);
}
function board(pmap, book, label) {
  const B = new Map(book.split(',').map(s => s.trim()).filter(Boolean).map(s => { const i = s.lastIndexOf(':'); return [s.slice(0, i).trim(), s.slice(i + 1).trim()]; }));
  const norm = s => s.toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '').replace(/[^a-z0-9]/g, '');
  const ALI = {toulouse: 'toulousain', stadefrancais: 'stadefrancais', cardiff: 'cardiff', bristol: 'bristol', montpellier: 'montpellier', clermont: 'clermont', leicester: 'leicester', gloucester: 'gloucester', bordeaux: 'bordeaux', northampton: 'northampton', bath: 'bath'};
  const find = k => { const n = ALI[norm(k)] || norm(k); return [...pmap.keys()].find(t => norm(t) === n) || [...pmap.keys()].find(t => norm(t).startsWith(n)) || [...pmap.keys()].find(t => norm(t).includes(n)); };
  const rows = [...pmap].sort((a, b) => b[1] - a[1]), used = new Set();
  const priced = new Map(); for (const [k, v] of B) { const t = find(k); if (t) { priced.set(t, [k, v]); used.add(t); } else console.log(`  (book name not matched: ${k})`); }
  const over = [...priced.values()].reduce((s, [, v]) => s + 1 / amToDec(v), 0);
  console.log(`  FanDuel book: ${priced.size} teams priced, overround ${pct(over - 1)} · EV% = p x decimal - 1 · fair = 1/p`);
  console.log(`  ${'#'.padStart(2)} ${'team'.padEnd(46)} ${'model'.padStart(7)} ${'fair'.padStart(9)} ${'FanDuel'.padStart(9)} ${'implied'.padStart(8)} ${'EV'.padStart(8)}`);
  rows.forEach(([t, p], i) => { const b = priced.get(t), dec = b ? amToDec(b[1]) : null;
    console.log(`  ${String(i + 1).padStart(2)} ${label(t).slice(0, 46).padEnd(46)} ${pct(p).padStart(7)} ${(p > 0 ? decToAm(1 / p) : '—').padStart(9)} ${(b ? b[1] : '—').padStart(9)} ${(b ? pct(1 / dec) : '—').padStart(8)} ${(b ? (p * dec - 1 >= 0 ? '+' : '') + pct(p * dec - 1) : '—').padStart(8)}`); });
  const miss = [...pmap.keys()].filter(t => !used.has(t)); if (miss.length) console.log(`  in the field but not on the book: ${miss.join(', ')}`);
}
function loadP(k) { const f = path.join(CACHE, k + '_params.json'); return fs.existsSync(f) ? JSON.parse(fs.readFileSync(f, 'utf8')) : null; }
function saveP(k, P) { fs.writeFileSync(path.join(CACHE, k + '_params.json'), JSON.stringify(P)); }

if (comp === 'rwc') await runRWC(); else await runECC();
