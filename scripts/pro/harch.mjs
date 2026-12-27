// hockeyarchives.info season pages -> game lists (built 2026-12-20 for the Czech, Slovak and German leagues; used by euhockey.mjs).
// One static page per league-season with every dated result (overtime "a.p." / shootout "t.a.b." flags), the final table and every playoff game.
// robots.txt allows it; one request at a time, finished seasons cached for good in %TEMP%\pro_bp_cache\harch. Pages exist from the 1990s on.
// The league sites themselves: hockeyslovakia.sk blocks automated reading (left alone), penny-del.org's archive stops at 2017-18.
import fs from 'node:fs'; import os from 'node:os'; import path from 'node:path';
const DIR = path.join(os.tmpdir(), 'pro_bp_cache', 'harch'); fs.mkdirSync(DIR, {recursive: true});
const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36';
export const strip = s => s.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().trim();
const MON = {janvier: 1, fevrier: 2, mars: 3, avril: 4, mai: 5, juin: 6, juillet: 7, aout: 8, septembre: 9, octobre: 10, novembre: 11, decembre: 12};
const ENT = {nbsp: ' ', amp: '&', lt: '<', gt: '>', quot: '"', szlig: 'ß'};
const ACC = {acute: '\u0301', grave: '\u0300', circ: '\u0302', uml: '\u0308', cedil: '\u0327', caron: '\u030c', tilde: '\u0303'};
async function page(L, Y, live) {
  const f = path.join(DIR, `${L}${Y}.htm`);
  if (fs.existsSync(f) && (!live || Date.now() - fs.statSync(f).mtimeMs < 6 * 3600e3)) return fs.readFileSync(f);
  for (let a = 0; a < 3; a++) { try { const r = await fetch(`https://www.hockeyarchives.info/${L}${Y}.htm`, {headers: {'User-Agent': UA}, signal: AbortSignal.timeout(60e3)});
    if (r.ok) { const b = Buffer.from(await r.arrayBuffer()); fs.writeFileSync(f, b); await new Promise(q => setTimeout(q, 700)); return b; } if (r.status === 404) return null; } catch {} await new Promise(q => setTimeout(q, 1500 * (a + 1))); }
  return fs.existsSync(f) ? fs.readFileSync(f) : null;
}
function lines(b) {
  let s = b.toString('utf8'); if ((s.match(/\uFFFD/g) || []).length > 5) s = new TextDecoder(/windows-1250|iso-8859-2/i.test(s.slice(0, 2000)) ? 'windows-1250' : 'windows-1252').decode(b);
  s = s.replace(/<(script|style)[\s\S]*?<\/\1>/gi, '').replace(/[\r\n]+/g, ' ').replace(/<\/?(tr|p|br|h\d|div|table|ul|li|hr|center)\b[^>]*>/gi, '\n').replace(/<\/t[dh]>/gi, ' ').replace(/<[^>]+>/g, '')
    .replace(/&([a-z]+) ([a-z]+);/gi, (m, a, c) => /^[a-z](a|ac|iac|acu|gr|ca)/i.test(a) ? `&${a}${c};` : m)
    .replace(/&#(\d+);/g, (_, n) => String.fromCodePoint(+n)).replace(/&#x([0-9a-f]+);/gi, (_, n) => String.fromCodePoint(parseInt(n, 16)))
    .replace(/&([a-z])(acute|grave|circ|uml|cedil|caron|tilde);/gi, (_, c, k) => (c + ACC[k.toLowerCase()]).normalize('NFC')).replace(/&([a-z]+);/gi, (m, n) => ENT[n] ?? m);
  return s.split('\n').map(x => x.replace(/[\s\u00a0]+/g, ' ').trim()).filter(Boolean);
}
const ymd = (d, m, Y) => `${m >= 7 ? Y - 1 : Y}-${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
function dates(s, Y) { const out = []; let pend = []; for (const t of strip(s).replace(/(\d+)er\b/g, '$1').matchAll(/\d{4}|(\d{1,2})(?:\/\d{1,2})?(?!\d)|([a-z]+)/g)) { if (t[1]) { if (+t[1] >= 1 && +t[1] <= 31) pend.push(+t[1]); } else if (t[2] && MON[t[2]]) { for (const d of pend) out.push(ymd(d, MON[t[2]], Y)); pend = []; } } return out; }
const GR = /([^()\[\]\d][^()\[\]]*?) [-–] ([^()\[\]]+?) (\d+)-(\d+)\*?( ?a\.? ?p\.?(?![a-z])| ?t\.? ?a\.? ?b\.?(?![a-z]))?(?: ?\(([^)]*)\))?((?: ?\[[^\]]*\])*)/g;
const START = {Slovaquie: /^Extraliga$/i, Tcheque: /^Extraliga$/i, Allemagne: /^DEL$/};
const clean = (s, al) => { let k = strip(s.replace(/^.*\d\d\/\d\d\/\d{4} ?/, '').replace(/^[\s,.;:*•/\d-]+/, '').replace(/^.*(aux tirs au but|avril|mars) /, '')); return al[k] || k; };
// -> {games: [{d, h, a, hn, an, hs, as, fin, final, ot, rd}], order: [ids, the published final table]}
export async function harch(L, Y, {alias = {}, names = {}, live = false} = {}) {
  const b = await page(L, Y, live); if (!b) return {games: [], order: []};
  const T = lines(b); let i = T.findIndex(x => START[L].test(x)); if (i < 0) i = T.findIndex(x => /journée/.test(x)) - 1;
  let ph = 'reg', rd = '', cur = null, list = null, sawF = false, order = []; const reg = [], po = [];
  const mk = (g, d) => { const h = clean(g[1], alias), a = clean(g[2], alias); return {d, h, a, hn: names[h] || h, an: names[a] || a, hs: +g[3], as: +g[4], fin: true, ot: !!g[5]}; }, ok = q => q.h.length <= 24 && q.a.length <= 24 && q.h !== q.a;   // longer = a sentence that happens to hold a score
  for (let x of T.slice(i + 1)) {
    if (/^Pts V/.test(x) && reg.length > 100) { let s = ' ' + strip(x); const seen = new Set(reg.flatMap(g => [g.h, g.a])), at = {};
      for (const [k, id] of [...[...seen].map(t => [t, t]), ...Object.entries(alias).filter(([, v]) => seen.has(v))].sort((p, q) => q[0].length - p[0].length)) { const q = s.indexOf(k); if (q < 0 || at[id] != null) continue; at[id] = q; s = s.slice(0, q) + '#'.repeat(k.length) + s.slice(q + k.length); }   // longest names first (Berlin Capitals before Berlin)
      const o = Object.keys(at).sort((p, q) => at[p] - at[q]); if (ph === 'reg') order.push(o); continue; }
    const gs = x.length > 60 && !/ [-–] .* \d+-\d+/.test(x) ? [] : [...x.replace(/ (par forfait|sur tapis vert)\*?/g, ' ').matchAll(GR)];
    if (!gs.length || (x.length < 130 && /^(classement|quarts?|demi|finales?\b|tour pr|pré|barrage)/i.test(x))) {
      const s = strip(x); if (x.length > 130 || /annule/.test(s)) continue;
      if (/^(tour preliminaire|pre-play-offs?|barrages (de qualification|d.acces aux play-offs)( \(|$)|quarts? de finale|demi-finales?|finales?( \(|$))/.test(s)) {
        if (sawF && !/^finale/.test(s)) break; ph = 'po'; rd = /^finale/.test(s) ? 'F' : /^demi/.test(s) ? 'SF' : /^quart/.test(s) ? 'QF' : 'PRE'; const d = dates(x, Y); list = d.length ? d : null; continue; }
      if (/^(barrages?\b|poule de (maintien|promotion)|match pour la troisieme|play-?downs?|play-?outs?|troisieme place)/.test(s)) { if (sawF) break; if (ph === 'po' || !/^poule/.test(s) || reg.length > 300) ph = 'skip'; continue; }
      if (reg.length && /^(1\. ?liga|i\. ?liga|2\. ?liga|1re ligue|slovenska hokejova|del ?2|2\. ?bundesliga|ii\. ?bundesliga|bundesliga 2|coupe)/.test(s)) break;
      const j = /journee|match|tour/.test(s) ? dates(x.includes('(') ? x.slice(x.indexOf('(')) : x.replace(/^\d+\S* journée/, ''), Y) : []; if (j.length && ph === 'reg') { cur = j[0]; continue; }
      if (ph === 'po') { const d = dates(x, Y); if (d.length >= 2 && /^\d/.test(s)) list = d; } else if (ph === 'reg' && /^\(?(lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche)/.test(s)) { const d = dates(x, Y); if (d.length) cur = d[0]; }
      continue; }
    if (ph === 'skip') continue;
    let pre = /^(\d\d)\/(\d\d)\/(\d{4})/.exec(x), at = 0;
    for (const g of gs) {
      const br = [...(g[7] || '').matchAll(/\[([^\]]*)\]/g)].map(m => dates(m[1], Y)).find(a => a.length);
      const dd = [...x.slice(at, g.index + g[1].length).matchAll(/(\d\d)\/(\d\d)\/(\d{4})/g)].pop(); at = g.index + g[0].length;
      if (ph === 'po') { const q = mk(g, null); if (!ok(q)) continue; const kk = rd + [q.h, q.a].sort().join('|'), n = po.filter(p => p.kk === kk).length;
        if (sawF && rd === 'F' && kk !== po.filter(p => p.rd === 'F')[0].kk) continue;
        q.d = br ? br[0] : dd ? `${dd[3]}-${dd[2]}-${dd[1]}` : list ? (list[n] || list.at(-1)) : cur; po.push({...q, final: true, rd, kk}); if (rd === 'F') sawF = true; }
      else { const q = mk(g, br ? br[0] : dd ? `${dd[3]}-${dd[2]}-${dd[1]}` : cur); if (ok(q)) reg.push({...q, final: false}); } }
  }
  return {games: [...reg, ...po.map(({kk, ...g}) => g)], order};
}

// ---------- this season, from the leagues' own pages (results + the games still to play) ----------
const txt = h => h.replace(/<[^>]+>/g, ' ').replace(/&nbsp;?/g, ' ').replace(/&amp;/g, '&').replace(/[\s\u00a0\ufeff]+/g, ' ').trim();
// (2026-12-27) full browser headers + the reason on failure: hokej.cz sits behind Cloudflare, and a bot build that can't reach it used to die as a bare 'exit status 1'
const HDR = {'User-Agent': UA, Accept: 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8', 'Accept-Language': 'cs,en;q=0.8'};
async function get(u) { let why = ''; for (let a = 0; a < 3; a++) { try { const r = await fetch(u, {headers: HDR, signal: AbortSignal.timeout(60e3)}); if (r.ok) return await r.text(); why = `HTTP ${r.status}${r.headers.get('cf-mitigated') ? ' (Cloudflare challenge)' : r.headers.get('server') === 'cloudflare' ? ' (Cloudflare)' : ''}`; } catch (e) { why = e.name === 'TimeoutError' ? 'timed out' : e.message; } await new Promise(q => setTimeout(q, 1500 * (a + 1))); }
  console.error(`${new URL(u).host}: ${why}`); return null; }
// (2026-12-27) REPO COPY: hokej.cz answers GitHub's servers with a Cloudflare challenge (HTTP 403), so the bot can never pull the Czech games.
// Every successful pull (on the user's PC) also writes data/live/<name> = {pulled, games}; commit it and the bot falls back to it when its own pull
// fails -- up to 14 days old, then it fails loudly again (the site keeps its last good board). Refresh: node scripts/pro/euhockey.mjs czech live, commit data/live/.
const REPO_LIVE = path.join(path.dirname(new URL(import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1')), '..', '..', 'data', 'live');
async function cachedJSON(name, hours, make, {repo = false} = {}) {   // a failed pull falls back to the saved copy for 4 days (or the repo copy), then fails loudly (the site keeps its old board) -- never a board without the games left
  const f = path.join(DIR, name), age = fs.existsSync(f) ? (Date.now() - fs.statSync(f).mtimeMs) / 3600e3 : Infinity, read = () => JSON.parse(fs.readFileSync(f, 'utf8'));
  if (age < hours) return read();
  let j = null; try { j = await make(); } catch (e) { console.error(`${name}: ${e.message}`); }
  if (j?.length) { fs.writeFileSync(f, JSON.stringify(j));
    if (repo) { fs.mkdirSync(REPO_LIVE, {recursive: true}); fs.writeFileSync(path.join(REPO_LIVE, name), JSON.stringify({pulled: new Date().toISOString(), games: j})); }
    return j; }
  const rf = path.join(REPO_LIVE, name), rc = repo && fs.existsSync(rf) ? JSON.parse(fs.readFileSync(rf, 'utf8')) : null, rAge = rc ? (Date.now() - Date.parse(rc.pulled)) / 3600e3 : Infinity;
  if (rc && rAge < Math.min(age, 14 * 24) && rc.games?.length) { console.error(`${name}: pull failed, using the repo copy pulled ${rc.pulled.slice(0, 10)} (${Math.round(rAge / 24)} d ago; results after that are simulated)`); return rc.games; }
  if (age < 96) { console.error(`${name}: pull failed, using the copy from ${Math.round(age)} h ago`); return read(); }
  const m = new Date().getMonth(); if (m >= 6 && m <= 8) return [];   // July-September: next season's schedule may not be out yet
  console.error(`${name}: no schedule data${repo ? ` (repo copy ${rc ? `too old: ${rc.pulled.slice(0, 10)}` : 'missing'} -- run node scripts/pro/euhockey.mjs czech live on the PC and commit data/live/)` : ''}`); process.exit(1); }
const inSeason = (Y, d) => d >= `${Y - 1}-08-01` && d <= `${Y}-06-30`;
// playoff games = any game after a club's last regular-season one (the DEL pages carry no reliable round code)
function flagFinals(G, R) { const n = {}; G.sort((x, y) => x.d.localeCompare(y.d)); for (const g of G) { n[g.h] = (n[g.h] || 0) + 1; n[g.a] = (n[g.a] || 0) + 1; g.final = n[g.h] > R || n[g.a] > R; } return G; }
// hokej.cz (robots.txt: allow all): regular season = the "Tipsport extraliga" competition, playoffs = "... play off". Page = one .body-match per game.
const CZ = [['ceske budejovice', 'budejovice'], ['karlovy vary', 'karlovy vary'], ['pardubice', 'pardubice'], ['brno', 'kometa'], ['trinec', 'trinec'], ['olomouc', 'olomouc'], ['sparta prague', 'sparta'], ['plzen', 'plzen'], ['litvinov', 'litvinov'], ['vitkovice', 'vitkovice'],
  ['hradec kralove', 'mountfield'], ['hradec kralove', 'hradec'], ['mlada boleslav', 'boleslav'], ['liberec', 'liberec'], ['kladno', 'kladno'], ['zlin', 'zlin'], ['slavia prague', 'slavia'], ['jihlava', 'jihlava'], ['vsetin', 'vsetin'], ['chomutov', 'chomutov']];
export const liveCzech = (Y, names) => cachedJSON(`live_cz_${Y}.json`, 6, async () => {
  const base = `https://www.hokej.cz/tipsport-extraliga/zapasy?matchList-filter-season=${Y - 1}`, p0 = await get(base); if (!p0) return null;
  const comps = [...new Map([...p0.matchAll(/<option value="(\d+)"[^>]*>([^<]*)/g)].map(m => [m[1], m[2]])).entries()].filter(([v, n]) => +v > 4000 && /extraliga$|play ?off/i.test(strip(n)) && !/baraz|o extraligu/i.test(strip(n))), out = [];
  for (const [v, n] of comps) { await new Promise(q => setTimeout(q, 700)); const h = await get(`${base}&matchList-filter-competition=${v}&matchList-filter-round=0&matchList-view-displayAll=1`); if (!h) return null;
    for (const b of h.split('<div class="body-match">').slice(1)) { const alt = [...b.matchAll(/ alt="([^"]+)"/g)].map(m => strip(m[1])), id = a => CZ.find(([, k]) => a?.includes(k))?.[0], H = id(alt[0]), A = id(alt[1]), dt = /(\d{1,2})\. ?(\d{1,2})\. ?(\d{4})/.exec(b.slice(0, 4000)); if (!H || !A || !dt || !inSeason(Y, `${dt[3]}-${dt[2].padStart(2, '0')}-${dt[1].padStart(2, '0')}`)) continue;
      const sc = [...b.matchAll(/class="match-score[^"]*">\s*(\d+)\s*</g)].map(m => +m[1]), t = strip(txt(b.slice(0, 4000))), fin = sc.length >= 2 && /konec|prodlouzeni|najezdech/.test(t);
      out.push({d: `${dt[3]}-${dt[2].padStart(2, '0')}-${dt[1].padStart(2, '0')}`, h: H, a: A, hn: names[H] || H, an: names[A] || A, hs: fin ? sc[0] : null, as: fin ? sc[1] : null, fin, final: /play/i.test(n), ot: fin && /prodlouzeni|najezdech/.test(t)}); } }
  return out; }, {repo: true});
