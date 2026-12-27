// UEFA club competitions title engine (built 2026-12-14): Champions League (ucl), Europa League incl. the UEFA Cup group era (uel), Conference League (uecl).
// Data: ESPN soccer scoreboards -- uefa.champions, uefa.europa (2009-10 on), uefa.uefa (UEFA Cup 2001-09), uefa.europa.conf -- for the competitions
// (qualifiers included, they link the small leagues), plus ESPN domestic top flights (whatever ESPN has: eng/esp/ger/ita/fra/ned/sco from 2003,
// por/bel/tur/aut/gre/rus/den/sui/nor/swe/irl/rou/isr/cyp from ~2009) for club strength. Cache: %TEMP%/pro_bp_cache/uefa
// ClubElo (the first choice for cross-league strength) was NOT reachable on 2026-12-14: api.clubelo.com timed out on ports 80 and 443 in repeated
// tries, and clubelo.com's club pages only carry ratings since 2023. So strength = the house goals model (soccer.mjs / ligamx.mjs logic, copied:
// Poisson goals, attack x defence x home edge, recency half-life, shrunk toward average) fitted on ALL those matches at once, so the European ties
// put every league on one scale. Clubs seen only in European matches (no ESPN domestic league) shrink toward a tuned weaker prior.
// Formats (by season start year S):
//   G32  ucl 2003-2023: 8 groups of 4 (double round robin), top 2 -> R16 (winner v runner-up, not same group / country, winner hosts leg 2), 3rd -> UEFA Cup / EL
//   U40  uel 2004-2008 (UEFA Cup): 8 groups of 5 (single round robin), top 3 + 8 UCL 3rds -> R32 (approx. draw: winners v 3rds, runners-up v UCL 3rds)
//   E48  uel 2009-2020: 12 groups of 4, top 2 + 8 UCL 3rds -> R32 (seeded = 12 winners + 4 best UCL 3rds; not same group / country)
//   E32K uel/uecl 2021-2023: 8 groups of 4; winners -> R16; runners-up v the 3rds dropping from the competition above (UCL -> EL, EL -> ECL) in a KO play-off
//   L36  all three 2024 on: 36-team league phase (8 games, ECL 6), 1-8 -> R16, 9-24 -> KO play-off (9/10 v 23/24 ...), fixed bracket to the final
// Two-legged ties; away goals (incl. in extra time) while S <= 2020; level after 180 min -> 30 min extra time at the 2nd-leg host -> penalties (coin flip).
// Finals: one match, neutral, extra time, penalties. Later rounds use random open draws (UCL/EL before 2024) or the fixed bracket (2024 on).
// UEFA Cup 2001-03 (no group stage) and UCL 2001-02 (second group stage) are not in the title test.
//   node uefa.mjs check                           seasons, formats, champions, fields
//   node uefa.mjs backtest                        match tuning (1st half) + title test at two checkpoints, two halves, vs equal odds / rating-only / coefficient
//   node uefa.mjs dump [--only uel]                every club's profile the day the knockout field is set -> baseball-blueprint/study/data/uel.json (2026-12-27, for study/criteria.mjs)
//   node uefa.mjs live --only uel --light --export file   the site's Europa League board (2026-12-20, user: "Add Europa league"; odds frozen once the knockouts start)
//   node uefa.mjs live [--book-uel "..."] [--book-uecl "..."] [--book-ucl "..."] [--sims N]   current boards (rest of the league phase + knockouts simulated)
// NO KALSHI / Polymarket / sportsbook feeds / Odds API: prices only from the user's screenshots.
import fs from 'node:fs'; import os from 'node:os'; import path from 'node:path';
import {rankRows, score as tierScore, cutLabel} from './tiers.mjs';

const CACHE = path.join(os.tmpdir(), 'pro_bp_cache', 'uefa'); fs.mkdirSync(CACHE, {recursive: true});
const TUNED = {half: 730, k: 5, rho: 0, op: 0.55, wU: 4, sig: 0.1, s: 1, hE: 1, sK: 1.1};   // fallback = what `backtest` wrote 2026-12-14 (round 2, seed 0; a seed-1 rerun chose sig 0.2 / sK 1.2 -- both within noise) -- keep equal by hand
const loadP = () => { const f = path.join(CACHE, 'params.json'); return fs.existsSync(f) ? {...TUNED, ...JSON.parse(fs.readFileSync(f, 'utf8'))} : TUNED; };
const sleep = ms => new Promise(r => setTimeout(r, ms));
async function getJson(u) { for (let a = 0; a < 5; a++) { try { const r = await fetch(u, {signal: AbortSignal.timeout(30e3)}); if (r.ok) { const t = await r.text(); return t.trim() ? JSON.parse(t) : null; } if (r.status === 404 || r.status === 400) return null; } catch {} await sleep(800 * (a + 1)); } throw new Error('fetch failed ' + u); }

const [mode = 'live', ...rest] = process.argv.slice(2);
const arg = k => { const i = rest.indexOf(k); return i >= 0 ? rest[i + 1] : null; };
const REAL_TODAY = new Date().toLocaleDateString('en-CA');
const today = process.env.BP_TODAY || REAL_TODAY;
const addDays = (d, n) => new Date(Date.parse(d + 'T12:00:00Z') + n * 864e5).toISOString().slice(0, 10);
const mean = a => a.length ? a.reduce((s, v) => s + v, 0) / a.length : NaN;
const LLf = p => -Math.log(Math.max(p, 1e-4));
const fairAm = p => p < 0.0005 ? '—' : p >= 0.5 ? '-' + Math.round(100 * p / (1 - p)) : '+' + Math.round(100 * (1 - p) / p);
function rng(seed = 20261214) { let a = seed >>> 0; return () => { a = (a + 0x6D2B79F5) >>> 0; let t = a; t = Math.imul(t ^ (t >>> 15), t | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61); return ((t ^ (t >>> 14)) >>> 0) / 4294967296; }; }

// ---------------------------------------------------------------- data
const COMPS = {ucl: 'Champions League', uel: 'Europa League / UEFA Cup', uecl: 'Conference League'};
const DOM = {'eng.1': 'ENG', 'esp.1': 'ESP', 'ger.1': 'GER', 'ita.1': 'ITA', 'fra.1': 'FRA', 'por.1': 'POR', 'ned.1': 'NED', 'bel.1': 'BEL', 'tur.1': 'TUR', 'sco.1': 'SCO',
  'aut.1': 'AUT', 'gre.1': 'GRE', 'rus.1': 'RUS', 'den.1': 'DEN', 'sui.1': 'SUI', 'nor.1': 'NOR', 'swe.1': 'SWE', 'irl.1': 'IRL', 'rou.1': 'ROU', 'isr.1': 'ISR', 'cyp.1': 'CYP', 'cze.1': 'CZE'};
