// IIHF World Junior (U20) Championship title engine (built 2026-12-14, same house pattern as euhockey.mjs / nbl.mjs).
// Edition Y = the year the tournament ENDS (2027 = Dec 26 2026 - Jan 5 2027). 2022 = the August 2022 replay (the December 2021 games were annulled:
// they feed the ratings only).
// Data: Wikipedia raw wikitext, one page per edition ("<Y> World Junior Ice Hockey Championships", 1992-2027): every top-division game box
// (date, teams, score, OT/SO flag, section = group / relegation / quarterfinal / semifinal / bronze / gold / placement), the group tables
// (final group order) and the infobox host country. Cached in %TEMP%\pro_bp_cache\wjc (finished editions never re-fetched; the coming one every 6 h).
// 1992-1995 were 8-team round robins (no playoffs) -> ratings prior only. Title editions 1996-2026 (two groups of 5):
//   1996-97, 1999, 2003-13 'bye':  group winners straight to the semis, 2nd v 3rd crossover quarterfinals (A2-B3, B2-A3), semis B1 v W(A2-B3), A1 v W(B2-A3)
//   1998, 2000-02, 2014-19 'qf8f': top 4 per group, quarterfinals A1-B4, A2-B3, B1-A4, B2-A3, FIXED semis W(A1-B4) v W(B2-A3), W(B1-A4) v W(A2-B3)
//   2020 on   'qf8r': same quarterfinals, semis RE-SEEDED (best remaining group finish, then group points, goal diff, goals for, v the worst)
//   (both verified against every real bracket with `check`). Points: 2-1-0 with ties through 2006, 3-2-1-0 (OT/shootout) from 2007.
// Model: nation ratings from goal MARGINS (recency-weighted ridge regression over every earlier top-division game, margins capped, OT/SO = 1 goal,
// a team new to the top division is shrunk toward a lower prior) + a host-nation edge (grid incl. estimated-per-fit; the 1st-half tuning picked
// FIXED 0 -- the per-fit estimate swung -0.4..+1.0 goals with the last host or two); P(win) = Phi(margin/sigma).
// VERDICT (backtest 2026-12-14, 31 editions 1996-2026, tuned on 1996-2011, output in study/results/wjc-backtest-2026-12-14.txt): 🟡 fair --
// title log-loss beat equal odds AND the no-model bar in both halves at both checkpoints: pre-tournament 1.522 | 1.788 vs equal 2.303 and
// previous-WJC finish 1.892 | 2.449 (nation history 1.914 | 1.869); after the group stage 1.301 | 1.424 vs equal 1.864 | 2.041 and group finish
// 1.718 | 1.718. Model #1 won 13/31 pre-tournament (8/16 | 5/15), 18/31 after the groups. Not tested against real prices (none on file).
// Tournament sim: group round robin (points, then head-to-head among the tied, goal diff, goals for) -> that era's bracket.
//   node wjc.mjs check | backtest | dump | [live] [--book "Canada:+105,USA:+300,..."] [--book2 "..."] [--sims N]
// NO KALSHI / Polymarket / sportsbook sites; no Odds API credits. Prices only from the user's screenshot (--book / --book2).
import fs from 'node:fs'; import os from 'node:os'; import path from 'node:path';
import {rankRows, score as tierScore, cutLabel} from './tiers.mjs';

const [mode0 = 'live', ...rest0] = process.argv.slice(2);
const mode = mode0.startsWith('--') ? 'live' : mode0, rest = mode0.startsWith('--') ? [mode0, ...rest0] : rest0;
const arg = k => { const i = rest.indexOf(k); return i >= 0 ? rest[i + 1] : null; };
const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) blueprint-research-script';
const sleep = ms => new Promise(r => setTimeout(r, ms));
const mean = a => a.length ? a.reduce((s, v) => s + v, 0) / a.length : NaN;
const today = process.env.BP_TODAY || new Date().toLocaleDateString('en-CA');
const NEXT = +today.slice(0, 4) + (+today.slice(5, 7) >= 7 ? 1 : 0);   // the edition that ends next (Dec 2026 -> 2027)
const FIRST = 1992, TITLE0 = 1996;
const CACHE = path.join(os.tmpdir(), 'pro_bp_cache', 'wjc'); fs.mkdirSync(CACHE, {recursive: true});
const fmtOf = Y => Y >= 2020 ? 'qf8r' : Y >= 2014 || Y === 1998 || (Y >= 2000 && Y <= 2002) ? 'qf8f' : Y >= 1996 ? 'bye' : null;   // verified with `check`
const otEra = Y => Y >= 2007;   // 3-2-1-0 with OT/shootout; before: 2-1-0 with ties in the group stage
const NAME = {CAN: 'Canada', USA: 'USA', SWE: 'Sweden', FIN: 'Finland', RUS: 'Russia', CZE: 'Czechia', SVK: 'Slovakia', SUI: 'Switzerland', GER: 'Germany',
  LAT: 'Latvia', NOR: 'Norway', DEN: 'Denmark', KAZ: 'Kazakhstan', BLR: 'Belarus', UKR: 'Ukraine', AUT: 'Austria', FRA: 'France', SLO: 'Slovenia', POL: 'Poland',
  ITA: 'Italy', JPN: 'Japan'};
const ALIAS = {US: 'USA', LVA: 'LAT', DEU: 'GER', SVN: 'SLO', 'UNITED STATES': 'USA', CANADA: 'CAN', SWEDEN: 'SWE', FINLAND: 'FIN', RUSSIA: 'RUS', 'CZECH REPUBLIC': 'CZE',
  CZECHIA: 'CZE', SLOVAKIA: 'SVK', SWITZERLAND: 'SUI', GERMANY: 'GER', LATVIA: 'LAT', NORWAY: 'NOR', DENMARK: 'DEN', KAZAKHSTAN: 'KAZ', BELARUS: 'BLR', UKRAINE: 'UKR',
  AUSTRIA: 'AUT', FRANCE: 'FRA', SLOVENIA: 'SLO', POLAND: 'POL', ITALY: 'ITA', JAPAN: 'JPN'};
const code = s => { const u = String(s).trim().toUpperCase(); return ALIAS[u] || u; };
const nm = c => NAME[c] || c;