// penny-del.org team schedule pages (robots.txt allows /teams): date | round | home | away | "4 - 2" / "5 - 6 (SO)"
const DE = [['eisbaren berlin', 'eisbaren'], ['munich', 'munchen'], ['mannheim', 'mannheim'], ['cologne', 'kolner'], ['straubing', 'straubing'], ['bremerhaven', 'bremerhaven'], ['ingolstadt', 'ingolstadt'], ['nuremberg', 'nurnberg'], ['augsbourg', 'augsburg'], ['schwenningen', 'schwenning'],
  ['wolfsburg', 'wolfsburg'], ['krefeld', 'krefeld'], ['iserlohn', 'iserlohn'], ['francfort', 'frankfurt'], ['dusseldorf', 'dusseldorf'], ['dresde', 'dresd'], ['bietigheim', 'bietigheim'], ['kassel', 'kassel']];
export const liveDel = (Y, names) => cachedJSON(`live_de_${Y}.json`, 6, async () => {
  const p0 = await get('https://www.penny-del.org/spiele'); if (!p0) return null; const teams = [...new Set([...p0.matchAll(/\/teams\/([a-z][a-z0-9-]+)\//g)].map(m => m[1]))], S = new Map();
  for (const t of teams) { await new Promise(q => setTimeout(q, 600)); const h = await get(`https://www.penny-del.org/teams/${t}/spielplan`); if (!h) return null;
    for (const [r] of h.matchAll(/<tr[\s\S]*?<\/tr>/g)) { const x = txt(r), dt = /^(\d\d)\.(\d\d)\.(\d{4})/.exec(x); if (!dt) continue;
      const s = strip(x), hit = DE.map(([id, k]) => [id, s.indexOf(k)]).filter(q => q[1] >= 0).sort((a, b) => a[1] - b[1]); if (hit.length !== 2 || !inSeason(Y, `${dt[3]}-${dt[2]}-${dt[1]}`)) continue; const [[H], [A]] = hit;
      const sc = /(\d+) - (\d+)(?: \((\w+)\))?/.exec(x.slice(10)), d = `${dt[3]}-${dt[2]}-${dt[1]}`, fin = !!sc && sc[1] !== sc[2];
      S.set([d, H, A].join('|'), {d, h: H, a: A, hn: names[H] || H, an: names[A] || A, hs: fin ? +sc[1] : null, as: fin ? +sc[2] : null, fin, final: false, ot: fin && !!sc[3]}); } }
  return flagFinals([...S.values()], 52); });