// 2nd round (2026-12-14, the user asked to get the EL board to fair): ESPN has no Croatian / Czech / Serbian / Hungarian / Polish / Ukrainian / Bulgarian / Slovenian
// league (checked the full ESPN soccer league list -- 220 leagues), so those stay Europe-only. Added: the 2nd tiers ESPN carries (promoted clubs get a rating),
// the domestic cups (link the tiers; cup-only clubs keep the outsider prior) and the separate UEFA qualifying feeds (ESPN moved qualifiers there from 2020).
const DOM2 = {'eng.2': 'ENG', 'esp.2': 'ESP', 'ger.2': 'GER', 'ita.2': 'ITA', 'fra.2': 'FRA', 'ned.2': 'NED', 'sco.2': 'SCO'};
const CUPS = {'eng.fa': 'ENG', 'eng.league_cup': 'ENG', 'esp.copa_del_rey': 'ESP', 'ger.dfb_pokal': 'GER', 'ita.coppa_italia': 'ITA', 'fra.coupe_de_france': 'FRA', 'por.taca.portugal': 'POR', 'ned.cup': 'NED', 'sco.tennents': 'SCO'};
const QUALS = ['uefa.champions_qual', 'uefa.europa_qual', 'uefa.europa.conf_qual'];
const DATA2 = !process.env.UEFA_V1;   // UEFA_V1=1 reproduces the first-round data (top flights + main UEFA feeds only)
async function espnYear(code, Y) {   // one calendar year of one ESPN league -> rows (past years cached for good, this year for 3 hours)
  const f = path.join(CACHE, `${code}_${Y}.json`), realY = +REAL_TODAY.slice(0, 4);
  if (fs.existsSync(f) && (Y < realY || Date.now() - fs.statSync(f).mtimeMs < 3 * 3600e3)) return JSON.parse(fs.readFileSync(f, 'utf8'));
  const j = await getJson(`https://site.api.espn.com/apis/site/v2/sports/soccer/${code}/scoreboard?dates=${Y}&limit=1000`), rows = [];
  const num = s => s === '' || s == null ? null : +s;
  for (const e of (j?.events || [])) {
    const c = (e.competitions || [])[0]; if (!c) continue;
    const H = c.competitors.find(x => x.homeAway === 'home'), A = c.competitors.find(x => x.homeAway === 'away'); if (!H || !A) continue;
    rows.push({id: e.id, d: (e.date || '').slice(0, 10), S: +e.season?.year, slug: e.season?.slug || '', h: String(H.team.id), a: String(A.team.id), hn: H.team.displayName, an: A.team.displayName,
      hs: num(H.score), as: num(A.score), st: c.status?.type?.name || '', fin: !!c.status?.type?.completed, hw: !!H.winner, aw: !!A.winner, hso: H.shootoutScore ?? null, aso: A.shootoutScore ?? null, neutral: !!c.neutralSite});
  }
  fs.writeFileSync(f, JSON.stringify(rows));
  return rows;
}
async function loadAll() {
  const realY = +REAL_TODAY.slice(0, 4), U = [], D = [];
  const jobs = [];
  // --light (2026-12-20, the site's builder): only the last 8 years -- with a 2-year half-life older matches carry < 7% weight each
  for (let Y = rest.includes('--light') ? realY - 7 : 2001; Y <= realY + 1; Y++) {
    jobs.push(espnYear('uefa.champions', Y).then(r => r.forEach(g => U.push({...g, L: 'ucl'}))));
    if (Y <= 2009) jobs.push(espnYear('uefa.uefa', Y).then(r => r.forEach(g => U.push({...g, L: 'uel'}))));
    if (Y >= 2009) jobs.push(espnYear('uefa.europa', Y).then(r => r.forEach(g => U.push({...g, L: 'uel'}))));
    if (Y >= 2021) jobs.push(espnYear('uefa.europa.conf', Y).then(r => r.forEach(g => U.push({...g, L: 'uecl'}))));
    if (Y <= realY) for (const [code, cty] of Object.entries(DOM)) jobs.push(espnYear(code, Y).then(r => r.forEach(g => D.push({...g, L: code, cty}))));
    if (DATA2 && Y <= realY) { for (const [code, cty] of Object.entries(DOM2)) jobs.push(espnYear(code, Y).then(r => r.forEach(g => D.push({...g, L: code, cty}))));
      for (const [code, cty] of Object.entries(CUPS)) jobs.push(espnYear(code, Y).then(r => r.forEach(g => D.push({...g, L: code, cty, cup: true}))));
      if (Y >= 2019) for (const code of QUALS) jobs.push(espnYear(code, Y).then(r => r.forEach(g => U.push({...g, L: 'q', slug: 'qualifying ' + g.slug})))); }
    if (jobs.length > 40) { await Promise.all(jobs.splice(0)); }
  }
  await Promise.all(jobs);
  const dedupe = rows => { const m = new Map(); for (const g of rows) if (!m.has(g.id) || g.fin) m.set(g.id, g); return [...m.values()].sort((x, y) => x.d.localeCompare(y.d) || x.id.localeCompare(y.id)); };
  const UE = dedupe(U).filter(g => g.fin || !/CANCEL|POSTPONED|ABANDON|SUSPEND|FORFEIT/i.test(g.st));
  const DO = dedupe(D).filter(g => g.fin && g.hs != null);
  const NM = new Map(), CTY = new Map();
  for (const g of [...DO, ...UE]) { NM.set(g.h, g.hn); NM.set(g.a, g.an); g.t = Date.parse(g.d + 'T12:00:00Z') / 864e5; }
  for (const g of DO) if (!g.cup) { CTY.set(g.h, g.cty); CTY.set(g.a, g.cty); }
  return {UE, DO, NM, CTY};
}
const isQual = s => /qualif|preliminary|play-?off-round|^playoffs$|^qualifying-round$/i.test(s);
const isGroupSlug = s => /group-stage|league-phase|^\d{4}-first-round$|^\d{4}-second-round$/i.test(s);
function fmtOf(L, S) {
  if (L === 'ucl') return S < 2003 ? null : S <= 2023 ? 'G32' : 'L36';
  if (L === 'uel') return S < 2004 ? null : S <= 2008 ? 'U40' : S <= 2020 ? 'E48' : S <= 2023 ? 'E32K' : 'L36';
  if (L === 'uecl') return S < 2021 ? null : S <= 2023 ? 'E32K' : 'L36';
}
const SRC = {uel: 'ucl', uecl: 'uel'};   // where 3rd-placed group teams drop in from
const hasDrop = (L, S) => (L === 'uel' && S >= 2004 && S <= 2023) || (L === 'uecl' && S >= 2021 && S <= 2023);
const pairKey = g => [g.h, g.a].sort().join('|');
const CHAMP_FIX = {uel2006: 'Sevilla'};   // ESPN: 2007 UEFA Cup final 2-2, STATUS_FINAL_PEN without the shootout score (Sevilla won 3-1 on penalties)
const GRP_FIX = {uel2005: {d: '2005-12-01', wrong: 'F.C. København', right: 'Crvena Zvezda', id: rows => rows.find(g => g.hn === 'Crvena Zvezda' || g.an === 'Crvena Zvezda') && (rows.find(g => g.hn === 'Crvena Zvezda')?.h ?? rows.find(g => g.an === 'Crvena Zvezda').a)}};   // ESPN filed Red Star's home win over Roma under Copenhagen
function season(UE, L, S) {   // one competition-season: group phase, knockout rounds, champion
  const rows = UE.filter(g => g.L === L && g.S === S);
  let grp = rows.filter(g => isGroupSlug(g.slug));
  if (!grp.length) return null;
  // ESPN glitches: the same group match filed twice (EL 2011 matchday 1, once with an alias team id) -> keep the copy whose teams play the phase most
  const cnt = new Map(); for (const g of grp) for (const t of [g.h, g.a]) cnt.set(t, (cnt.get(t) || 0) + 1);
  const seen = new Map(); grp = grp.filter(g => { const k = g.d + '|' + g.hs + '|' + g.as, o = (seen.get(k) || []).find(x => x.h === g.h || x.a === g.a);
    if (o && g.fin && o.fin && (cnt.get(g.h) + cnt.get(g.a)) <= (cnt.get(o.h) + cnt.get(o.a))) return false; if (!seen.has(k)) seen.set(k, []); seen.get(k).push(g); return true; });
  const keepIds = new Set(grp.map(g => g.id)), dupIds = new Set(rows.filter(g => isGroupSlug(g.slug) && !keepIds.has(g.id)).map(g => g.id));
  for (const id of dupIds) { const i = grp.findIndex(x => x.id === id); if (i >= 0) grp.splice(i, 1); }
  grp = grp.map(g => GRP_FIX[L + S] && g.d === GRP_FIX[L + S].d && g.hn === GRP_FIX[L + S].wrong ? {...g, h: GRP_FIX[L + S].id(rows), hn: GRP_FIX[L + S].right} : g);
  const g0 = grp.map(g => g.d).sort()[0];
  const koRows = rows.filter(g => !isGroupSlug(g.slug) && !isQual(g.slug) && g.d > g0 && !(L === 'uel' && S <= 2008 && /^first-round$/.test(g.slug)));
  const bySlug = new Map(); for (const g of koRows) { if (!bySlug.has(g.slug)) bySlug.set(g.slug, []); bySlug.get(g.slug).push(g); }
  const rounds = [...bySlug.entries()].map(([slug, gs]) => ({slug, gs, first: gs.map(g => g.d).sort()[0]})).sort((a, b) => a.first.localeCompare(b.first));
  // groups = connected components of the group-phase fixture graph (league phase = one big component)
  const par = new Map(), find = x => { while (par.get(x) !== x) { par.set(x, par.get(par.get(x))); x = par.get(x); } return x; };
  for (const g of grp) for (const t of [g.h, g.a]) if (!par.has(t)) par.set(t, t);
  for (const g of grp) par.set(find(g.h), find(g.a));
  const comp = new Map(); for (const t of par.keys()) { const r = find(t); if (!comp.has(r)) comp.set(r, []); comp.get(r).push(t); }
  const groups = [...comp.values()].sort((a, b) => b.length - a.length);
  const fin = rounds.find(r => r.slug === 'final'); let champ = null;
  if (CHAMP_FIX[L + S]) { const g = fin?.gs[0]; champ = g ? (g.hn.includes(CHAMP_FIX[L + S]) ? g.h : g.a) : null; } else
  if (fin && fin.gs.length && fin.gs[fin.gs.length - 1].fin) { const g = fin.gs[fin.gs.length - 1];
    champ = g.hs !== g.as ? (g.hs > g.as ? g.h : g.a) : g.hso != null && g.aso != null && g.hso !== g.aso ? (g.hso > g.aso ? g.h : g.a) : g.hw ? g.h : g.aw ? g.a : null; }
  return {L, S, fmt: fmtOf(L, S), rows, grp, rounds, groups, champ, start: g0, koStart: rounds[0]?.first || null, teams: [...par.keys()]};
}