// ---------- data ----------
async function page(Y) {
  const f = path.join(CACHE, `t${Y}.txt`);
  if (fs.existsSync(f) && fs.statSync(f).size > 1000 && (Y < NEXT || Date.now() - fs.statSync(f).mtimeMs < 6 * 3600e3)) return fs.readFileSync(f, 'utf8');
  const u = `https://en.wikipedia.org/w/index.php?title=${Y}_World_Junior_Ice_Hockey_Championships&action=raw`;
  for (let a = 0; a < 4; a++) { try { const r = await fetch(u, {headers: {'User-Agent': UA}, signal: AbortSignal.timeout(60e3)}); if (r.ok) { const t = await r.text(); fs.writeFileSync(f, t); await sleep(500); return t; } } catch {} await sleep(1500 * (a + 1)); }
  if (fs.existsSync(f)) return fs.readFileSync(f, 'utf8');
  throw new Error(`wikipedia ${Y}: no data`);
}
// template at i ('{{...}}', nested templates and [[links]] respected) -> {end, params: {key: value}, raw}
function template(t, i) {
  let d = 0, j = i, sq = 0; const parts = []; let cur = '';
  for (; j < t.length; j++) {
    const two = t.slice(j, j + 2);
    if (two === '{{') { d++; if (d > 1) cur += two; j++; continue; }
    if (two === '}}') { d--; if (d === 0) { parts.push(cur); break; } cur += two; j++; continue; }
    if (two === '[[') { sq++; cur += two; j++; continue; }
    if (two === ']]') { sq = Math.max(0, sq - 1); cur += two; j++; continue; }
    if (t[j] === '|' && d === 1 && !sq) { parts.push(cur); cur = ''; continue; }
    cur += t[j];
  }
  const params = {}; for (const p of parts.slice(1)) { const k = p.indexOf('='); if (k > 0) params[p.slice(0, k).trim().toLowerCase()] = p.slice(k + 1).trim(); }
  return {end: j + 2, params, raw: t.slice(i, j + 2), name: parts[0]?.trim()};
}
const MON = {january: 1, february: 2, march: 3, april: 4, may: 5, june: 6, july: 7, august: 8, september: 9, october: 10, november: 11, december: 12};
function isoDate(s, Y) {
  s = String(s).replace(/\{\{[^|}]*\|/g, ' ').replace(/[{}|\[\]]/g, ' ');
  let m = s.match(/(\d{4})-(\d{2})-(\d{2})/); if (m) return m[0];
  let mo, d, y;
  m = s.match(/([A-Za-z]+)\s+(\d{1,2})(?!\d),?\s*(\d{4})?/);   // "December 26, 2025" (not "December 2025")
  if (m && MON[m[1].toLowerCase()]) { mo = MON[m[1].toLowerCase()]; d = +m[2]; y = m[3] ? +m[3] : null; }
  else { m = s.match(/(\d{1,2})\s+([A-Za-z]+)\s*(\d{4})?/);   // "26 December 2025"
    if (m && MON[m[2].toLowerCase()]) { mo = MON[m[2].toLowerCase()]; d = +m[1]; y = m[3] ? +m[3] : null; } }
  if (!mo) return null; if (!y) y = mo >= 7 ? Y - 1 : Y;
  return `${y}-${String(mo).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
}
const teamOf = s => { const m = String(s).match(/\{\{\s*(?:ihj|ihj-rt|ice hockey|flagicon|flag)\s*\|\s*([^|}]+)/i) || String(s).match(/\[\[([^\]|]+)/); return m ? code(m[1]) : null; };   // 1993 '[[Czech Republic]] and [[Slovakia]]' -> CZE
const kindOf = h => /december 2021/i.test(h) ? 'X' : /relegation/i.test(h) ? 'R' : /group\s*([AB])\b/i.test(h) ? 'G' + h.match(/group\s*([AB])\b/i)[1].toUpperCase()
  : /quarter/i.test(h) ? 'QF' : /semi/i.test(h) ? 'SF' : /bronze|third|3rd/i.test(h) ? 'B' : /gold|^\s*final\s*$/i.test(h) ? 'F'
  : /fifth|5th|7th|seventh|consolation|placement/i.test(h) ? 'P' : 'X';
function parse(Y, txt) {
  const cut = txt.search(/^={2,3}\s*(Pool B|Division I)\b/m), top = cut > 0 ? txt.slice(0, cut) : txt;
  const heads = [...top.matchAll(/^(={2,5})\s*(.*?)\s*\1\s*$/gm)].map(m => ({i: m.index, h: m[2], lv: m[1].length}));
  // section kind: the deepest heading, else its parent (2009 'Relegation round' > 'Results', 2000 'Relegation round' > '10-minute tie-break game')
  const kindAt = i => { const st = []; for (const x of heads) { if (x.i > i) break; while (st.length && st.at(-1).lv >= x.lv) st.pop(); st.push(x); }
    for (let j = st.length - 1; j >= 0; j--) { const k = kindOf(st[j].h); if (k !== 'X' || /december 2021/i.test(st[j].h)) return k; } return 'X'; };
  const games = [], tables = {}, skipped = [];
  const hostM = top.match(/\|\s*country\s*=\s*([^\n|]+)/i), host = hostM ? code(hostM[1].replace(/\{\{[^|}]*\|([^}|]+)[^}]*\}\}/g, '$1').replace(/[\[\]]/g, '').split(/,| and |<br/)[0]) : null;
  for (const m of top.matchAll(/\{\{\s*(ice\s*hockey\s*box|#invoke:\s*sports table)/gi)) {
    const T = template(top, m.index), k = kindAt(m.index);
    if (/sports table/i.test(m[1])) {
      if (!/^G[AB]$/.test(k)) continue;
      let order = T.params.team_order ? T.params.team_order.split(',').map(code) : null;
      if (!order) { order = []; for (const [key, v] of Object.entries(T.params)) { const n = key.match(/^team(\d+)$/); if (n) order[+n[1] - 1] = code(v); } order = order.filter(Boolean); }
      if (order.length) tables[k[1]] = order; continue;
    }
    const P = T.params, a = teamOf(P.team1), b = teamOf(P.team2), sc = String(P.score || '');
    const s = sc.match(/(\d+)\s*[–—\-:]\s*(\d+)/);
    if (!a || !b || !s || /cancel|forfeit/i.test(sc) || /forfeit/i.test(T.raw)) { skipped.push(`${k} ${a}-${b} "${sc.slice(0, 30)}"`); continue; }
    const tail = sc.slice(s.index + s[0].length);
    const d = isoDate(P.date, Y) || games.at(-1)?.d; if (!d) { skipped.push(`${k} ${a}-${b} no date`); continue; }
    games.push({Y, d, a, b, as: +s[1], bs: +s[2], ot: /OT|overtime|\bSO\b|shoot|GWS|penalt/i.test(tail), k});
  }
  games.sort((x, y) => x.d.localeCompare(y.d));
  const grp = {A: [], B: []}; for (const g of games) if (g.k === 'GA' || g.k === 'GB') for (const t of [g.a, g.b]) if (!grp[g.k[1]].includes(t)) grp[g.k[1]].push(t);
  // a coming edition: groups from the tables; (2026-12-27) and ALWAYS add the table teams -- once day 1 was played, the groups held only the
  // 4 teams that had played (Canada + USA vanished from the board, Czechia/Sweden 42% each)
  for (const L of ['A', 'B']) for (const t of tables[L] || []) if (!grp[L].includes(t)) grp[L].push(t);
  const f = games.find(g => g.k === 'F'), champ = f ? (f.as > f.bs ? f.a : f.b) : null;
  const ko = games.filter(g => /QF|SF/.test(g.k)).map(g => g.d).sort()[0] || null;
  return {Y, host, games, grp, tables, champ, first: games.filter(g => g.k !== 'X')[0]?.d || null, ko, skipped};
}
async function loadAll() { const E = {}; for (let Y = FIRST; Y <= NEXT; Y++) { try { E[Y] = parse(Y, await page(Y)); } catch (e) { console.error(e.message); } } return E; }

// ---------- group standings ----------
const ptsOf = (Y, gf, ga, ot) => otEra(Y) ? (gf > ga ? (ot ? 2 : 3) : (ot ? 1 : 0)) : (gf > ga ? 2 : gf === ga ? 1 : 0);
// rows: {id, p, gf, ga} ; games: [{a, b, as, bs, ot}] ; points, then head-to-head among the tied (points, goal diff, goals for), then goal diff, goals for
function rankGroup(Y, teams, games) {
  const T = new Map(teams.map(t => [t, {id: t, p: 0, gf: 0, ga: 0, rnd: Math.random()}]));
  for (const g of games) { const A = T.get(g.a), B = T.get(g.b); if (!A || !B) continue; A.p += ptsOf(Y, g.as, g.bs, g.ot); B.p += ptsOf(Y, g.bs, g.as, g.ot); A.gf += g.as; A.ga += g.bs; B.gf += g.bs; B.ga += g.as; }
  const byP = new Map(); for (const t of T.values()) { if (!byP.has(t.p)) byP.set(t.p, []); byP.get(t.p).push(t); }
  for (const tied of byP.values()) if (tied.length > 1) { const S = new Set(tied.map(t => t.id)); for (const t of tied) { t.hp = 0; t.hgd = 0; t.hgf = 0; }
    for (const g of games) if (S.has(g.a) && S.has(g.b)) { const A = T.get(g.a), B = T.get(g.b); A.hp += ptsOf(Y, g.as, g.bs, g.ot); B.hp += ptsOf(Y, g.bs, g.as, g.ot); A.hgd += g.as - g.bs; B.hgd += g.bs - g.as; A.hgf += g.as; B.hgf += g.bs; } }
  return [...T.values()].sort((x, y) => y.p - x.p || (y.hp || 0) - (x.hp || 0) || (y.hgd || 0) - (x.hgd || 0) || (y.hgf || 0) - (x.hgf || 0) || (y.gf - y.ga) - (x.gf - x.ga) || y.gf - x.gf || x.rnd - y.rnd);
}

// ---------- knockout ----------
// order = {A: [ids by group finish], B: [...]}, st = Map id -> {pos, p, gd, gf} (for the re-seeded semis), play(x, y) -> winner. Returns {champ, pairs}
function runKO(fmt, order, st, play, semis = fmt === 'qf8r' ? 'reseed' : 'fixed') {
  const A = order.A, B = order.B, pairs = [], go = (x, y) => { pairs.push([x, y]); return play(x, y); };
  if (fmt === 'bye') { const q1 = go(A[1], B[2]), q2 = go(B[1], A[2]), s1 = go(B[0], q1), s2 = go(A[0], q2); return {champ: go(s1, s2), pairs}; }
  const q = [go(A[0], B[3]), go(A[1], B[2]), go(B[0], A[3]), go(B[1], A[2])];
  let s1, s2;
  if (semis === 'reseed') { const k = id => { const s = st.get(id); return [s.pos, -s.p, -s.gd, -s.gf]; };
    const r = q.slice().sort((x, y) => { const a = k(x), b = k(y); for (let i = 0; i < 4; i++) if (a[i] !== b[i]) return a[i] - b[i]; return 0; });
    s1 = go(r[0], r[3]); s2 = go(r[1], r[2]); }
  else { s1 = go(q[0], q[3]); s2 = go(q[2], q[1]); }
  return {champ: go(s1, s2), pairs};
}
const stats = (rows) => new Map(rows.map((t, i) => [t.id, {pos: i + 1, p: t.p, gd: t.gf - t.ga, gf: t.gf}]));

// ---------- ratings ----------
function erf(x) { const t = 1 / (1 + 0.3275911 * Math.abs(x)), y = 1 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * Math.exp(-x * x); return x >= 0 ? y : -y; }
const Phi = x => 0.5 * (1 + erf(x / Math.SQRT2));
const PhiInv = p => { let lo = -8, hi = 8; for (let i = 0; i < 60; i++) { const m = (lo + hi) / 2; if (Phi(m) < p) lo = m; else hi = m; } return (lo + hi) / 2; };
const randn = () => { let u = 0, v = 0; while (!u) u = Math.random(); while (!v) v = Math.random(); return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v); };
const LLf = (p, y) => -(y * Math.log(Math.max(p, 1e-6)) + (1 - y) * Math.log(Math.max(1 - p, 1e-6)));
// ALL = every top-division game (date order) with its edition's host; prior(t) = rating mean a team is shrunk toward
function fit(ALL, asOf, P, newT) {
  const t0 = Date.parse(asOf + 'T12:00:00Z'), G = [];
  for (const g of ALL) { if (g.d >= asOf) break; const age = (t0 - g.t) / 864e5; if (age > 8 * P.half) continue; G.push(g); }
  const T = [...new Set(G.flatMap(g => [g.a, g.b]))], ix = new Map(T.map((t, i) => [t, i])), r = new Float64Array(T.length), pm = T.map(t => newT?.has(t) ? P.pm : 0);
  for (let i = 0; i < T.length; i++) r[i] = pm[i];
  const n = G.length, ai = new Int32Array(n), bi = new Int32Array(n), w = new Float64Array(n), m = new Float64Array(n), hs = new Int8Array(n);
  G.forEach((g, i) => { ai[i] = ix.get(g.a); bi[i] = ix.get(g.b); w[i] = Math.pow(0.5, (t0 - g.t) / 864e5 / P.half); m[i] = Math.max(-P.cap, Math.min(P.cap, g.as - g.bs)); hs[i] = g.host === g.a ? 1 : g.host === g.b ? -1 : 0; });
  let H = 0;
  for (let it = 0; it < 25; it++) {
    const num = pm.map(v => P.lam * v), den = new Float64Array(T.length).fill(P.lam);
    // Jacobi-style sweep (fast, converges with the ridge term)
    for (let i = 0; i < n; i++) { const res = m[i] - H * hs[i]; num[ai[i]] += w[i] * (res + r[bi[i]]); den[ai[i]] += w[i]; num[bi[i]] += w[i] * (-res + r[ai[i]]); den[bi[i]] += w[i]; }
    for (let k = 0; k < T.length; k++) r[k] = 0.5 * r[k] + 0.5 * num[k] / den[k];
    if (P.hfix != null) { H = P.hfix; continue; }   // a fixed, tuned host edge (the per-fit estimate swings with the last one or two hosts)
    let hn = 0, hd = 3; for (let i = 0; i < n; i++) if (hs[i]) { hn += w[i] * hs[i] * (m[i] - (r[ai[i]] - r[bi[i]])); hd += w[i]; } H = hn / hd;
  }
  const R = new Map(T.map((t, i) => [t, r[i]])); return {r: R, H, pm: P.pm, newT};
}
const rt = (M, t) => M.r.has(t) ? M.r.get(t) : (M.newT?.has(t) ? M.pm : M.pm);   // never-seen nation = the new-team prior
const mu = (M, a, b, host) => rt(M, a) - rt(M, b) + (host === a ? M.H : host === b ? -M.H : 0);

// ---------- tournament sim ----------
// from = 'pre' (whole tournament) | 'ko' (real group order, knockout only)
function simulate(E, M, P, N, from, shape, played = []) {   // played = real group games already played (kept, not simulated)
  const Y = E.Y, fmt = fmtOf(Y), cup = new Map(), host = E.host, tOT = P.sig * PhiInv((1 + shape.ot) / 2);
  const play = (x, y) => (mu(M, x, y, host) + P.sig * randn()) > 0 ? x : y;
  let fixed = null;
  if (from === 'ko') { const rA = realGroup(E, 'A'), rB = realGroup(E, 'B'); fixed = {order: {A: rA.map(t => t.id), B: rB.map(t => t.id)}, st: new Map([...stats(rA), ...stats(rB)])}; }
  const pairsA = [], pairsB = []; for (const [L, arr] of [['A', pairsA], ['B', pairsB]]) { const g = E.grp[L]; for (let i = 0; i < g.length; i++) for (let j = i + 1; j < g.length; j++) arr.push([g[i], g[j]]); }
  for (let s = 0; s < N; s++) {
    let order, st;
    if (fixed) ({order, st} = fixed);
    else { order = {}; st = new Map();
      for (const [L, pr] of [['A', pairsA], ['B', pairsB]]) { const gs = [];
        for (const [a, b] of pr) { const real = played.find(g => (g.a === a && g.b === b) || (g.a === b && g.b === a)); if (real) { gs.push(real); continue; }
          const mg = mu(M, a, b, host) + P.sig * randn();
          if (Math.abs(mg) < tOT) { if (!otEra(Y)) gs.push({a, b, as: 0, bs: 0, ot: false}); else gs.push(mg > 0 ? {a, b, as: 1, bs: 0, ot: true} : {a, b, as: 0, bs: 1, ot: true}); }
          else { const x = Math.max(1, Math.round(Math.abs(mg))); gs.push(mg > 0 ? {a, b, as: x, bs: 0, ot: false} : {a, b, as: 0, bs: x, ot: false}); } }
        const rows = rankGroup(Y, E.grp[L], gs); order[L] = rows.map(t => t.id); for (const [k, v] of stats(rows)) st.set(k, v); } }
    const ch = runKO(fmt, order, st, play).champ; cup.set(ch, (cup.get(ch) || 0) + 1);
  }
  return new Map([...cup].map(([k, v]) => [k, v / N]));
}
// the real group order: the Wikipedia table's order (checked against the computed one in `check`)
function realGroup(E, L) {
  const gs = E.games.filter(g => g.k === 'G' + L), rows = rankGroup(E.Y, E.grp[L], gs), byId = new Map(rows.map(r => [r.id, r]));
  const tb = E.tables[L]; if (tb && tb.length === rows.length && tb.every(t => byId.has(t))) return tb.map(t => byId.get(t));
  return rows;
}
// group-stage OT share (3-2-1-0 era) or tie share (before) from the editions before Y
function shapeFor(E, Y) {
  const gs = Object.values(E).filter(e => e.Y < Y && fmtOf(e.Y) && otEra(e.Y) === otEra(Y)).flatMap(e => e.games.filter(g => /^G/.test(g.k)));
  if (gs.length < 20) return {ot: otEra(Y) ? 0.15 : 0.08};
  return {ot: otEra(Y) ? mean(gs.map(g => g.ot ? 1 : 0)) : mean(gs.map(g => g.as === g.bs ? 1 : 0))};
}

// ---------- shared helpers ----------
const ALLG = E => Object.values(E).flatMap(e => e.games.map(g => ({...g, host: e.host, t: Date.parse(g.d + 'T12:00:00Z')}))).sort((x, y) => x.t - y.t);
const teamsOf = e => [...e.grp.A, ...e.grp.B];
const newTeams = (E, Y) => { const prev = E[Y - 1] ? new Set([...teamsOf(E[Y - 1]), ...E[Y - 1].games.map(g => g.a)]) : new Set(); return new Set(teamsOf(E[Y]).filter(t => !prev.has(t))); };
// final-finish bucket at an edition: 1, 2, 3, 4, '5-8', '9-10' (relegation round) ; RR era: ladder position (1-4, then '5-8')
function finish(e) {
  const B = new Map(); if (!e) return B;
  if (!fmtOf(e.Y)) { const rows = rankGroup(e.Y, [...new Set(e.games.flatMap(g => [g.a, g.b]))], e.games); rows.forEach((t, i) => B.set(t.id, i < 4 ? String(i + 1) : '5-8')); return B; }
  const F = e.games.find(g => g.k === 'F'), Bz = e.games.find(g => g.k === 'B');
  for (const t of teamsOf(e)) B.set(t, e.games.some(g => g.k === 'R' && (g.a === t || g.b === t)) ? '9-10' : '5-8');
  if (Bz) { B.set(Bz.as > Bz.bs ? Bz.a : Bz.b, '3'); B.set(Bz.as > Bz.bs ? Bz.b : Bz.a, '4'); }
  if (F) { B.set(F.as > F.bs ? F.a : F.b, '1'); B.set(F.as > F.bs ? F.b : F.a, '2'); }
  return B;
}
const fair = p => p < 0.00005 ? '—' : p >= 0.5 ? '-' + Math.round(100 * p / (1 - p)) : '+' + Math.round(100 * (1 - p) / p);
const P0 = {half: 365, lam: 0.25, cap: 7, pm: -3, hfix: 0, sig: 2.6};   // = the 2026-12-14 backtest's tuned params (the site's bot has no cache); params.json after a newer `backtest` wins
const loadP = () => { const f = path.join(CACHE, 'params.json'); return fs.existsSync(f) ? JSON.parse(fs.readFileSync(f, 'utf8')) : P0; };

// ---------- every-champion checklist (profile at the bet checkpoint = end of the group stage, before the first knockout game) ----------
// CANDS = what `dump` writes for study/criteria.mjs (group-stage games only + the engine's ratings + the previous WJC finish).
const CANDS = [{k: 'pos', dir: -1, label: 'Group position', value: true, rank: false, dec: 0}, {k: 'ppg', dir: 1, label: 'Points %', value: true},
  {k: 'wp', dir: 1, label: 'Win %', value: true}, {k: 'rwp', dir: 1, label: 'Regulation wins/game', value: true},
  {k: 'mgn', dir: 1, label: 'Goal diff/game', value: true}, {k: 'gfpg', dir: 1, label: 'Goals for/game', value: true}, {k: 'gapg', dir: -1, label: 'Goals against/game', value: true},
  {k: 'rtg', dir: 1, label: 'Rating', value: true}, {k: 'rtg0', dir: 1, label: 'Pre-tournament rating', value: true},
  {k: 'prev', dir: -1, label: 'Previous WJC finish', value: true, rank: false, dec: 1}];
// FEATS = the every-champion rule (2026-12-27, user: "create checklist based on past champs ... whether 1 champ or 500"): `dump` -> study/criteria.mjs wjc
// --kmin 2 --kmax 5, fewest knockout teams with every champion clearing it = the 5-check rule below, FIXED cutoffs = the loosest of the 31 champions
// 1996-2026 (each one cleared all 5; ~3.8 of the ~7.1 knockout teams do). Honest test (whole search re-run without each edition): the hidden champion
// cleared all 5 in 29/31 (15/16 | 14/15); log-loss beat a coin flip over the knockout field in both halves (1.528 vs 1.864 | 1.644 vs 2.041).
// Misses: 2002 Russia (points %), 2019 Finland (rating). The 2-check rule (goal diff/g + pre-tournament rating) tested a hair better (30/31, 1.462 | 1.664)
// but lets ~4.0 teams through. CONTEXT ONLY (tiers on the site) -- the title odds and the value rule do not use it. Live: the same cutoffs on the
// group games played so far (a team with no game yet fails the group-stage checks).
const FEATS = [{k: 'rwp', dir: 1, kind: 'value', label: 'Regulation wins/game', cut: 0.5}, {k: 'mgn', dir: 1, kind: 'value', label: 'Goal diff/game', cut: 1},
  {k: 'gfpg', dir: 1, kind: 'value', label: 'Goals for/game', cut: 3}, {k: 'rtg', dir: 1, kind: 'rank', label: 'Rating', cut: 5},
  {k: 'rtg0', dir: 1, kind: 'value', label: 'Pre-tournament rating', cut: 0.575}];
const fv = (k, v) => v == null || !isFinite(v) ? '—' : k === 'rtg' || k === 'rtg0' || k === 'mgn' ? (v >= 0 ? '+' : '') + v.toFixed(2) : /ppg|wp|rwp/.test(k) ? v.toFixed(3) : k === 'pos' ? String(v) : v.toFixed(2);
const cutTxt = f => cutLabel(f, f.cut, v => f.k === 'rtg0' ? '+' + (+v).toFixed(3) : fv(f.k, +v));   // 0.575 would print as 0.57
const PREV = {'1': 1, '2': 2, '3': 3, '4': 4, '5-8': 6.5, '9-10': 9.5};   // finish bucket -> number (not in the top division the year before = 11)
// every team of edition Y as of asOf: group games before asOf, rating fit on every game before asOf, pre-tournament rating (fit before the first game)
function profile(E, Y, ALL, P, asOf) {
  const e = E[Y], NT = newTeams(E, Y), M = fit(ALL, asOf, P, NT), M0 = e.first && e.first < asOf ? fit(ALL, e.first, P, NT) : M, mx = otEra(Y) ? 3 : 2;
  const gs = e.games.filter(g => /^G[AB]$/.test(g.k) && g.d < asOf), PF = finish(E[Y - 1]);
  const rows = teamsOf(e).map(t => { const s = {id: t, grp: e.grp.A.includes(t) ? 'A' : 'B', gp: 0, w: 0, rw: 0, p: 0, gf: 0, ga: 0};
    for (const g of gs) { if (g.a !== t && g.b !== t) continue; const my = g.a === t ? g.as : g.bs, op = g.a === t ? g.bs : g.as;
      s.gp++; s.gf += my; s.ga += op; s.p += ptsOf(Y, my, op, g.ot); if (my > op) { s.w++; if (!g.ot) s.rw++; } }
    const n = s.gp || NaN;   // no game yet -> NaN (fails every group-stage check, ranked last)
    return {...s, ppg: s.p / (mx * n), wp: s.w / n, rwp: s.rw / n, mgn: (s.gf - s.ga) / n, gfpg: s.gf / n, gapg: s.ga / n, rtg: rt(M, t), rtg0: rt(M0, t), prev: PREV[PF.get(t)] ?? 11}; });
  // group position: the real final table once every group game is in; mid-group = points %, then goal diff/game, goals for/game (ties share the spot)
  const full = gs.length >= e.grp.A.length * (e.grp.A.length - 1) / 2 + e.grp.B.length * (e.grp.B.length - 1) / 2;
  for (const L of ['A', 'B']) {
    const R = rows.filter(r => r.grp === L);
    if (full) { const ord = realGroup(e, L).map(t => t.id); for (const r of R) r.pos = ord.indexOf(r.id) + 1; continue; }
    const key = r => [r.gp ? r.ppg : -1, r.gp ? r.mgn : -99, r.gp ? r.gfpg : -99];
    for (const r of R) r.pos = 1 + R.filter(o => { const a = key(o), b = key(r); for (let i = 0; i < 3; i++) if (a[i] !== b[i]) return a[i] > b[i]; return false; }).length;
  }
  return {rows, M};
}

// ---------- check ----------
if (mode === 'check') {
  const E = await loadAll();
  for (let Y = FIRST; Y <= NEXT; Y++) { const e = E[Y]; if (!e) { console.log(`${Y}: no page`); continue; }
    const cnt = {}; for (const g of e.games) cnt[g.k] = (cnt[g.k] || 0) + 1;
    let note = '';
    if (fmtOf(Y) && e.champ) {
      const rA = rankGroup(Y, e.grp.A, e.games.filter(g => g.k === 'GA')).map(t => t.id), rB = rankGroup(Y, e.grp.B, e.games.filter(g => g.k === 'GB')).map(t => t.id);
      const tOK = L => !e.tables[L] ? 'no table' : (L === 'A' ? rA : rB).join() === e.tables[L].join() ? 'OK' : `DIFF computed ${(L === 'A' ? rA : rB).join(',')} vs table ${e.tables[L].join(',')}`;
      const order = {A: realGroup(e, 'A').map(t => t.id), B: realGroup(e, 'B').map(t => t.id)}, st = new Map([...stats(realGroup(e, 'A')), ...stats(realGroup(e, 'B'))]);
      const ko = e.games.filter(g => /QF|SF|F/.test(g.k) && g.k !== 'X'), real = new Map(ko.map(g => [[g.a, g.b].sort().join('|'), g.as > g.bs ? g.a : g.b]));
      const tryS = sem => { const miss = []; const r = runKO(fmtOf(Y), order, st, (x, y) => { const w = real.get([x, y].sort().join('|')); if (!w) { miss.push(`${x}-${y}`); return x; } return w; }, sem);
        const used = new Set(r.pairs.map(p => p.slice().sort().join('|'))), extra = ko.filter(g => g.k !== 'P' && !used.has([g.a, g.b].sort().join('|'))).map(g => `${g.k} ${g.a}-${g.b}`);
        return {ok: !miss.length && !extra.length && r.champ === e.champ, miss: [...miss, ...extra.map(x => 'unused ' + x)]}; };
      const rs = tryS('reseed'), fx = tryS('fixed');
      note = ` · group A ${tOK('A')} · group B ${tOK('B')} · bracket (${fmtOf(Y)}): reseeded semis ${rs.ok ? 'OK' : 'MISMATCH ' + rs.miss.join(' ')} | fixed semis ${fx.ok ? 'OK' : 'MISMATCH ' + fx.miss.join(' ')}`;
    }
    console.log(`${Y}: host ${e.host} · ${e.games.length} games ${JSON.stringify(cnt)} · groups A ${e.grp.A.join(',')} | B ${e.grp.B.join(',')} · champion ${e.champ || '—'} · ${e.first} .. KO ${e.ko}${note}${e.skipped.length ? ' · skipped: ' + e.skipped.join('; ') : ''}`);
  }
  process.exit(0);
}

// ---------- dump: every title edition's end-of-group-stage profile -> study/data/wjc.json (input for study/criteria.mjs) ----------
if (mode === 'dump') {
  const E = await loadAll(), ALL = ALLG(E), P = loadP();
  const out = {sport: 'wjc', label: 'IIHF World Junior Championship title', when: 'end of the group stage (before the first knockout game = when the bet window closes)',
    fieldLabel: 'the knockout teams (top 4 per group; top 3 in the bye years)', universeLabel: 'all 10 teams of the edition', cands: CANDS, seasons: []};
  for (let Y = TITLE0; Y < NEXT; Y++) { const e = E[Y]; if (!e || !fmtOf(Y) || !e.champ || !e.ko) continue;
    const {rows} = profile(E, Y, ALL, P, e.ko), field = [...new Set(e.games.filter(g => /^(QF|SF|F|B)$/.test(g.k)).flatMap(g => [g.a, g.b]))];
    out.seasons.push({Y, champ: e.champ, champName: nm(e.champ), field, rows: rows.map(r => Object.fromEntries([['id', r.id], ['name', nm(r.id)], ['gp', r.gp], ...CANDS.map(c => [c.k, r[c.k]])]))}); }
  fs.mkdirSync('C:/Users/User/baseball-blueprint/study/data', {recursive: true});
  fs.writeFileSync('C:/Users/User/baseball-blueprint/study/data/wjc.json', JSON.stringify(out));
  console.log(`dumped ${out.seasons.length} editions -> study/data/wjc.json · champs: ${out.seasons.map(s => { const c = s.rows.find(r => r.id === s.champ);
    return `${s.Y} ${s.champName} (grp #${c.pos}, ${c.gp} gp, field ${s.field.length})`; }).join(', ')}`);
  process.exit(0);
}

const Lg = p => -Math.log(Math.max(p, 1e-4));
const rankIn = (T, id) => 1 + [...T.values()].filter(v => v > (T.get(id) || 0) + 1e-12).length;

// ---------- backtest ----------
if (mode === 'backtest') {
  const E = await loadAll(), ALL = ALLG(E);
  const done = Object.values(E).filter(e => fmtOf(e.Y) && e.champ && e.Y < NEXT).map(e => e.Y), half = Math.ceil(done.length / 2), H1 = done.slice(0, half), H2 = done.slice(half);
  const NT = Object.fromEntries(done.map(Y => [Y, newTeams(E, Y)]));
  // every game of a title edition, predicted from a fit on the games before its date (one fit per game day)
  const days = Y => [...new Set(E[Y].games.filter(g => g.k !== 'X').map(g => g.d))].sort();
  const dec = Ys => Ys.flatMap(Y => E[Y].games.filter(g => g.k !== 'X' && g.as !== g.bs).map(g => ({...g, host: E[Y].host})));
  const fitsFor = (P, Ys) => { const F = new Map(); for (const Y of Ys) for (const d of days(Y)) F.set(d, fit(ALL, d, P, NT[Y])); return F; };
  const evalM = (P, F, Ys) => mean(dec(Ys).map(g => LLf(Phi(mu(F.get(g.d), g.a, g.b, g.host) / P.sig), g.as > g.bs ? 1 : 0)));
  // pre-tournament game LL: every game of the edition predicted from the fit before its first game (what the pre-tournament odds use)
  const evalPre = (P, Ys) => mean(Ys.flatMap(Y => { const M = fit(ALL, E[Y].first, P, NT[Y]); return E[Y].games.filter(g => g.k !== 'X' && g.as !== g.bs).map(g => LLf(Phi(mu(M, g.a, g.b, E[Y].host) / P.sig), g.as > g.bs ? 1 : 0)); }));
  const evalPreF = (P, PF, Ys) => mean(Ys.flatMap(Y => E[Y].games.filter(g => g.k !== 'X' && g.as !== g.bs).map(g => LLf(Phi(mu(PF.get(Y), g.a, g.b, E[Y].host) / P.sig), g.as > g.bs ? 1 : 0))));
  const OBJ = arg('--obj') || 'both';   // both = mean of the every-game-day LL and the pre-tournament-fit LL (the key checkpoint); 'day' alone drifts to grid edges
  let best = null; const t0 = Date.now();
  for (const half of [180, 365, 730, 1095, 1825]) for (const lam of [0.1, 0.25, 0.5, 1, 2, 4, 8]) for (const cap of [3, 5, 7, 99]) for (const pm of [0, -1, -2, -3, -4, -5, -7]) for (const hfix of [null, 0, 0.25, 0.5, 0.75]) {
    const F = OBJ === 'pre' ? null : fitsFor({half, lam, cap, pm, hfix}, H1), PF = OBJ === 'day' ? null : new Map(H1.map(Y => [Y, fit(ALL, E[Y].first, {half, lam, cap, pm, hfix}, NT[Y])]));
    for (const sig of [1.6, 1.8, 2, 2.2, 2.4, 2.6, 2.8, 3, 3.3, 3.6, 4]) { const P = {half, lam, cap, pm, hfix, sig};
      const ll = OBJ === 'day' ? evalM(P, F, H1) : OBJ === 'pre' ? evalPreF(P, PF, H1) : (evalM(P, F, H1) + evalPreF(P, PF, H1)) / 2; if (!best || ll < best.ll) best = {P, ll}; } }
  const P = best.P, F = fitsFor(P, done);
  const out = []; const say = s => { out.push(s); console.log(s); };
  say(`IIHF World Junior Championship (U20) title backtest -- run ${today} · engine baseball-blueprint/pro/wjc.mjs`);
  say(`DATA: Wikipedia raw wikitext, one page per edition 1992-${NEXT} (top division only; 1992-95 = 8-team round robins, ratings prior only). Title editions ${done[0]}-${done[done.length - 1]}: ${done.length} (${done.join(', ')}).`);
  say(`  2022 = the August 2022 replay (the annulled December 2021 games feed the ratings only; forfeits + cancelled games skipped).`);
  say(`  halves: ${H1[0]}-${H1[H1.length - 1]} (${H1.length}, tuning) / ${H2[0]}-${H2[H2.length - 1]} (${H2.length}, held out) · formats (each replays every real bracket): 1996-97, 1999, 2003-13 group winners bye to the semis + 2nd v 3rd quarterfinals; 1998, 2000-02, 2014-19 top-4 quarterfinals + fixed semis; 2020 on top-4 quarterfinals + re-seeded semis`);
  say(`  games used: ${ALL.length} top-division games (${ALL.filter(g => g.k !== 'X').length} in title editions' sections + prior/annulled)`);
  say(`\nGAMES (refit every game day; tuned on the 1st half only, grid half-life x shrink x margin cap x new-team prior x host edge x sigma, objective = mean of every-game-day LL and pre-tournament-fit LL, ${((Date.now() - t0) / 1000).toFixed(0)} s):`);
  const edge = (P.half === 180 || P.half === 1825 ? ' half-life' : '') + (P.lam === 0.1 || P.lam === 8 ? ' shrink' : '') + (P.pm === -7 || P.pm === 0 ? ' new-team prior' : '') + (P.sig === 1.6 || P.sig === 4 ? ' sigma' : '');
  say(`  tuned: half-life ${P.half} d, shrink ${P.lam}, margin cap ${P.cap === 99 ? 'none' : P.cap + ' goals'}, new-team prior ${P.pm} goals, host edge ${P.hfix == null ? 'estimated in each fit (same decay as the ratings)' : 'FIXED at ' + P.hfix + ' goals'}, sigma ${P.sig} goals${edge ? ' (EDGE OF GRID:' + edge + ')' : ''}`);
  say(`  game LL (decided games, coin 0.6931): 1st half ${evalM(P, F, H1).toFixed(4)} · 2nd half (held out) ${evalM(P, F, H2).toFixed(4)}`);
  say(`  same games from the PRE-TOURNAMENT fit only: 1st half ${evalPre(P, H1).toFixed(4)} · 2nd half ${evalPre(P, H2).toFixed(4)}`);
  const acc = Ys => mean(dec(Ys).map(g => (mu(F.get(g.d), g.a, g.b, g.host) > 0) === (g.as > g.bs)));
  say(`  picks right: ${(100 * acc(H1)).toFixed(1)}% | ${(100 * acc(H2)).toFixed(1)}% · host edge now ${fit(ALL, '2026-12-26', P, new Set()).H.toFixed(2)} goals`);
  // ----- title odds at the two checkpoints -----
  const N = +(arg('--sims') || 20000), rows = [];
  const FIN = Object.fromEntries(Object.values(E).map(e => [e.Y, finish(e)]));
  for (const Y of done) {
    const e = E[Y], sh = shapeFor(E, Y);
    const Mpre = fit(ALL, e.first, P, NT[Y]), Tpre = simulate(e, Mpre, P, N, 'pre', sh);
    const Mko = fit(ALL, e.ko, P, NT[Y]), Tko = simulate(e, Mko, P, N, 'ko', sh);
    const gA = realGroup(e, 'A').map(t => t.id), gB = realGroup(e, 'B').map(t => t.id), alive = fmtOf(Y) !== 'bye' ? [...gA.slice(0, 4), ...gB.slice(0, 4)] : [...gA.slice(0, 3), ...gB.slice(0, 3)];
    const gpos = id => 1 + (gA.includes(id) ? gA.indexOf(id) : gB.indexOf(id));
    const prevB = id => FIN[Y - 1]?.get(id) || 'new';
    const top = T => [...T].sort((a, b) => b[1] - a[1])[0];
    rows.push({Y, H: Mpre.H, ch: e.champ, field: teamsOf(e), alive, gpos, prevB, p1: Tpre.get(e.champ) || 0, r1: rankIn(Tpre, e.champ), top1: top(Tpre), p2: Tko.get(e.champ) || 0, r2: rankIn(Tko, e.champ), top2: top(Tko), fmt: fmtOf(Y), host: e.host});
  }
  // baselines (leave the edition out, +0.5 smoothing, normalized over the field):
  //  pre: title share by finish at the previous WJC (1, 2, 3, 4, 5-8, 9-10, new to the top division) · also nation history (title share by nation)
  //  ko:  title share by group finish (same format era)
  const prevLL = r => { const o = rows.filter(z => z.Y !== r.Y), rate = b => { const ap = o.flatMap(z => z.field.filter(t => z.prevB(t) === b)).length, w = o.filter(z => z.prevB(z.ch) === b).length; return (w + 0.5) / (ap + 1); };
    const tot = r.field.reduce((s, t) => s + rate(r.prevB(t)), 0); return Lg(rate(r.prevB(r.ch)) / tot); };
  const natLL = r => { const o = rows.filter(z => z.Y !== r.Y), rate = t => (o.filter(z => z.ch === t).length + 0.5) / (o.filter(z => z.field.includes(t)).length + 1);
    const tot = r.field.reduce((s, t) => s + rate(t), 0); return Lg(rate(r.ch) / tot); };
  const grpLL = r => { const o = rows.filter(z => z.Y !== r.Y && (z.fmt === 'bye') === (r.fmt === 'bye')), rate = k => (o.filter(z => z.gpos(z.ch) === k).length + 0.5) / (2 * o.length + 1);
    const tot = r.alive.reduce((s, t) => s + rate(r.gpos(t)), 0); return Lg(rate(r.gpos(r.ch)) / tot); };
  say(`\nTITLE ODDS BY EDITION -- (1) pre-tournament (groups known, nothing played) | (2) after the group stage (real group order, before the quarterfinals)`);
  for (const r of rows) say(`  ${r.Y} ${nm(r.ch).padEnd(12)} host ${r.host} (edge ${r.H >= 0 ? '+' : ''}${r.H.toFixed(2)}) · prev WJC ${String(r.prevB(r.ch)).padEnd(4)} · group ${r.gpos(r.ch)} | pre ${(100 * r.p1).toFixed(1).padStart(5)}% (#${r.r1}; model #1 ${nm(r.top1[0])} ${(100 * r.top1[1]).toFixed(0)}%) | after groups ${(100 * r.p2).toFixed(1).padStart(5)}% (#${r.r2}; #1 ${nm(r.top2[0])} ${(100 * r.top2[1]).toFixed(0)}%)`);
  const verdict = [];
  say(`\nLOG-LOSS (champion's -ln p; lower = better)`);
  say(`  checkpoint            half        model   equal   prev-WJC finish   nation history   #1 won   top-3   champ avg rank   beats both?`);
  for (const [cp, pk, rk, eq, bl, bl2] of [['pre-tournament', 'p1', 'r1', r => Math.log(r.field.length), prevLL, natLL], ['after group stage', 'p2', 'r2', r => Math.log(r.alive.length), grpLL, null]]) {
    for (const [lab, Ys] of [['1st ' + H1[0] + '-' + String(H1[H1.length - 1]).slice(2), H1], ['2nd ' + H2[0] + '-' + String(H2[H2.length - 1]).slice(2), H2], ['all', done]]) {
      const rs = rows.filter(r => Ys.includes(r.Y)), ll = mean(rs.map(r => Lg(r[pk]))), e = mean(rs.map(eq)), b = mean(rs.map(bl)), b2 = bl2 ? mean(rs.map(bl2)) : null, ok = ll < e && ll < b;
      if (lab !== 'all') verdict.push(ok);
      say(`  ${cp.padEnd(20)} ${lab.padEnd(11)} ${ll.toFixed(3).padStart(6)}  ${e.toFixed(3).padStart(6)}   ${(cp.startsWith('pre') ? '' : 'grp finish ') + b.toFixed(3)}${''.padStart(cp.startsWith('pre') ? 13 : 2)}   ${b2 != null ? b2.toFixed(3) : '  -  '}          ${String(rs.filter(r => r[rk] === 1).length + '/' + rs.length).padStart(5)}   ${String(rs.filter(r => r[rk] <= 3).length).padStart(4)}    ${mean(rs.map(r => r[rk])).toFixed(2).padStart(5)}          ${lab === 'all' ? '' : ok ? '✅' : '❌'}`);
    }
  }
  say(`  (equal = 1/10 of the field pre-tournament; after the group stage 1/8 of the teams left (1/6 in the bye years 1996-97, 1999, 2003-13)); baselines leave the edition out, +0.5 smoothing, normalized over the field`);
  say(`  grp finish = title share by group finish (1st-4th) in the other editions of the same bracket family (bye years vs top-4 quarterfinal years)`);
  say(`  pre-tournament no-model bar = previous-WJC finish (1, 2, 3, 4, 5-8, relegation round, new to the top division); nation history (title share by nation, uses later editions too) shown as a 2nd bar`);
  const pre1 = rows.filter(r => r.r1 === 1).length, ko1 = rows.filter(r => r.r2 === 1).length;
  say(`  model #1 won: pre-tournament ${pre1}/${rows.length} · after groups ${ko1}/${rows.length} · champion's model rank pre: ${rows.map(r => `${String(r.Y).slice(2)}:${r.r1}`).join(' ')}`);
  say(`                                                         after groups: ${rows.map(r => `${String(r.Y).slice(2)}:${r.r2}`).join(' ')}`);
  say(`  host won ${rows.filter(r => r.ch === r.host).length}/${rows.length} · previous champion repeated ${rows.filter(r => r.prevB(r.ch) === '1').length}/${rows.length} · champions: ${Object.entries(rows.reduce((o, r) => (o[nm(r.ch)] = (o[nm(r.ch)] || 0) + 1, o), {})).sort((a, b) => b[1] - a[1]).map(([k, v]) => k + ' ' + v).join(', ')}`);
  const V = verdict.every(Boolean);
  say(`\nVERDICT: ${V ? '🟡 fair -- the model beat equal odds AND the no-model baseline in both halves at both checkpoints (pre-tournament and after the group stage)' : '❌ -- the model did not beat both baselines in both halves at both checkpoints (' + verdict.map((v, i) => ['pre 1st', 'pre 2nd', 'groups 1st', 'groups 2nd'][i] + ' ' + (v ? 'pass' : 'FAIL')).join(', ') + ')'}`);
  fs.writeFileSync(path.join(CACHE, 'params.json'), JSON.stringify(P));
  if (arg('--out')) { fs.mkdirSync(path.dirname(arg('--out')), {recursive: true}); fs.writeFileSync(arg('--out'), out.join('\n') + '\n'); console.log('\nsaved -> ' + arg('--out')); }
  process.exit(0);
}

// ---------- live board: the coming edition, pre-tournament (or after the group stage once it is over) ----------
{
  const E = await loadAll(), P = loadP(), Y = NEXT, e = E[Y];
  if (!e || !e.grp.A.length) { console.log(`${Y}: no groups on Wikipedia yet`); process.exit(0); }
  const ALL = ALLG(E).filter(g => g.d < today || g.Y < Y), started = e.games.some(g => g.d < today && g.k !== 'X');
  const groupsDone = e.ko && e.ko <= today, N = +(arg('--sims') || 50000);
  const asOf = groupsDone ? e.ko : (e.first && e.first < today ? today : (e.first || `${Y - 1}-12-26`));
  const M = fit(ALL, asOf, P, newTeams(E, Y)), sh = shapeFor(E, Y);
  // games already played before the knockouts are not re-simulated in this simple board: pre-tournament or after the group stage only
  const playedG = e.games.filter(g => /^G[AB]$/.test(g.k) && g.d < today);
  const T = simulate(e, M, P, N, groupsDone ? 'ko' : 'pre', sh, playedG);
  // (2026-12-27) every-champion checklist (FEATS, fixed cutoffs) on the group games so far; frozen at the end of the group stage (the bet checkpoint)
  const PR = new Map(rankRows(profile(E, Y, ALL, P, asOf).rows, FEATS).map(r => [r.id, tierScore(r, FEATS, FEATS.map(f => f.cut))]));
  if (arg('--export')) {   // (2026-12-14) the site's board (blueprint-dashboard build_footy shape): before the first quarterfinal = 'regular' (window open),
    // knockouts under way = 'finals' (odds frozen after the group stage), final played = 'done'
    const koPlayed = e.games.some(g => /QF|SF|^F$|^B$/.test(g.k) && g.d < today), stage = e.champ ? 'done' : koPlayed ? 'finals' : 'regular';
    const field = teamsOf(e), R = field.map(t => rt(M, t)), lo = Math.min(...R), hi = Math.max(...R);
    const gpl = e.games.filter(g => g.k !== 'X' && g.d < today);
    const out = new Set(); if (stage !== 'regular') { const adv = fmtOf(Y) === 'bye' ? 3 : 4; for (const L of ['A', 'B']) realGroup(e, L).slice(adv).forEach(t => out.add(t.id));
      for (const g of gpl) if (/QF|SF|^F$/.test(g.k)) out.add(g.as > g.bs ? g.b : g.a); }
    const teams = field.map(t => { const G = gpl.filter(g => g.a === t || g.b === t); let w = 0, l = 0, d = 0, pf = 0, pa = 0;
      for (const g of G) { const my = g.a === t ? g.as : g.bs, op = g.a === t ? g.bs : g.as; pf += my; pa += op; if (my > op) w++; else if (my < op) { if (g.ot) d++; else l++; } }
      const r = rt(M, t), pr = PR.get(t);
      return {name: nm(t), grp: e.grp.A.includes(t) ? 'A' : 'B', w, l, d, gp: G.length, pf, pa, score: pr.score, q: pr.q, vals: FEATS.map(f => `${fv(f.k, pr[f.k])} #${pr['r_' + f.k]}`),
        idx: hi > lo ? Math.round(1000 * (r - lo) / (hi - lo)) / 10 : 50, rtg: Math.round(100 * r) / 100, reg: null, p: T.get(t) || 0, pos: null, minor: null,
        alive: stage === 'regular' ? null : !out.has(t)}; });
    const gLeft = 20 - playedG.length;
    fs.writeFileSync(arg('--export'), JSON.stringify({stage, season: Y, season_label: String(Y), profile_season: Y, teams, cats: FEATS.map(f => cutTxt(f)), labels: FEATS.map(f => f.label),
      games_left: stage === 'regular' ? gLeft : 0, sims: N, sig: P.sig, hfa: null, gp_now: [Math.min(...teams.map(t => t.gp)), Math.max(...teams.map(t => t.gp))],
      pct: stage === 'regular' ? Math.round(100 * playedG.length / 20) : 100, frac: playedG.length / 20, first_final: e.ko || `${Y}-01-02`, premier: e.champ ? nm(e.champ) : null,
      host: nm(e.host), groups: {A: e.grp.A.map(nm), B: e.grp.B.map(nm)}}));
  }
  console.log(`IIHF World Junior Championship ${Y} -- title odds as of ${today} (${groupsDone ? 'after the group stage' : started ? 'TOURNAMENT UNDER WAY: groups simulated from scratch (rerun after the group stage)' : 'pre-tournament'}) · host ${nm(e.host)} (edge ${M.H.toFixed(2)} goals)`);
  console.log(`groups: A ${e.grp.A.map(nm).join(', ')} | B ${e.grp.B.map(nm).join(', ')} · model: half-life ${P.half} d, shrink ${P.lam}, cap ${P.cap}, new-team prior ${P.pm}, sigma ${P.sig} · ${N} sims`);
  const books = [['--book', 'FanDuel'], ['--book2', 'DraftKings']].map(([k, lab]) => [lab, Object.fromEntries((arg(k) || '').split(',').map(s => s.trim().match(/^(.*?):\s*([+-]?\d+)$/)).filter(Boolean).map(m => [code(m[1].trim()), +m[2]]))]);
  const dec = am => am > 0 ? 1 + am / 100 : 1 + 100 / -am, ams = am => am == null ? '—' : (am > 0 ? '+' : '') + am;
  const NEWT = newTeams(E, Y);
  console.log(`checklist (every champion 1996-2026 cleared all ${FEATS.length}; context only, not in the odds): ${FEATS.map(f => cutTxt(f)).join(' · ')}`);
  console.log(`\n  team          rating   title %   fair     ${books.map(([l]) => l.padEnd(10)).join(' ')} best     EV (best price)   checks`);
  for (const [t, p] of [...teamsOf(e).map(t => [t, T.get(t) || 0])].sort((a, b) => b[1] - a[1])) {
    const pr = books.map(([, b]) => b[t]), bestAm = pr.filter(v => v != null).sort((x, y) => dec(y) - dec(x))[0], ev = bestAm != null ? p * dec(bestAm) - 1 : null;
    console.log(`  ${(nm(t) + (NEWT.has(t) ? '*' : '')).padEnd(13)} ${(rt(M, t) >= 0 ? '+' : '') + rt(M, t).toFixed(2).padStart(5)}   ${(100 * p).toFixed(p < 0.01 ? 2 : 1).padStart(5)}%   ${fair(p).padEnd(7)}  ${pr.map(v => ams(v).padEnd(10)).join(' ')} ${ams(bestAm).padEnd(7)}  ${ev == null ? '—' : (ev >= 0 ? '+' : '') + (100 * ev).toFixed(0) + '%'}${ev != null && p > 0 ? `  (implied ${(100 / dec(bestAm)).toFixed(1)}%)` : ''}   ${PR.get(t).score}/${FEATS.length} ${PR.get(t).q.map(x => x ? '✓' : '✗').join('')}`);
  }
  if (NEWT.size) console.log(`  * new to the top division (shrunk toward the new-team prior ${P.pm})`);
  const ov = books.map(([l, b]) => [l, Object.values(b).reduce((s, am) => s + 1 / dec(am), 0)]).filter(([, s]) => s > 0);
  if (ov.length) console.log(`  book overround: ${ov.map(([l, s]) => `${l} ${(100 * s).toFixed(0)}%`).join(' · ')}`);
}