// ---------------------------------------------------------------- model (fit logic copied from soccer.mjs / ligamx.mjs; + European-match weight wU and the outsider prior op)
function fit(DO, UE, asOf, P) {
  const t0 = Date.parse(asOf + 'T12:00:00Z') / 864e5, tlo = t0 - Math.min(3 * P.half, 1100);
  const G = [], isU = [];
  const bs = (arr, t) => { let lo = 0, hi = arr.length; while (lo < hi) { const m = (lo + hi) >> 1; if (arr[m].t < t) lo = m + 1; else hi = m; } return lo; };   // rows are sorted by date
  for (let i = bs(DO, tlo), e = bs(DO, t0); i < e; i++) { G.push(DO[i]); isU.push(false); }
  for (let i = bs(UE, tlo), e = bs(UE, t0); i < e; i++) { const g = UE[i]; if (g.fin && g.hs != null) { G.push(g); isU.push(true); } }
  if (!G.length) return null;
  const ids = [...new Set(G.flatMap(g => [g.h, g.a]))], ix = new Map(ids.map((t, i) => [t, i])), n = ids.length;
  const dom = new Uint8Array(n); G.forEach((g, i) => { if (!isU[i] && !g.cup) { dom[ix.get(g.h)] = 1; dom[ix.get(g.a)] = 1; } });
  const W = G.map((g, i) => Math.pow(0.5, (t0 - g.t) / P.half) * (isU[i] ? P.wU : 1));
  const hI = G.map(g => ix.get(g.h)), aI = G.map(g => ix.get(g.a)), neu = G.map(g => g.neutral), HS = G.map(g => g.hs), AS = G.map(g => g.as);
  const pa = new Float64Array(n), pd = new Float64Array(n); for (let t = 0; t < n; t++) { pa[t] = dom[t] ? 1 : P.op; pd[t] = dom[t] ? 1 : 1 / P.op; }
  const a = new Float64Array(n).fill(1), d = new Float64Array(n).fill(1);
  let sw = 0, gh = 0, ga = 0; for (let i = 0; i < G.length; i++) { sw += W[i]; gh += W[i] * HS[i]; ga += W[i] * AS[i]; }
  let mu = (gh + ga) / (2 * sw), H = gh / Math.max(ga, 1e-9);
  for (let it = 0; it < 30; it++) {
    const sa = new Float64Array(n), ea = new Float64Array(n), sd = new Float64Array(n), ed = new Float64Array(n);
    for (let i = 0; i < G.length; i++) {
      const x = W[i], h = hI[i], q = aI[i], hf = neu[i] ? Math.sqrt(H) : H, af = neu[i] ? Math.sqrt(H) : 1;
      sa[h] += x * HS[i]; ea[h] += x * mu * hf * d[q]; sa[q] += x * AS[i]; ea[q] += x * mu * af * d[h];
      sd[h] += x * AS[i]; ed[h] += x * mu * af * a[q]; sd[q] += x * HS[i]; ed[q] += x * mu * hf * a[h];
    }
    let ma = 0, md = 0;
    for (let t = 0; t < n; t++) { a[t] = (sa[t] + P.k * mu * pa[t]) / (ea[t] + P.k * mu); d[t] = (sd[t] + P.k * mu * pd[t]) / (ed[t] + P.k * mu); if (dom[t]) { ma += a[t]; md += d[t]; } }
    const nd = dom.reduce((s, v) => s + v, 0) || 1; ma /= nd; md /= nd; for (let t = 0; t < n; t++) { a[t] /= ma; d[t] /= md; }
    let ph = 0, pa2 = 0, nh = 0, na = 0;
    for (let i = 0; i < G.length; i++) { if (neu[i]) continue; const x = W[i]; ph += x * a[hI[i]] * d[aI[i]]; pa2 += x * a[aI[i]] * d[hI[i]]; nh += x * HS[i]; na += x * AS[i]; }
    H = (nh / ph) / (na / pa2); mu = na / pa2;
  }
  return {a: new Map(ids.map((t, i) => [t, a[i]])), d: new Map(ids.map((t, i) => [t, d[i]])), mu, H, rho: P.rho, op: P.op, s: P.s ?? 1, hE: P.hE ?? 1, sK: P.sK ?? 1};
}
const pois = (l, k) => { let p = Math.exp(-l); for (let i = 1; i <= k; i++) p *= l / i; return p; };
const GMAX = 10;
function lambdas(M, h, a, home) {   // home: true = h at home, false = neutral
  const f = rawF(M, h, a, home); return lamF(f, M.s, M.hE);
}
// raw factors of one match, then lambdas with s = European stretch (ratings ^ s: gaps in European games vs the all-match fit) and hE = European home-edge multiplier
function rawF(M, h, a, home) { return {ah: M.a.get(h) ?? M.op * 0.9, dh: M.d.get(h) ?? 1.1 / M.op, aa: M.a.get(a) ?? M.op * 0.9, da: M.d.get(a) ?? 1.1 / M.op, mu: M.mu, H: M.H, home}; }
function lamF(f, s = 1, hE = 1) { const hh = f.home ? f.H * hE : Math.sqrt(f.H);
  return [f.mu * hh * Math.pow(f.ah * f.da, s), f.mu * (f.home ? 1 : Math.sqrt(f.H)) * Math.pow(f.aa * f.dh, s)];
}
function wdlL(lh, la, rho) { let W = 0, D = 0, L = 0, s = 0;
  for (let i = 0; i <= GMAX; i++) { const pi = pois(lh, i); for (let j = 0; j <= GMAX; j++) { const p = pi * pois(la, j) * (i === j ? 1 + rho : 1); s += p; if (i > j) W += p; else if (i === j) D += p; else L += p; } }
  return [W / s, D / s, L / s]; }
const strength = (M, id) => Math.log((M.a.get(id) ?? M.op * 0.9) / (M.d.get(id) ?? 1.1 / M.op));

// ---------------------------------------------------------------- simulation
// ctx: team list -> indices; per-sim strength noise sig (rating uncertainty over the months to the final)
function makeCtx(M, ids, CTY, sig) {
  const ix = new Map(ids.map((t, i) => [t, i])), n = ids.length;
  const A = new Float64Array(n), D = new Float64Array(n), cty = ids.map(t => CTY.get(t) || 'X' + t);
  ids.forEach((t, i) => { A[i] = Math.pow(M.a.get(t) ?? M.op * 0.9, M.s); D[i] = Math.pow(M.d.get(t) ?? 1.1 / M.op, M.s); });
  return {ids, ix, n, A, D, cty, mu: M.mu, H: M.H * M.hE, sH: Math.sqrt(M.H), rho: M.rho, acc: 1 / (1 + M.rho), sig, sK: M.sK ?? 1, fA: new Float64Array(n), fD: new Float64Array(n)};
}
function noise(C, R) { for (let i = 0; i < C.n; i++) { if (!C.sig) { C.fA[i] = C.A[i]; C.fD[i] = C.D[i]; continue; }
  const z = Math.sqrt(-2 * Math.log(R() + 1e-12)) * Math.cos(2 * Math.PI * R()), f = Math.exp(C.sig * z); C.fA[i] = C.A[i] * Math.sqrt(f); C.fD[i] = C.D[i] / Math.sqrt(f); } }
function rp(l, R) { let k = 0, p = Math.exp(-l), s = p; const u = R(); while (u > s && k < 15) { k++; p *= l / k; s += p; } return k; }
function play(C, h, a, home, R, frac = 1, inflate = true, ko = false) {   // -> [goals h, goals a]; ko: knockout game, rating ratios ^ sK (C.sK, tuned on 1st-half ties)
  const k = ko ? C.sK : 1, lh = C.mu * (home ? C.H : C.sH) * Math.pow(C.fA[h] * C.fD[a], k) * frac, la = C.mu * (home ? 1 : C.sH) * Math.pow(C.fA[a] * C.fD[h], k) * frac;
  let x, y; do { x = rp(lh, R); y = rp(la, R); } while (inflate && x !== y && R() > C.acc); return [x, y];
}
function tie2(C, A, B, ag, R) {   // A hosts leg 1, B hosts leg 2; ag = away-goals rule. -> winner
  const [x1, y1] = play(C, A, B, true, R, 1, true, true), [x2, y2] = play(C, B, A, true, R, 1, true, true);   // x1 A goals, y1 B goals; x2 B goals, y2 A goals
  let gA = x1 + y2, gB = y1 + x2;
  if (gA !== gB) return gA > gB ? A : B;
  if (ag && y2 !== y1) return y2 > y1 ? A : B;
  const [e, f] = play(C, B, A, true, R, 1 / 3, false, true); gA += f; gB += e;
  if (gA !== gB) return gA > gB ? A : B;
  if (ag && f > 0) return A;
  return R() < 0.5 ? A : B;
}
function final1(C, A, B, R) { const [x, y] = play(C, A, B, false, R, 1, true, true); if (x !== y) return x > y ? A : B; const [e, f] = play(C, A, B, false, R, 1 / 3, false, true); if (e !== f) return e > f ? A : B; return R() < 0.5 ? A : B; }
function shuffle(a, R) { for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(R() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; } return a; }
// seeded v unseeded draw (seeded hosts leg 2), avoiding the same group and the same country; falls back to no restrictions if it gets stuck
function drawSU(C, seeded, unseeded, grpOf, R) {
  for (let att = 0; att < 60; att++) {
    const U = shuffle(unseeded.slice(), R), out = []; let ok = true;
    for (const s of shuffle(seeded.slice(), R)) { const c = U.filter(u => (grpOf.get(u) == null || grpOf.get(u) !== grpOf.get(s)) && C.cty[u] !== C.cty[s]);
      if (!c.length) { ok = false; break; } const u = c[Math.floor(R() * c.length)]; U.splice(U.indexOf(u), 1); out.push([u, s]); }
    if (ok) return out;
  }
  const U = shuffle(unseeded.slice(), R); return seeded.map((s, i) => [U[i], s]).filter(p => p[0] != null);
}
function openKO(C, teams, ag, R) {   // open draws from here to the final
  let left = teams.slice();
  while (left.length > 2) { shuffle(left, R); const nx = []; for (let i = 0; i < left.length; i += 2) nx.push(tie2(C, left[i], left[i + 1], ag, R)); left = nx; }
  return final1(C, left[0], left[1], R);
}
// L36 bracket. pos: Map team idx -> league position (1..36). po = 8 playoff ties [[A, B]] (B = seeded 9-16, hosts leg 2); top = positions 1..8 team idx
function bracket36(C, top, po, pos, R) {
  const grpOf = t => Math.floor((pos.get(t) - 9) / 2);   // seeded 9/10 -> 0 ... 15/16 -> 3
  const winners = [[], [], [], []]; for (const [A, B] of po) winners[grpOf(B)].push(tie2(C, A, B, false, R));
  // R16: top pair (7,8) gets group 0, (5,6) group 1, (3,4) group 2, (1,2) group 3
  const r16 = new Map(); for (let g = 0; g < 4; g++) { const pair = [top[6 - 2 * g], top[7 - 2 * g]], w = shuffle(winners[g].slice(), R); pair.forEach((t, i) => r16.set(t, tie2(C, w[i] ?? w[0], t, false, R))); }
  const host2 = (x, y) => pos.get(x) < pos.get(y) ? [y, x] : [x, y];   // better league position hosts leg 2
  const side = () => R() < 0.5;
  const s1 = side(), s2 = side(), s3 = side(), s4 = side();
  const P12 = s1 ? [top[0], top[1]] : [top[1], top[0]], P34 = s2 ? [top[2], top[3]] : [top[3], top[2]], P56 = s3 ? [top[4], top[5]] : [top[5], top[4]], P78 = s4 ? [top[6], top[7]] : [top[7], top[6]];
  const half = i => { const q1 = tie2(C, ...host2(r16.get(P12[i]), r16.get(P78[i])), false, R), q2 = tie2(C, ...host2(r16.get(P34[i]), r16.get(P56[i])), false, R); return tie2(C, ...host2(q1, q2), false, R); };
  return final1(C, half(0), half(1), R);
}
// group / league tables from fixtures (played results fixed, the rest sampled this sim)
function groupOrder(C, teams, res, R) {   // res: [h, a, x, y] within the group; points, head-to-head (pts, GD, GF), GD, GF, random
  const T = new Map(teams.map(t => [t, {t, p: 0, gd: 0, gf: 0, r: R()}]));
  for (const [h, a, x, y] of res) { const H = T.get(h), A = T.get(a); if (!H || !A) continue; H.gf += x; A.gf += y; H.gd += x - y; A.gd += y - x; if (x > y) H.p += 3; else if (x < y) A.p += 3; else { H.p++; A.p++; } }
  const rowsT = [...T.values()], byP = new Map(); for (const r of rowsT) { if (!byP.has(r.p)) byP.set(r.p, []); byP.get(r.p).push(r); }
  for (const L of byP.values()) if (L.length > 1) { const S = new Set(L.map(r => r.t)); for (const r of L) { r.hp = 0; r.hgd = 0; r.hgf = 0; }
    for (const [h, a, x, y] of res) if (S.has(h) && S.has(a)) { const H = T.get(h), A = T.get(a); H.hgf += x; A.hgf += y; H.hgd += x - y; A.hgd += y - x; if (x > y) H.hp += 3; else if (x < y) A.hp += 3; else { H.hp++; A.hp++; } } }
  return rowsT.sort((x, y) => y.p - x.p || (y.hp || 0) - (x.hp || 0) || (y.hgd || 0) - (x.hgd || 0) || (y.hgf || 0) - (x.hgf || 0) || y.gd - x.gd || y.gf - x.gf || x.r - y.r);
}
function leagueOrder(teams, res, R) { const T = new Map(teams.map(t => [t, {t, p: 0, gd: 0, gf: 0, r: R()}]));
  for (const [h, a, x, y] of res) { const H = T.get(h), A = T.get(a); H.gf += x; A.gf += y; H.gd += x - y; A.gd += y - x; if (x > y) H.p += 3; else if (x < y) A.p += 3; else { H.p++; A.p++; } }
  return [...T.values()].sort((x, y) => y.p - x.p || y.gd - x.gd || y.gf - x.gf || x.r - y.r); }
function playPhase(C, fx, R) {   // fx: [{h, a, fin, hs, as, neutral}] in ctx indices -> results
  return fx.map(g => g.fin ? [g.h, g.a, g.hs, g.as] : [g.h, g.a, ...play(C, g.h, g.a, !g.neutral, R)]); }

// ---------------------------------------------------------------- a checkpoint: what is known, and the simulator for it
// cp 'ko'   : the day the first knockout round starts (real pairings; the group / league phase is over) -- the betting window
// cp 'start': the day the group / league phase starts (all of it simulated; for the drop-down eras the source competition's group stage too)
// cp 'live' : any day inside the league phase (played results kept, the rest simulated)
function buildState(SE, srcSE, cp, asOf, M, CTY, P) {
  const own = SE.teams.slice(), src = srcSE && cp !== 'ko' ? srcSE.teams.slice() : [];
  let koTeams = [];
  if (cp === 'ko') { koTeams = [...new Set(SE.rounds.slice(0, 2).flatMap(r => r.gs.flatMap(g => [g.h, g.a])))]; }
  const ids = [...new Set([...own, ...src, ...koTeams])], C = makeCtx(M, ids, CTY, P.sig), I = t => C.ix.get(t);
  const ag = SE.S <= 2020;
  const fxOf = rows => rows.map(g => ({h: I(g.h), a: I(g.a), fin: g.fin && g.hs != null && g.d < asOf, hs: g.hs, as: g.as, neutral: g.neutral}));
  const own_fx = fxOf(SE.grp), src_fx = srcSE && cp !== 'ko' ? fxOf(srcSE.grp) : [];
  const ownGroups = SE.groups.map(g => g.map(I)), srcGroups = srcSE && cp !== 'ko' ? srcSE.groups.map(g => g.map(I)) : [];
  const grpOf = new Map(); ownGroups.forEach((g, k) => g.forEach(t => grpOf.set(t, k)));
  const field = cp === 'ko' ? koTeams.map(I) : ownGroups.flat(), srcField = srcGroups.flat();
  // league positions (L36) from the played phase (cp 'ko') -- the KO play-off pairings come from the data
  let first = null, top = null, pos = null, byes = null;
  if (cp === 'ko') {
    const r0 = SE.rounds[0], by = new Map(); for (const g of r0.gs) { const k = pairKey(g); if (!by.has(k)) by.set(k, []); by.get(k).push(g); }
    first = [...by.values()].map(legs => { legs.sort((x, y) => x.d.localeCompare(y.d)); const L2 = legs[legs.length - 1]; return legs.length >= 2 ? [I(L2.a), I(L2.h)] : [I(L2.a), I(L2.h)]; });
    const inR0 = new Set(r0.gs.flatMap(g => [g.h, g.a]));
    // byes (E32K group winners / L36 top 8); in the other formats a round-2 club missing from round 1 = a tie ESPN lacks (UEFA Cup 2006-07 R32) -> it enters round 2 as is
    byes = [...new Set((SE.rounds[1]?.gs || []).flatMap(g => [g.h, g.a]))].filter(t => !inR0.has(t)).map(I);
    if (SE.fmt === 'L36') { const ord = leagueOrder(ownGroups.flat(), playPhase(C, own_fx, rng(1)), rng(2)).map(r => r.t);
      // keep the real sets: top 8 = the byes, in table order; 9-24 = the play-off teams, in table order
      const bS = new Set(byes), poS = new Set(first.flat()); top = ord.filter(t => bS.has(t)); const po = ord.filter(t => poS.has(t)); pos = new Map();
      top.forEach((t, i) => pos.set(t, i + 1)); po.forEach((t, i) => pos.set(t, 9 + i));
      first = first.map(([A, B]) => pos.get(A) < pos.get(B) ? [B, A] : [A, B]); }
  }
  const sim = (R) => {
    noise(C, R);
    if (cp === 'ko') {
      if (SE.fmt === 'L36') return bracket36(C, top, first, pos, R);
      const w = first.map(([A, B]) => tie2(C, A, B, ag, R));
      if (SE.fmt !== 'E32K') w.push(...byes);
      if (SE.fmt === 'E32K') { const pairs = drawSU(C, byes, w, new Map(), R), inP = new Set(pairs.flat());   // EL 2021-22: Spartak expelled -> one play-off winner went straight to the QF
        return openKO(C, [...pairs.map(([A, B]) => tie2(C, A, B, ag, R)), ...w.filter(t => !inP.has(t))], ag, R); }
      return openKO(C, w, ag, R);
    }
    // group / league phase
    const res = playPhase(C, own_fx, R);
    let drops = [];
    if (srcSE && hasDrop(SE.L, SE.S)) { const sres = playPhase(C, src_fx, R);
      drops = srcGroups.map(g => groupOrder(C, g, sres.filter(([h, a]) => g.includes(h) && g.includes(a)), R)[2]); }
    if (SE.fmt === 'L36') { const ord = leagueOrder(ownGroups.flat(), res, R).map(r => r.t), p = new Map(ord.map((t, i) => [t, i + 1]));
      const po = []; for (let g = 0; g < 4; g++) { const S2 = shuffle([ord[8 + 2 * g], ord[9 + 2 * g]], R), U2 = shuffle([ord[22 - 2 * g], ord[23 - 2 * g]], R); po.push([U2[0], S2[0]], [U2[1], S2[1]]); }
      return bracket36(C, ord.slice(0, 8), po, p, R); }
    const tabs = ownGroups.map(g => groupOrder(C, g, res.filter(([h, a]) => g.includes(h) && g.includes(a)), R));
    const W = tabs.map(t => t[0].t), Rn = tabs.map(t => t[1].t);
    if (SE.fmt === 'G32') return openKO(C, drawSU(C, W, Rn, grpOf, R).map(([A, B]) => tie2(C, A, B, ag, R)), ag, R);
    const dr = drops.map(r => r.t), drRank = drops.slice().sort((x, y) => y.p - x.p || y.gd - x.gd || y.gf - x.gf || x.r - y.r).map(r => r.t);
    if (SE.fmt === 'E48') { const seeded = [...W, ...drRank.slice(0, 4)], uns = [...Rn, ...drRank.slice(4)];
      return openKO(C, drawSU(C, seeded, uns, grpOf, R).map(([A, B]) => tie2(C, A, B, ag, R)), ag, R); }
    if (SE.fmt === 'U40') { const T3 = tabs.map(t => t[2].t), p1 = drawSU(C, W, T3, grpOf, R), p2 = drawSU(C, Rn, dr, grpOf, R);
      return openKO(C, [...p1, ...p2].map(([A, B]) => tie2(C, A, B, ag, R)), ag, R); }
    if (SE.fmt === 'E32K') { const poW = drawSU(C, Rn, dr, grpOf, R).map(([A, B]) => tie2(C, A, B, ag, R));
      return openKO(C, drawSU(C, W, poW, grpOf, R).map(([A, B]) => tie2(C, A, B, ag, R)), ag, R); }
    throw new Error('format ' + SE.fmt);
  };
  return {C, field, srcField, sim};
}
function titleOdds(st, N, seed = 7) { const R = rng(seed), cnt = new Float64Array(st.C.n); for (let s = 0; s < N; s++) cnt[st.sim(R)]++; const m = new Map(); st.C.ids.forEach((t, i) => m.set(t, cnt[i] / N)); return m; }

// ---------------------------------------------------------------- coefficient proxy (no model): European points over the last 5 seasons + this one so far
// 2 per win, 1 per draw in group / league / knockout matches (qualifiers excluded), +1 per knockout round played; UCL counts as is, the others too (club coefficient style)
function coefTable(UE, asOf, Snow) {
  const pts = new Map(), add = (t, v) => pts.set(t, (pts.get(t) || 0) + v);
  const rounds = new Set();
  for (const g of UE) { if (!g.fin || g.hs == null || g.d >= asOf || isQual(g.slug) || g.S < Snow - 5 || g.S > Snow) continue;
    if (g.hs > g.as) add(g.h, 2); else if (g.hs < g.as) add(g.a, 2); else { add(g.h, 1); add(g.a, 1); }
    if (!isGroupSlug(g.slug)) for (const t of [g.h, g.a]) { const k = t + '|' + g.L + g.S + g.slug; if (!rounds.has(k)) { rounds.add(k); add(t, 1); } } }
  return pts;
}
// ---------------------------------------------------------------- every-champion profile (2026-12-27, Europa League board; `dump` -> study/criteria.mjs)
// euroProfile = one competition-season's teams at asOf: their group / league-phase games before asOf + the house rating (fit at asOf) + the rating at the
// start of the group phase + European points over 5 seasons (coefTable). When the knockout field is set, field = the clubs in the first two knockout rounds.
// Drop-ins (Champions League 3rds, uel 2004-23): stats from the Champions League group they actually played, finish = 3; rating / coefficient as for anyone.
// fin = phase finish: 1 = group winner / league-phase top 8 (or a bye), 2 = runner-up / league-phase 9-24 (play-off), 3 = through as 3rd (UEFA Cup 2004-08) or a
// Champions League drop-in, 4 = out.
const PCANDS = [{k: 'fin', dir: -1, label: 'Phase finish', value: true, rank: false, dec: 0},
  {k: 'ppg', dir: 1, label: 'Points/game', value: true, dec: 2}, {k: 'wp', dir: 1, label: 'Win %', value: true}, {k: 'mgn', dir: 1, label: 'Goal diff/game', value: true, dec: 2},
  {k: 'gfpg', dir: 1, label: 'Goals for/game', value: true, dec: 2}, {k: 'gapg', dir: -1, label: 'Goals against/game', value: true, dec: 2},
  {k: 'rtg', dir: 1, label: 'Rating', value: true, dec: 2}, {k: 'rtg0', dir: 1, label: 'Pre-season rating', value: true, dec: 2}, {k: 'coef', dir: 1, label: 'Euro points (5 yrs)', value: true, dec: 0}];
function euroProfile(UE, M, M0, se, srcSE, asOf) {
  const seen = g => g.fin && g.hs != null && g.d < asOf, own = new Set(se.teams), ko = !!se.koStart && se.koStart <= asOf;
  const field = ko ? [...new Set(se.rounds.slice(0, 2).flatMap(r => r.gs.flatMap(g => [g.h, g.a])))] : se.teams.slice();
  const drops = field.filter(t => !own.has(t)), ids = [...se.teams, ...drops];
  const st = new Map(ids.map(t => [t, {gp: 0, w: 0, pts: 0, gf: 0, ga: 0}]));
  const add = (g, ok) => { for (const [t, f, a] of [[g.h, g.hs, g.as], [g.a, g.as, g.hs]]) { const x = st.get(t); if (!x || !ok(t)) continue; x.gp++; x.gf += f; x.ga += a; if (f > a) { x.w++; x.pts += 3; } else if (f === a) x.pts++; } };
  for (const g of se.grp) if (seen(g)) add(g, t => own.has(t));
  const dS = new Set(drops); if (srcSE && dS.size) for (const g of srcSE.grp) if (seen(g)) add(g, t => dS.has(t));
  const fin = new Map(), R = rng(3), played = se.grp.filter(seen);
  if (played.length) {
    if (se.fmt === 'L36') {
      if (ko) { const r0 = new Set(se.rounds[0].gs.flatMap(g => [g.h, g.a])), r1 = new Set((se.rounds[1]?.gs || []).flatMap(g => [g.h, g.a]));
        for (const t of se.teams) fin.set(t, r0.has(t) ? 2 : r1.has(t) ? 1 : 4); }
      else leagueOrder(se.teams, played.map(g => [g.h, g.a, g.hs, g.as]), R).forEach((r, i) => fin.set(r.t, i < 8 ? 1 : i < 24 ? 2 : 4));
    } else for (const grp of se.groups) { const G = new Set(grp), inF = new Set(ko ? field : grp);   // knockouts set: clubs that went through rank above those that didn't (UEFA's away-goals h2h rule, expulsions)
      groupOrder(null, grp, played.filter(g => G.has(g.h) && G.has(g.a)).map(g => [g.h, g.a, g.hs, g.as]), R).sort((x, y) => inF.has(y.t) - inF.has(x.t)).forEach((r, i) => fin.set(r.t, i === 0 ? 1 : i === 1 ? 2 : i === 2 && se.fmt === 'U40' ? 3 : 4)); }
    for (const t of drops) fin.set(t, 3);
  }
  const coef = coefTable(UE, asOf, se.S);
  const rows = ids.map(t => { const x = st.get(t), n = x.gp;
    return {id: t, gp: n, fin: fin.get(t) ?? null, ppg: n ? x.pts / n : null, wp: n ? x.w / n : null, mgn: n ? (x.gf - x.ga) / n : null, gfpg: n ? x.gf / n : null, gapg: n ? x.ga / n : null,
      rtg: strength(M, t), rtg0: M0 ? strength(M0, t) : null, coef: coef.get(t) || 0}; });
  return {rows, field, ko};
}
// Europa League every-champion checklist (2026-12-27, user: "create checklist based on past champs where there are 1 champ or 500" -- every board, however
// few champions). `dump --only uel` (22 champions 2004-05..2025-26, profile on the day of the first knockout tie) -> study/criteria.mjs uel --kmin 2 --kmax 5.
// Best honest result = the 3-metric rule (every one of the 22 champions cleared all 3; cutoff = the loosest champion): Goals against/game <= 2.00 (loosest: 2009 Atletico
// + 2022 Sevilla, both Champions League drop-ins) · Rating top-18 (2021 Frankfurt) · Pre-season rating top-25 (2008 Shakhtar) -- ranks among every group / league-phase club + drop-ins.
// Nested leave-one-season-out: the hidden champion cleared all 3 in 18/22 (1st half 8/11, 2nd half 10/11; misses 2004 CSKA, 2008 Shakhtar, 2009 Atletico,
// 2021 Frankfurt), ~15.0 of ~30 knockout clubs clear all 3 per season; log-loss 3.248 vs a coin flip over the field 3.397 (1st half 3.474 vs 3.463 = no better,
// 2nd half 3.021 vs 3.331). A loose profile: CONTEXT ONLY (tiers on the site), the title odds don't use it. Live = the same checks with these FIXED cutoffs on the
// current season's league-phase games so far (ranks among its 36 clubs; frozen at the first knockout tie once the knockouts start).
const UEL_FEATS = [{k: 'gapg', dir: -1, kind: 'value', label: 'Goals against/game', cut: 2}, {k: 'rtg', dir: 1, kind: 'rank', label: 'Rating', cut: 18},
  {k: 'rtg0', dir: 1, kind: 'rank', label: 'Pre-season rating', cut: 25}];
const softmax = (ids, score, beta, wt) => { const v = ids.map(t => beta * score(t)), m = Math.max(...v), e = v.map((x, i) => Math.exp(x - m) * (wt ? wt(ids[i]) : 1)), s = e.reduce((a, b) => a + b, 0); return new Map(ids.map((t, i) => [t, e[i] / s])); };

// ---------------------------------------------------------------- name matching for the pasted boards
const deacc = s => String(s).normalize('NFD').replace(/[̀-ͯ]/g, '').replace(/ø/g, 'o').replace(/æ/g, 'ae').replace(/ß/g, 'ss').toLowerCase();
const ALIAS = {'bournemouth': 'afc bournemouth', 'leverkusen': 'bayer leverkusen', 'saint gilloise': 'union st gilloise', 'olympiakos': 'olympiacos', 'stade rennes': 'stade rennais', 'nijmegen': 'nec nijmegen',
  'salzburg': 'red bull salzburg', 'sparta prague': 'sparta praha', 'nk celje': 'celje', 'crvena zvezda': 'red star belgrade', 'brann bergen': 'brann', 'fc copenhagen': 'kobenhavn', 'sint truiden': 'sint truidense',
  'universitatea craiova': 'craiova', 'fc nordsjaelland': 'nordsjaelland', 'celta vigo': 'celta', 'ac milan': 'milan', 'monaco': 'monaco', 'psg': 'paris saint germain', 'inter': 'internazionale', 'atletico madrid': 'atletico',
  'man city': 'manchester city', 'man united': 'manchester united', 'bayern': 'bayern munich', 'hajduk split': 'hajduk'};
const nrm = s => deacc(s).replace(/[^a-z ]/g, ' ').replace(/\b(fc|cf|afc|ac|sc|sk|fk|nk|kaa|rsc|ssc|as|club|de|1|bk|if|aif)\b/g, ' ').replace(/\s+/g, ' ').trim();
function matchBook(str, ids, NM) {
  const book = new Map(), miss = [];
  for (const pair of str.split(',')) { const m = pair.trim().match(/^(.*?):\s*([+-]?\d+)$/); if (!m) continue;
    const raw = deacc(m[1]).trim(), w = nrm(ALIAS[raw] || raw);
    let id = ids.find(i => nrm(NM.get(i)) === w) || ids.find(i => { const b = nrm(NM.get(i)); return b.includes(w) || w.includes(b); });
    if (!id) { const wt = w.split(' ').filter(x => x.length > 3); id = ids.find(i => { const b = nrm(NM.get(i)); return wt.some(x => b.includes(x)); }); }
    if (id) book.set(id, {am: +m[2], label: m[1].trim()}); else miss.push(m[1].trim()); }
  return {book, miss};
}
const dec = am => am > 0 ? 1 + am / 100 : 1 + 100 / -am;

// ================================================================ check
const KNOWN = {ucl: {2003: 'Porto', 2004: 'Liverpool', 2005: 'Barcelona', 2006: 'Milan', 2007: 'Manchester United', 2008: 'Barcelona', 2009: 'Internazionale', 2010: 'Barcelona', 2011: 'Chelsea', 2012: 'Bayern',
  2013: 'Real Madrid', 2014: 'Barcelona', 2015: 'Real Madrid', 2016: 'Real Madrid', 2017: 'Real Madrid', 2018: 'Liverpool', 2019: 'Bayern', 2020: 'Chelsea', 2021: 'Real Madrid', 2022: 'Manchester City', 2023: 'Real Madrid', 2024: 'Paris'},
  uel: {2004: 'CSKA', 2005: 'Sevilla', 2006: 'Sevilla', 2007: 'Zenit', 2008: 'Shakhtar', 2009: 'Atl', 2010: 'Porto', 2011: 'Atl', 2012: 'Chelsea', 2013: 'Sevilla', 2014: 'Sevilla', 2015: 'Sevilla', 2016: 'Manchester United',
  2017: 'Atl', 2018: 'Chelsea', 2019: 'Sevilla', 2020: 'Villarreal', 2021: 'Frankfurt', 2022: 'Sevilla', 2023: 'Atalanta', 2024: 'Tottenham'}, uecl: {2021: 'Roma', 2022: 'West Ham', 2023: 'Olympiacos', 2024: 'Chelsea'}};
const SEASONS = {ucl: [2003, 2025], uel: [2004, 2025], uecl: [2021, 2025]};
const allSeasons = (UE) => { const out = []; for (const L of Object.keys(SEASONS)) for (let S = SEASONS[L][0]; S <= SEASONS[L][1]; S++) { const se = season(UE, L, S); if (se) out.push(se); } return out; };

if (mode === 'check') {
  const {UE, DO, NM, CTY} = await loadAll();
  console.log(`ESPN: ${UE.length} UEFA matches, ${DO.length} domestic top-flight matches (${Object.keys(DOM).length} leagues) · clubs with a domestic country ${CTY.size}`);
  const dc = {}; for (const g of DO) { const k = g.L + ' ' + g.d.slice(0, 4); dc[k] = (dc[k] || 0) + 1; }
  console.log('domestic coverage (first year with 100+ matches): ' + Object.keys(DOM).map(l => { const ys = Object.keys(dc).filter(k => k.startsWith(l + ' ') && dc[k] >= 100).map(k => +k.slice(-4)).sort(); return `${l} ${ys[0] || '—'}`; }).join(' · '));
  let bad = 0;
  for (const se of allSeasons(UE)) {
    const kn = KNOWN[se.L]?.[se.S], cn = se.champ ? NM.get(se.champ) : null, ok = !kn ? '' : cn && cn.includes(kn) ? ' ✓' : (bad++, ` ✗ (expected ${kn})`);
    const gs = se.groups.map(g => g.length).join('/');
    console.log(`${se.L.padEnd(4)} ${se.S}-${String(se.S + 1).slice(2)} ${String(se.fmt).padEnd(4)} groups ${gs.length > 30 ? se.groups.length + 'x' + se.groups[0].length : gs} (${se.grp.length} matches, ${se.grp.filter(g => g.fin).length} played) start ${se.start} | KO ${se.rounds.map(r => `${r.slug} ${r.gs.length}`).join(', ') || '—'} | champion ${cn ?? '—'}${ok}`);
  }
  console.log(`\nchampions vs the known list: ${bad ? bad + ' MISMATCH(ES)' : 'all match'}`);
  process.exit(0);
}

// ================================================================ dump (2026-12-27): every team's profile the day the knockout field is set -> study/data/<L>.json (input for study/criteria.mjs)
if (mode === 'dump') {
  const L = arg('--only') || 'uel', {UE, DO, NM, CTY} = await loadAll(), P = loadP();
  const out = {sport: L, label: `${COMPS[L]} title`, when: 'the day of the first knockout tie (knockout field set)', fieldLabel: 'the knockout teams (incl. Champions League drop-ins before 2024)',
    universeLabel: 'every group / league-phase team + the drop-ins', cands: PCANDS, seasons: []};
  for (let S = SEASONS[L][0]; S <= SEASONS[L][1]; S++) {
    const se = season(UE, L, S); if (!se?.champ || !se.koStart) continue;
    const src = hasDrop(L, S) ? season(UE, SRC[L], S) : null, {rows, field} = euroProfile(UE, fit(DO, UE, se.koStart, P), fit(DO, UE, se.start, P), se, src, se.koStart);
    const fS = new Set(field), odd = rows.filter(r => (fS.has(r.id) && r.fin === 4) || (!fS.has(r.id) && r.fin != null && r.fin < (se.fmt === 'U40' ? 4 : 3)));
    out.seasons.push({Y: S, champ: se.champ, champName: String(NM.get(se.champ)), field, rows: rows.map(r => ({...r, name: String(NM.get(r.id))}))});
    const c = rows.find(r => r.id === se.champ);
    console.log(`${S}-${String(S + 1).slice(2)} ${se.fmt.padEnd(4)} rows ${rows.length} field ${field.length} (drop-ins ${rows.length - se.teams.length}) · champ ${NM.get(se.champ)} fin ${c.fin} ppg ${c.ppg?.toFixed(2)} gd/g ${c.mgn?.toFixed(2)} rtg ${c.rtg.toFixed(2)} pre ${c.rtg0?.toFixed(2)} coef ${c.coef}${odd.length ? ` · finish vs field mismatch: ${odd.map(r => NM.get(r.id) + ' fin ' + r.fin).join(', ')}` : ''}`);
  }
  fs.mkdirSync('C:/Users/User/baseball-blueprint/study/data', {recursive: true});
  fs.writeFileSync(`C:/Users/User/baseball-blueprint/study/data/${L}.json`, JSON.stringify(out));
  console.log(`dumped ${out.seasons.length} seasons -> study/data/${L}.json`);
  process.exit(0);
}

// ================================================================ backtest
if (mode === 'backtest') {
  const {UE, DO, NM, CTY} = await loadAll(), ALLS = allSeasons(UE).filter(se => se.champ);
  const cutS = {ucl: 2015, uel: 2015, uecl: 2024};   // 2nd half starts here (by season): ucl 2003-14 | 2015-25, uel 2004-14 | 2015-25, uecl 2021-23 | 2024-25
  const H1 = se => se.S < cutS[se.L];
  console.log(`UEFA backtest (${new Date().toISOString().slice(0, 10)}) -- ${ALLS.length} decided competition-seasons: ${Object.keys(COMPS).map(L => { const x = ALLS.filter(s => s.L === L); return `${L} ${x[0].S}-${x[x.length - 1].S + 1} (${x.length}; 1st half ${x.filter(H1).length}, 2nd ${x.filter(s => !H1(s)).length})`; }).join(' · ')}`);
  console.log(`strength source: house goals model on ESPN domestic top flights + every UEFA match (ClubElo API unreachable today; see header)`);
  // ---- 1. match tuning: every group / league / knockout match of the 3 competitions, predicted from a weekly refit on everything before; tune on matches before 2015-07-01
  const TCUT = '2015-07-01';
  const weekOf = d => { const t = Date.parse(d + 'T12:00:00Z'); return new Date(t - ((new Date(t).getUTCDay() + 6) % 7) * 864e5).toISOString().slice(0, 10); };
  const MT = UE.filter(g => g.fin && g.hs != null && !isQual(g.slug) && g.d >= '2004-07-01' && g.d < today), weeks = new Map();
  for (const g of MT) { const w = weekOf(g.d); if (!weeks.has(w)) weeks.set(w, []); weeks.get(w).push(g); }
  const res = g => g.hs > g.as ? 0 : g.hs === g.as ? 1 : 2;
  const evalFits = (Pf, filt) => { const out = []; for (const [w, L] of weeks) { if (!filt(w)) continue; const M = fit(DO, UE, w, Pf); if (!M) continue; for (const g of L) { const f = rawF(M, g.h, g.a, !g.neutral); out.push({g, f, l: lamF(f, Pf.s ?? 1, Pf.hE ?? 1)}); } } return out; };
  const scoreRho = (E, rho, f = () => true) => mean(E.filter(f).map(e => LLf(wdlL(e.l[0], e.l[1], rho)[res(e.g)])));
  const rescore = (E, s2, hE) => E.map(e => ({...e, l: lamF(e.f, s2, hE)}));
  let best = null; const t0 = Date.now();
  // coarse grid on a 1-in-2 sample of tuning weeks, then the best few re-scored on all tuning weeks
  const tuneW = [...weeks.keys()].filter(w => w < TCUT), sampleW = new Set(tuneW.filter((_, i) => i % 2 === 0));
  const cands = [];
  const GRID = DATA2 ? {half: [365, 730], k: [2.5, 5], op: [0.7, 0.55, 0.4], wU: [2, 4]} : {half: [180, 365, 730, 1100], k: [2.5, 5, 10, 20], op: [1, 0.85, 0.7, 0.55], wU: [1, 2, 4]};   // round 1 grid (widened once after landing on 730 / 5 / 0.7 edges); round 2 = around round 1's optimum
  for (const half of GRID.half) for (const k of GRID.k) for (const op of GRID.op) for (const wU of GRID.wU) {
    const E = evalFits({half, k, op, wU, rho: 0}, w => sampleW.has(w));
    for (const rho of [0, 0.08, 0.16]) cands.push({P: {half, k, op, wU, rho}, ll: scoreRho(E, rho)}); }
  cands.sort((a, b) => a.ll - b.ll);
  for (const c of cands.slice(0, 4)) { const E = evalFits(c.P, w => w < TCUT); const ll = scoreRho(E, c.P.rho); if (!best || ll < best.ll) best = {P: c.P, ll}; }
  const P = {...best.P, sig: 0, s: 1, hE: 1};
  if (DATA2) {   // European stretch s and home edge hE, tuned on the same 1st-half matches (no refit needed: ratings ^ s, home factor x hE)
    const ET = evalFits(P, w => w < TCUT); let b2 = null; const tab = [];
    for (const s2 of [0.9, 1, 1.1, 1.2, 1.3, 1.4]) for (const hE of [0.85, 1, 1.15, 1.3]) { const ll = scoreRho(rescore(ET, s2, hE), P.rho); tab.push(`s ${s2}/hE ${hE} ${ll.toFixed(4)}`); if (!b2 || ll < b2.ll) b2 = {s: s2, hE, ll}; }
    P.s = b2.s; P.hE = b2.hE;
    console.log(`\nEUROPEAN STRETCH / HOME EDGE (1st-half matches): ${tab.join(' · ')} -> s ${P.s}, hE ${P.hE}`); }
  console.log(`\nMATCH TUNING (${cands.length} settings on half the tuning weeks, best 4 re-scored on all; ${((Date.now() - t0) / 1000).toFixed(0)} s): half-life ${P.half} d · shrink ${P.k} games · outsider prior x${P.op} · European-match weight x${P.wU} · draws +${Math.round(P.rho * 100)}%`);
  console.log(`  top 5 on the sample: ${cands.slice(0, 5).map(c => `${JSON.stringify(c.P)} ${c.ll.toFixed(4)}`).join(' | ')}`);
  const EA = evalFits(P, () => true), base = f => { const R = EA.filter(f).map(e => res(e.g)), fr = [0, 1, 2].map(k => R.filter(x => x === k).length / R.length); return mean(R.map(x => LLf(fr[x]))); };
  for (const [lab, f] of [['before 2015-07 (tuning)', e => e.g.d < TCUT], ['2015-07 on (held out)', e => e.g.d >= TCUT]])
    console.log(`  ${lab.padEnd(24)} ${String(EA.filter(f).length).padStart(5)} matches · model LL ${scoreRho(EA, P.rho, f).toFixed(4)} vs home/draw/away base rates ${base(f).toFixed(4)}`);
  for (const L of Object.keys(COMPS)) { const f2 = e => e.g.L === L && e.g.d >= TCUT; console.log(`    ${L.padEnd(4)} held out: ${EA.filter(f2).length} matches · model ${scoreRho(EA, P.rho, f2).toFixed(4)} vs base ${base(f2).toFixed(4)}`); }
  // ---- 1b. knockout ties (two legs, away goals / extra time / penalties as simulated): P(the stronger-rated club advances), calibration by half.
  // The first runs showed clear favourites advancing more often than simulated in BOTH halves (0.7-0.8: 74% pred / 80% got) while group-stage matches
  // wanted no stretch (s = 1) -> one knockout-only stretch sK (rating ratios ^ sK in knockout games), tuned on 1st-half ties only.
  { const TT = []; const Rt = rng(5 + +(process.env.UEFA_SEED || 0));
    for (const se of ALLS) for (const r of se.rounds) { if (r.slug === 'final') continue; const by = new Map(); for (const g of r.gs) { const k = pairKey(g); if (!by.has(k)) by.set(k, []); by.get(k).push(g); }
      for (const legs of by.values()) { if (legs.length !== 2 || !legs.every(g => g.fin && g.hs != null)) continue; legs.sort((x, y) => x.d.localeCompare(y.d));
        const A = legs[0].h, B = legs[0].a, M = fit(DO, UE, legs[0].d, P), C = makeCtx(M, [A, B], CTY, 0); noise(C, Rt);
        const gA = legs[0].hs + legs[1].as, gB = legs[0].as + legs[1].hs, nxt = se.rounds[se.rounds.indexOf(r) + 1];
        const adv = gA !== gB ? (gA > gB ? A : B) : nxt && nxt.gs.some(g => g.h === A || g.a === A) ? A : B;
        TT.push({se, C, ag: se.S <= 2020, Aadv: adv === A, favA: strength(M, A) >= strength(M, B)}); } }
    const probs = sK => { for (const x of TT) { x.C.sK = sK; let wA = 0; for (let i = 0; i < 2000; i++) if (tie2(x.C, 0, 1, x.ag, Rt) === 0) wA++; const pA = Math.min(0.995, Math.max(0.005, wA / 2000)); x.p = x.favA ? pA : 1 - pA; x.favAdv = x.favA === x.Aadv; } };
    const report = (tag) => { for (const [lab, f] of [['1st half', x => H1(x.se)], ['2nd half', x => !H1(x.se)]]) { const T2 = TT.filter(f);
      const bins = [[0.5, 0.6], [0.6, 0.7], [0.7, 0.8], [0.8, 1.01]].map(([lo, hi]) => { const B2 = T2.filter(x => x.p >= lo && x.p < hi); return `${lo}-${Math.min(hi, 1)}: n ${B2.length} pred ${(100 * mean(B2.map(x => x.p))).toFixed(0)}% got ${(100 * mean(B2.map(x => +x.favAdv))).toFixed(0)}%`; });
      console.log(`  KO TIES ${tag} ${lab}: ${T2.length} ties · LL ${mean(T2.map(x => LLf(x.favAdv ? x.p : 1 - x.p))).toFixed(4)} (coin ${Math.log(2).toFixed(4)}) · ${bins.join(' | ')}`); } };
    const tieLL = f => mean(TT.filter(f).map(x => LLf(x.favAdv ? x.p : 1 - x.p)));
    probs(1); report('sK 1  ');
    if (DATA2 && !process.env.UEFA_NOSK) { const tab = []; let bK = null;
      for (const sK of [1, 1.1, 1.2, 1.3, 1.4, 1.5]) { probs(sK); const l1 = tieLL(x => H1(x.se)), l2 = tieLL(x => !H1(x.se)); tab.push(`sK ${sK}: 1st ${l1.toFixed(4)} / 2nd ${l2.toFixed(4)}`); if (!bK || l1 < bK.ll) bK = {sK, ll: l1}; }
      P.sK = bK.sK; console.log(`  knockout stretch (chosen on 1st-half ties): ${tab.join(' · ')} -> sK ${P.sK}`); probs(P.sK); report(`sK ${P.sK}`); } }
  // ---- 2. title odds at the two checkpoints
  const fits = new Map(), fitAt = d => { if (!fits.has(d)) fits.set(d, fit(DO, UE, d, P)); return fits.get(d); };
  const runs = [];   // {se, cp, field, srcField, M, ..., p (by sig)}
  const SIGS = [0, 0.1, 0.2], NS = +(arg('--sims') || 10000);
  const t1 = Date.now();
  for (const se of ALLS) for (const cp of ['ko', 'start']) {
    const asOf = cp === 'ko' ? se.koStart : se.start, src = hasDrop(se.L, se.S) ? ALLS.find(x => x.L === SRC[se.L] && x.S === se.S) || season(UE, SRC[se.L], se.S) : null, M = fitAt(asOf);
    const r = {se, cp, asOf, M, p: {}};
    for (const sig of SIGS) { const st = buildState(se, src, cp, asOf, M, CTY, {...P, sig}); r.field = st.field.map(i => st.C.ids[i]); r.srcField = st.srcField.map(i => st.C.ids[i]); r.p[sig] = titleOdds(st, NS, 11 + se.S + 1000 * +(process.env.UEFA_SEED || 0)); }
    r.coef = coefTable(UE, asOf, se.S);
    runs.push(r);
  }
  console.log(`\n(title sims: ${NS} per checkpoint x ${SIGS.length} noise levels, ${((Date.now() - t1) / 1000).toFixed(0)} s)`);
  // rating noise sig tuned on the 1st half (both checkpoints, ucl + uel pooled)
  const llOf = (r, pm) => LLf(pm.get(r.se.champ) || 0);
  const sigLL = SIGS.map(s => mean(runs.filter(r => H1(r.se) && r.se.L !== 'uecl').map(r => llOf(r, r.p[s]))));
  const sig = SIGS[sigLL.indexOf(Math.min(...sigLL))]; P.sig = sig;
  console.log(`rating-noise tuning on the 1st half (title LL, ucl+uel, both checkpoints): ${SIGS.map((s, i) => `sig ${s} ${sigLL[i].toFixed(3)}`).join(' · ')} -> sig ${sig}`);
  // baselines: (a) equal over the field (drop-in candidates weighted 1/4), (b1) rating-only softmax of log(att/def) from the same fit, no simulation, (b2) coefficient-proxy softmax
  const wtOf = r => { const S2 = new Set(r.srcField); return t => S2.has(t) ? 0.25 : 1; };
  const universe = r => [...r.field, ...r.srcField];
  const eqP = r => { const U = universe(r), w = wtOf(r), s = U.reduce((a, t) => a + w(t), 0); return (w(r.se.champ) || 0) / s; };
  const b1 = (r, beta) => softmax(universe(r), t => strength(r.M, t), beta, wtOf(r)).get(r.se.champ) || 0;
  const b2 = (r, beta) => softmax(universe(r), t => r.coef.get(t) || 0, beta, wtOf(r)).get(r.se.champ) || 0;
  const tuneBeta = (rs, fn, grid) => grid.reduce((b, beta) => { const ll = mean(rs.map(r => LLf(fn(r, beta)))); return !b || ll < b.ll ? {beta, ll} : b; }, null).beta;
  const G1 = Array.from({length: 41}, (_, i) => i * 0.25), G2 = Array.from({length: 41}, (_, i) => i * 0.01);
  const rank = (pm, id, ids) => 1 + ids.filter(t => (pm.get(t) || 0) > (pm.get(id) || 0)).length;
  const summary = [];
  for (const L of Object.keys(COMPS)) for (const cp of ['ko', 'start']) {
    const rs = runs.filter(r => r.se.L === L && r.cp === cp), h1 = rs.filter(r => H1(r.se)), h2 = rs.filter(r => !H1(r.se));
    const beta1 = tuneBeta(h1, b1, G1), beta2 = tuneBeta(h1, b2, G2);
    console.log(`\n${COMPS[L]} -- ${cp === 'ko' ? 'CHECKPOINT 1: start of the knockouts (real first-round pairings; betting window)' : 'CHECKPOINT 2: start of the group / league phase'}  [baseline betas tuned on the 1st half: rating ${beta1}, coefficient ${beta2}]`);
    for (const r of rs) { const pm = r.p[sig], U = universe(r), top = U.slice().sort((x, y) => (pm.get(y) || 0) - (pm.get(x) || 0))[0];
      r.rank = rank(pm, r.se.champ, U); r.top1 = top === r.se.champ; r.pc = pm.get(r.se.champ) || 0;
      const sb = softmax(U, t => strength(r.M, t), beta1, wtOf(r)); r.rankB1 = rank(sb, r.se.champ, U);
      console.log(`  ${r.se.S}-${String(r.se.S + 1).slice(2)} ${H1(r.se) ? 'H1' : 'H2'} ${String(NM.get(r.se.champ)).padEnd(22)} model ${(100 * r.pc).toFixed(1).padStart(5)}% (#${r.rank} of ${r.field.length}${r.srcField.length ? '+' + r.srcField.length + ' drop-in cand.' : ''}) · model #1 ${NM.get(top)} ${(100 * (pm.get(top) || 0)).toFixed(0)}% · rating-only #${r.rankB1} ${(100 * b1(r, beta1)).toFixed(1)}% · coef ${(100 * b2(r, beta2)).toFixed(1)}% · equal ${(100 * eqP(r)).toFixed(1)}%`); }
    for (const [lab, H] of [['1st half', h1], ['2nd half', h2], ['ALL', rs]]) { if (!H.length) continue;
      const m = mean(H.map(r => LLf(r.pc))), e = mean(H.map(r => LLf(eqP(r)))), x1 = mean(H.map(r => LLf(b1(r, beta1)))), x2 = mean(H.map(r => LLf(b2(r, beta2))));
      const strongest = Math.min(x1, x2), pass = m < e && m < strongest;
      console.log(`  ${lab.padEnd(8)} n=${String(H.length).padStart(2)} LL model ${m.toFixed(3)} | equal ${e.toFixed(3)} | rating-only (no sim) ${x1.toFixed(3)} | coefficient ${x2.toFixed(3)} -> ${pass ? 'BEATS both' : 'does NOT beat ' + (m >= e ? 'equal' + (m >= strongest ? ' + the no-model baseline' : '') : 'the no-model baseline')} · model #1 won ${H.filter(r => r.top1).length}/${H.length} · champ avg rank ${mean(H.map(r => r.rank)).toFixed(2)}`);
      if (lab !== 'ALL') summary.push({L, cp, lab, n: H.length, m, e, x1, x2, pass, won: H.filter(r => r.top1).length}); }
  }
  console.log(`\nVERDICT (house bar: model LL < equal AND < the stronger no-model baseline, in BOTH halves, at BOTH checkpoints)`);
  for (const L of Object.keys(COMPS)) { const S = summary.filter(s => s.L === L), ok = S.length === 4 && S.every(s => s.pass);
    console.log(`  ${COMPS[L].padEnd(25)} ${ok ? '🟡 fair' : '❌'}  ${S.map(s => `${s.cp}/${s.lab} ${s.pass ? 'pass' : 'FAIL'} (${s.m.toFixed(2)} v eq ${s.e.toFixed(2)} / rating ${s.x1.toFixed(2)} / coef ${s.x2.toFixed(2)})`).join(' · ')}${L === 'uecl' ? ' -- only 3 + 2 seasons: too few to trust either way' : ''}`); }
  fs.writeFileSync(path.join(CACHE, 'params.json'), JSON.stringify(P));
  console.log(`\nsaved tuned settings -> ${path.join(CACHE, 'params.json')} (keep TUNED in the file equal to them: ${JSON.stringify(P)})`);
  process.exit(0);
}

// ================================================================ live boards
{
  const {UE, DO, NM, CTY} = await loadAll(), P = loadP(), asOf = addDays(today, 1), N = +(arg('--sims') || 40000);
  const S = +today.slice(0, 4) - (today.slice(5) < '07-01' ? 1 : 0);
  const M = fit(DO, UE, asOf, P), only = arg('--only');
  console.log(`UEFA title boards -- ${S}-${String(S + 1).slice(2)} season, matches through ${today} · model: half-life ${P.half} d, shrink ${P.k}, outsider prior x${P.op}, European weight x${P.wU}, draws +${Math.round(P.rho * 100)}%, rating noise ${P.sig}, knockout stretch ${P.sK ?? 1}, European stretch ${P.s ?? 1} / home edge x${P.hE ?? 1} · base home edge x${M.H.toFixed(2)} · ${N} sims`);
  for (const L of only ? [only] : ['ucl', 'uel', 'uecl']) {
    const se = season(UE, L, S); if (!se) { console.log(`${COMPS[L]}: no season data`); continue; }
    const played = se.grp.filter(g => g.fin && g.d < asOf).length, koOn = se.koStart && se.koStart < asOf;
    const st = buildState(se, null, koOn ? 'ko' : 'live', asOf, M, CTY, P), T = titleOdds(st, N, 99);
    const ids = st.field.map(i => st.C.ids[i]).sort((x, y) => (T.get(y) || 0) - (T.get(x) || 0));
    const bk = arg('--book-' + L), {book, miss} = bk ? matchBook(bk, ids, NM) : {book: new Map(), miss: []};
    console.log(`\n${COMPS[L].toUpperCase()} -- league phase ${played}/${se.grp.length} played${played < se.grp.length ? ' (rest simulated)' : ''}${koOn ? ' · knockouts started -- odds are NOT a betting window' : ''} · prices: ${bk ? 'FanDuel screenshot (pasted)' : 'none'}`);
    if (miss.length) console.log(`  (book: no club matched ${miss.join(', ')})`);
    if (arg('--export')) {   // site shape (blueprint-dashboard build_footy). League phase under way or just finished = 'regular'; knockouts on = 'finals' (odds + ratings frozen at the first knock-out match)
      const Mf = koOn ? fit(DO, UE, se.koStart, P) : M, Tf = koOn ? titleOdds(buildState(se, null, 'ko', se.koStart, Mf, CTY, P), N, 99) : T, row = new Map(), seen = g => g.fin && g.hs != null && g.d < asOf;
      for (const g of se.grp) for (const t of [g.h, g.a]) if (!row.has(t)) row.set(t, {t, w: 0, d: 0, l: 0, gf: 0, ga: 0, gp: 0, pts: 0, aw: 0});
      for (const g of se.grp.filter(seen)) for (const [t, f, a] of [[g.h, g.hs, g.as], [g.a, g.as, g.hs]]) { const x = row.get(t); x.gp++; x.gf += f; x.ga += a; if (f > a) { x.w++; x.pts += 3; } else if (f === a) { x.d++; x.pts++; } else x.l++; }
      const tab = [...row.values()].sort((x, y) => y.pts - x.pts || (y.gf - y.ga) - (x.gf - x.ga) || y.gf - x.gf), st2 = t => strength(Mf, t), V = tab.map(x => st2(x.t)), lo = Math.min(...V), hi = Math.max(...V), rk = t => 1 + tab.filter(x => st2(x.t) > st2(t) + 1e-9).length;
      const fin = se.rounds?.at(-1), champ = se.champ && fin && fin.gs.every(seen) && /final$/.test(fin.slug) && !/semi|quarter/.test(fin.slug) ? se.champ : null, out = new Set();
      if (koOn) { tab.slice(24).forEach(x => out.add(x.t)); const inNext = (i, t) => se.rounds.slice(i + 1).some(r => r.gs.some(g => g.h === t || g.a === t));
        se.rounds.forEach((r, i) => { const P2 = new Map(); for (const g of r.gs) { const k = [g.h, g.a].sort().join('|'); (P2.get(k) || P2.set(k, []).get(k)).push(g); }
          for (const L2 of P2.values()) { const need = r === fin && champ ? 1 : 2; if (L2.filter(seen).length < Math.min(need, L2.length) || (L2.length < 2 && !(r === fin && champ))) continue; const [A, B] = [L2[0].h, L2[0].a]; const d = L2.reduce((q, g) => q + (g.h === A ? g.hs - g.as : g.as - g.hs), 0); if (champ && r === fin) out.add(champ === A ? B : A); else if (d) out.add(d > 0 ? B : A); else if (inNext(i, A)) out.add(B); else if (inNext(i, B)) out.add(A); } }); }
      const allDone = se.grp.every(seen), stage = champ ? 'done' : koOn ? 'finals' : played ? 'regular' : 'preseason', nm = t => String(NM.get(t));
      // checklist (uel: every-champion rule, see UEL_FEATS; the other two keep the single rating check)
      const FE = L === 'uel' ? UEL_FEATS : null, fv = (k, v) => v == null || !isFinite(v) ? '—' : /rtg/.test(k) ? (v >= 0 ? '+' : '') + v.toFixed(2) : v.toFixed(2);
      let prof = null;
      if (FE) { const {rows: pr} = euroProfile(UE, Mf, fit(DO, UE, se.start, P), se, null, koOn ? se.koStart : asOf); rankRows(pr, FE); pr.forEach(r => tierScore(r, FE, FE.map(f => f.cut))); prof = new Map(pr.map(r => [r.id, r])); }
      const chk = (t, k, v) => { const r = prof?.get(t); return !FE ? {score: k <= 4 ? 1 : 0, q: [k <= 4], vals: [`${v >= 0 ? '+' : ''}${v.toFixed(2)} #${k}`]}
        : {score: r?.score ?? 0, q: r ? r.q.slice() : FE.map(() => false), vals: FE.map(f => !r ? '—' : `${fv(f.k, r[f.k])} #${r['r_' + f.k]}`)}; };
      fs.writeFileSync(arg('--export'), JSON.stringify({stage, season: S, season_label: `${S}-${String(S + 1).slice(2)}`, profile_season: S, cats: FE ? FE.map(f => cutLabel(f, f.cut, v => (+v).toFixed(2))) : ['Rating'], labels: FE ? FE.map(f => f.label) : ['Rating top 4'], games_left: koOn ? 0 : se.grp.length - played, sims: N, sig: null, hfa: null, pools_done: allDone,
        pools_end: se.grp.map(g => g.d).sort().at(-1), gp_now: [Math.min(...tab.map(x => x.gp)), Math.max(...tab.map(x => x.gp))], pct: koOn ? 100 : Math.round(100 * played / se.grp.length), frac: played / se.grp.length, first_final: se.koStart || `${S + 1}-02-18`, premier: champ ? nm(champ) : null,
        teams: tab.map((x, i) => { const v = st2(x.t), k = rk(x.t); return {name: nm(x.t), pos: i + 1, w: x.w, l: x.l, d: x.d, gp: x.gp, pf: x.gf, pa: x.ga, pts: x.pts, ...chk(x.t, k, v), idx: hi > lo ? +(100 * (v - lo) / (hi - lo)).toFixed(1) : 50, rtg: +v.toFixed(2), reg: null, p: Tf.get(x.t) || 0, minor: null, alive: !koOn ? null : champ ? x.t === champ : !out.has(x.t)}; })}));
      console.log('exported -> ' + arg('--export')); }
    const show = bk ? ids.filter((t, i) => i < 10 || book.has(t)) : ids.slice(0, 10);
    const pts = new Map(); for (const g of se.grp) if (g.fin && g.d < asOf) { for (const [t, p] of [[g.h, g.hs > g.as ? 3 : g.hs === g.as ? 1 : 0], [g.a, g.as > g.hs ? 3 : g.hs === g.as ? 1 : 0]]) pts.set(t, (pts.get(t) || 0) + p); }
    show.forEach(t => { const p = T.get(t) || 0, b = book.get(t), ev = b ? p * dec(b.am) - 1 : null;
      console.log(`  #${String(ids.indexOf(t) + 1).padStart(2)} ${String(NM.get(t)).padEnd(26)} ${String(pts.get(t) || 0).padStart(2)} pts | rating ${strength(M, t).toFixed(2).padStart(5)} | title ${(100 * p).toFixed(1).padStart(5)}% fair ${fairAm(p).padStart(7)}${b ? ` | FanDuel ${b.am > 0 ? '+' : ''}${b.am} EV ${ev >= 0 ? '+' : ''}${Math.round(100 * ev)}%` : ''}`); });
  }
}
