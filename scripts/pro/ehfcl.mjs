// EHF Champions League (men's handball) title engine (built 2026-12-20; DraftKings "Champions League 2026/27 Winner" futures, user: "Add it").
// Data: the season pages on English Wikipedia (API, one request at a time): every game since 2010-11 is a dated {{handballbox}}. Finished seasons are cached
// for good in %TEMP%\pro_bp_cache\ehfcl, the live one for 6 hours.
// Model: ratings from goal MARGINS in Champions League games only (capped at 15, half-life 365 d, shrink 2, last ~4 seasons) + one home edge; sigma 3.5 goals per
// game + 1.5 of rating uncertainty (fitted on the two-leg ties of 2012-18). It sees no domestic games, transfers or injuries.
// 2026-27 format (NEW, never tested): six groups of 4 (top 2 on) -> main round of two groups of 6 (A-C -> I, D-F -> II; the result against the club that came
// along counts) -> quarter-finals 1v4 2v3 across the groups, two legs -> Final Four with a draw, neutral floor.
// TEST (baseball-blueprint/study/ehfcl: bt2.mjs, bt3.mjs): 14 titles 2012-26 (2011 = run-up, 2020 knockouts cancelled). Log-loss at the start of the knockouts
// 1.993 vs equal odds 2.670 vs group-finish history 2.542; halves 2.430 | 1.556, both better -> 🟡 fair but THIN: #1 won 6 of 14 (5 of them Barcelona), champion in the
// top 3 in 8; with 2011 put back the 1st half only ties (2.540 vs 2.544); 41 of 45 settings pass it. During the groups (25-99% played) it also beat both baselines in both halves.
// CHECKLIST (2026-12-27, user: "create checklist based on past champs where there are 1 champ or 500" -- every board gets one, however few champions): the
// old single check ("rating top 4", failed the 1st half) is replaced by the every-champion rule from `node ehfcl.mjs study` + study/criteria.mjs (14 champions
// 2012-26, profile at the end of the group phase, before the first knockout leg; field = the knockout teams, avg 14.6). 5 checks, FIXED cutoffs = the loosest
// champion: goal diff/g ≥ +1.07 · goals for/g ≥ 28.85 · goals against/g ≤ 29.93 · rating ≥ +1.51 · pre-season rating top 15 of the clubs in the competition.
// All 5 cleared by avg 5.1 knockout teams a season. Honest test (nested leave-one-season-out, search + cutoffs refit without the hidden season): hidden champion
// cleared all 5 in 11/14 (1st half 6/7, 2nd 5/7; missed 2018 Montpellier, 2023 Magdeburg, 2025 Magdeburg), log-loss 2.361 vs coin flip over the field 2.670
// (halves 2.337 v 2.773 | 2.386 v 2.567, both better) -> CONTEXT ONLY: tiers, not the odds. Goals for/against are raw (scoring rose ~3/game since 2022;
// league-relative versions tested worse). Live: computed on this season's group + main-round games so far -- the 2026-27 format (groups of 4, then a main
// round) is new and the cutoffs come from the old one-group-phase formats; untested on it.
// NO KALSHI. Prices = the user's DraftKings screenshot.
//   node ehfcl.mjs [live] [--book "Barcelona:+350,..."] [--export file] [--sims N] | check | study        (BP_TODAY=YYYY-MM-DD rewinds)
import fs from 'node:fs'; import os from 'node:os'; import path from 'node:path'; import {rankRows, score as tierScore, cutLabel} from './tiers.mjs';
const rest = process.argv.slice(2), mode = rest[0] && !rest[0].startsWith('--') ? rest.shift() : 'live', arg = k => { const i = rest.indexOf(k); return i >= 0 ? rest[i + 1] : null; };
const CACHE = path.join(os.tmpdir(), 'pro_bp_cache', 'ehfcl'); fs.mkdirSync(CACHE, {recursive: true});
const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) blueprint-research-script', sleep = ms => new Promise(r => setTimeout(r, ms));
const real = new Date().toLocaleDateString('en-CA'), today = process.env.BP_TODAY || real, seasonOf = d => +d.slice(0, 4) + (+d.slice(5, 7) >= 7 ? 1 : 0);
const P = {half: 365, lam: 2, sig: 3.5, tau: 1.5}, FIRST = 2011, NSIM = +(arg('--sims') || 20000);
const mean = a => a.length ? a.reduce((x, y) => x + y, 0) / a.length : NaN, day = d => Date.parse(d + 'T12:00:00Z') / 864e5, next = d => new Date(Date.parse(d + 'T12:00:00Z') + 864e5).toISOString().slice(0, 10);

// ---------- data ----------
async function page(title, Y) {
  const f = path.join(CACHE, title.replace(/[^\w]+/g, '_') + '.txt'), live = Y >= seasonOf(real), age = fs.existsSync(f) ? (Date.now() - fs.statSync(f).mtimeMs) / 3600e3 : Infinity;
  if (age < Infinity && (!live || age < 6) && fs.statSync(f).size) return fs.readFileSync(f, 'utf8');
  const u = 'https://en.wikipedia.org/w/api.php?action=query&prop=revisions&rvprop=content&rvslots=main&redirects=1&format=json&titles=' + encodeURIComponent(title);
  for (let a = 0; a < 4; a++) { try { const r = await fetch(u, {headers: {'User-Agent': UA}, signal: AbortSignal.timeout(60e3)});
    if (r.ok) { const p = Object.values((await r.json()).query.pages)[0]; await sleep(600); if (p.missing !== undefined) return null; const t = p.revisions?.[0]?.slots?.main?.['*']; if (t) { fs.writeFileSync(f, t); return t; } } } catch {} await sleep(6000 * (a + 1)); }
  if (age < 96) { console.error(`${title}: pull failed, using the copy from ${Math.round(age)} h ago`); return fs.readFileSync(f, 'utf8'); }
  console.error(`${title}: no data from Wikipedia`); process.exit(1);   // fail loudly: the site keeps its old board
}
const MON = Object.fromEntries('january february march april may june july august september october november december'.split(' ').map((m, i) => [m, i + 1]));
const ymd = (y, m, d) => `${y}-${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
function date(s) { s = s.replace(/<[^>]+>|\[\[|\]\]/g, ''); let m = /\{\{[^|}]*date[^|}]*\|(?:df=\w+\|)?(\d{4})\|(\d+)\|(\d+)/i.exec(s); if (m) return ymd(m[1], m[2], m[3]);
  m = /(\d{1,2})\s+([A-Za-z]+)\.?\s+(\d{4})/.exec(s); if (m && MON[m[2].toLowerCase()]) return ymd(m[3], MON[m[2].toLowerCase()], m[1]); m = /([A-Za-z]+)\s+(\d{1,2}),?\s+(\d{4})/.exec(s); return m && MON[m[1].toLowerCase()] ? ymd(m[3], MON[m[1].toLowerCase()], m[2]) : null; }
// page renames and spelling variants of the same club
const AL = {'Aalborg Handbold': 'Aalborg Håndbold', 'AaB Handball': 'Aalborg Håndbold', 'F.C. Porto (handball)': 'FC Porto (handball)', 'CS Dinamo București (handball)': "CS Dinamo București (men's handball)", 'Celje Pivovarna Laško': 'RK Celje', 'RK Celje Pivovarna Laško': 'RK Celje',
  'Füchse Berlin': 'Füchse Berlin (handball)', 'Füchse Berlin Reinickendorf HBC': 'Füchse Berlin (handball)', 'HC Dinamo Minsk (handball)': 'HC Dinamo-Minsk', 'HC Motor Zaporizhia': 'HC Motor Zaporizhzhia', 'ZTR Zaporizhzhia': 'HC Motor Zaporizhzhia', 'HCM Constanta': 'HCM Constanța',
  'KIF Kolding København': 'KIF Kolding', 'KS Iskra Kielce': 'Vive Kielce', 'Vive Targi Kielce': 'Vive Kielce', 'MKB Veszprém': 'Veszprém KC', 'MKB Veszprém KC': 'Veszprém KC', 'Montpellier Agglomération Handball': 'Montpellier Handball', 'RK Cimos Koper': 'RK Koper', 'RK Gorenje Velenje': 'RK Gorenje',
  'Saint Petersburg HC': 'St. Petersburg HC', 'Sporting CP (handball)': 'Sporting Clube de Portugal (handball)'};
const NM = {'FC Barcelona Handbol': 'Barcelona', 'Veszprém KC': 'Veszprém', 'SC Magdeburg': 'Magdeburg', 'Paris Saint-Germain Handball': 'Paris Saint-Germain', 'Füchse Berlin (handball)': 'Füchse Berlin', 'Aalborg Håndbold': 'Aalborg', 'Sporting Clube de Portugal (handball)': 'Sporting CP',
  'Wisła Płock (handball)': 'Wisla Plock', 'MT Melsungen': 'MT Melsungen', 'Vive Kielce': 'Kielce', 'GOG Håndbold': 'GOG', "CS Dinamo București (men's handball)": 'Dinamo București', 'Skanderborg AGF Håndbold': 'SAH Aarhus', 'Montpellier Handball': 'Montpellier', 'HBC Nantes': 'Nantes', 'RK Partizan': 'Partizan', 'Kolstad Håndball': 'Kolstad'};
const nm = t => NM[t] || t.replace(/ \((?:men's )?handball\)$/, '');
function team(s) { s = s.replace(/<ref.*?<\/ref>|<ref[^>]*\/>|\[\[(?:File|Image):[^\]]*\]\]|'''?/gs, ''); const m = /\[\[([^\]|]+)(?:\|[^\]]+)?\]\]/.exec(s); return m ? (AL[m[1].trim()] || m[1].trim()) : null; }
function boxes(t) { t = t.replace(/\r/g, '');
  const heads = [...t.matchAll(/\n(=+[^=\n]+=+) *(?=\n)/g)].map(m => [m.index, m[1].replace(/=/g, '').trim()]), out = [];
  for (const m of t.matchAll(/\{\{\s*handball ?box[^|]*\|/gi)) { let d = 0, j = m.index, sq = 0, cur = ''; const parts = [];
    while (j < t.length) { const c = t.slice(j, j + 2); if (c === '{{') { d++; if (d > 1) cur += c; j += 2; continue; } if (c === '}}') { d--; if (!d) break; cur += c; j += 2; continue; } if (c === '[[') { sq++; cur += c; j += 2; continue; } if (c === ']]') { sq--; cur += c; j += 2; continue; }
      if (t[j] === '|' && d === 1 && sq <= 0) { parts.push(cur); cur = ''; } else cur += t[j]; j++; }
    parts.push(cur); const F = {}; for (const p of parts.slice(1)) { const i = p.indexOf('='); if (i > 0) F[p.slice(0, i).trim().toLowerCase()] = p.slice(i + 1).trim(); }
    out.push({F, sec: heads.filter(h => h[0] < m.index).map(h => h[1]).slice(-3)}); }
  return out; }
const SEAS = {}, HIST = new URL('./ehfcl-history.json', import.meta.url);   // finished seasons 2010-11 .. 2025-26, shipped with the engine (they never change); `node ehfcl.mjs dump` rebuilds it
const OLD = mode !== 'dump' && fs.existsSync(HIST) ? JSON.parse(fs.readFileSync(HIST, 'utf8')) : {};
async function season(Y) {
  if (SEAS[Y]) return SEAS[Y]; if (OLD[Y]) return SEAS[Y] = OLD[Y].map(([d, h, a, hs, as, kind, L]) => ({Y, d, h, a, hs, as, fin: hs != null && !!h && !!a, kind, L})); const b = `${Y - 1}–${String(Y).slice(2)} EHF Champions League`, G = [], main = await page(b, Y); if (!main) return SEAS[Y] = [];
  for (const [sub, ph] of [['', 'main'], ['group stage', 'group'], ['main round', 'mr'], ['knockout stage', 'ko']]) {
    if (!sub && Y !== 2011) continue; if (sub && Y === 2011) continue; if (ph === 'mr' && Y < 2027) continue;
    const t = sub ? await page(b + ' ' + sub, Y) : main; if (!t) continue;
    for (const {F, sec} of boxes(t)) { const L = sec.at(-1) || ''; if (ph === 'main' && (/Qualif|Wild/.test(sec.join(' ')) || /^Group \d/.test(L))) continue;
      const h = team(F.team1 || ''), a = team(F.team2 || ''), sc = /(\d{1,2})\s*[–\-:]\s*(\d{1,2})/.exec((F.score || '').replace(/<[^>]+>/g, '')), grp = /^Group/.test(L) && ph !== 'ko';
      G.push({Y, d: date(F.date || ''), h, a, hs: sc ? +sc[1] : null, as: sc ? +sc[2] : null, fin: !!sc && !!h && !!a, L, sec, kind: grp ? (ph === 'mr' ? 'mr' : 'grp') : /^(Semifinals|Third|Final)/.test(L) ? 'f4' : /Group/.test(L) ? 'grp' : 'leg'}); } }
  return SEAS[Y] = G; }
const rewind = G => G.map(g => g.d && g.d <= today ? g : {...g, fin: false, hs: null, as: null});

// ---------- ratings ----------
let sd = 12345; const rnd = () => { sd ^= sd << 13; sd ^= sd >>> 17; sd ^= sd << 5; return (sd >>> 0) / 4294967296; }, randn = () => Math.sqrt(-2 * Math.log(rnd() || 1e-9)) * Math.cos(2 * Math.PI * rnd());
const erf = x => { const t = 1 / (1 + 0.3275911 * Math.abs(x)), y = 1 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * Math.exp(-x * x); return x >= 0 ? y : -y; }, Phi = x => 0.5 * (1 + erf(x / Math.SQRT2));
function fit(ALL, asOf) { const t0 = day(asOf), G = ALL.filter(g => g.fin && g.d && g.d < asOf && t0 - day(g.d) < 1500), w = G.map(g => 0.5 ** ((t0 - day(g.d)) / P.half)), m = G.map(g => Math.max(-15, Math.min(15, g.hs - g.as))), hf = G.map(g => g.kind === 'f4' ? 0 : 1), idx = new Map(), r = new Map();
  G.forEach((g, i) => { for (const t of [g.h, g.a]) { if (!idx.has(t)) { idx.set(t, []); r.set(t, 0); } idx.get(t).push(i); } }); let H = 2.5;
  for (let it = 0; it < 30; it++) { for (const [t, I] of idx) { let den = P.lam, n = 0; for (const i of I) { const g = G[i], s = g.h === t ? 1 : -1; den += w[i]; n += w[i] * (s * (m[i] - H * hf[i]) + r.get(g.h === t ? g.a : g.h)); } r.set(t, n / den); }
    let a = 0, b = 0; G.forEach((g, i) => { if (hf[i]) { a += w[i] * (m[i] - r.get(g.h) + r.get(g.a)); b += w[i]; } }); H = b ? a / b : 1.3; }
  return {r, H}; }
const R = (M, t) => M.r.get(t) ?? -3;   // a club with no Champions League games in four years = below average

// ---------- tables + simulation (2026-27 format) ----------
const add = (x, f, a) => { x.gp++; x.pf += f; x.pa += a; if (f > a) { x.w++; x.p += 2; } else if (f === a) { x.d++; x.p++; } else x.l++; };
const blank = (id, L) => ({id, L, gp: 0, w: 0, d: 0, l: 0, pf: 0, pa: 0, p: 0}), gd = t => t.pf - t.pa;
// points, then points and goal difference among the level clubs, then goal difference (the official order)
function order(rows, games) { const by = rows.slice().sort((a, b) => b.p - a.p || gd(b) - gd(a)), out = [];
  for (let i = 0; i < by.length;) { let j = i; while (j < by.length && by[j].p === by[i].p) j++; const tie = by.slice(i, j); if (tie.length > 1) { const S = new Map(tie.map(t => [t.id, blank(t.id)])); for (const g of games) if (g.fin && S.has(g.h) && S.has(g.a)) { add(S.get(g.h), g.hs, g.as); add(S.get(g.a), g.as, g.hs); }
      tie.sort((a, b) => S.get(b.id).p - S.get(a.id).p || gd(S.get(b.id)) - gd(S.get(a.id)) || gd(b) - gd(a)); } out.push(...tie); i = j; } return out; }
const two = (M, a, b) => 2 * (R(M, a) - R(M, b)) + Math.sqrt(2 * P.sig ** 2 + 4 * P.tau ** 2) * randn() > 0 ? a : b, one = (M, a, b) => rnd() < Phi((R(M, a) - R(M, b)) / Math.sqrt(P.sig ** 2 + P.tau ** 2)) ? a : b;
function knock(M, I, II) { const s = [two(M, I[0], II[3]), two(M, II[0], I[3]), two(M, I[1], II[2]), two(M, II[1], I[2])]; for (let i = 3; i > 0; i--) { const j = Math.floor(rnd() * (i + 1)); [s[i], s[j]] = [s[j], s[i]]; } return one(M, one(M, s[0], s[1]), one(M, s[2], s[3])); }
function tables(G, kind, carry) { const T = {}; const gs = G.filter(g => g.kind === kind && g.h && g.a); for (const g of gs) for (const t of [g.h, g.a]) (T[g.L] ||= {})[t] ||= blank(t, g.L);
  const use = [...(carry || []), ...gs].filter(g => g.fin); for (const L in T) for (const g of use) if (T[L][g.h] && T[L][g.a]) { add(T[L][g.h], g.hs, g.as); add(T[L][g.a], g.as, g.hs); } return {T, use, left: gs.filter(g => !g.fin)}; }
function simulate(M, G, N) {
  const grp = tables(G, 'grp'), mr = tables(G, 'mr', G.filter(g => g.kind === 'grp')), C = {}, Q = {}, gsDone = !grp.left.length && Object.keys(mr.T).length === 2;
  const play = (B, g, v) => { const d = Math.round(R(M, g.h) - R(M, g.a) + M.H + v(g.h) - v(g.a) + P.sig * randn()), x = B[g.h], y = B[g.a]; add(x, 30 + d, 30); add(y, 30, 30 + d); };
  const cp = T => Object.fromEntries(Object.entries(T).map(([L, r]) => [L, Object.fromEntries(Object.entries(r).map(([k, t]) => [k, {...t}]))])), rank = r => Object.values(r).sort((a, b) => b.p - a.p || gd(b) - gd(a)).map(t => t.id);
  for (let n = 0; n < N; n++) { const dv = {}, v = t => dv[t] ??= P.tau * randn(); let I, II;
    if (gsDone) { const B = cp(mr.T); for (const g of mr.left) play(B[g.L], g, v); const Ls = Object.keys(B).sort(); [I, II] = Ls.map(L => rank(B[L])); }
    else {   // groups still on: finish them with the real fixtures, then build the main round (each club meets the four from the other two groups home + away)
      const B = cp(grp.T), res = {}; for (const g of grp.use) (res[[g.h, g.a].sort().join('|')] ||= []).push([g.h, g.hs - g.as]);
      for (const g of grp.left) { const b0 = gd(B[g.L][g.h]); play(B[g.L], g, v); (res[[g.h, g.a].sort().join('|')] ||= []).push([g.h, gd(B[g.L][g.h]) - b0]); }
      const top = Object.keys(B).sort().map(L => rank(B[L]).slice(0, 2)); [I, II] = [top.slice(0, 3), top.slice(3, 6)].map(gs => { const T = Object.fromEntries(gs.flat().map(t => [t, blank(t)]));
        for (const [a, b] of gs) for (const [h, d] of res[[a, b].sort().join('|')] || []) { const o = h === a ? b : a; add(T[h], 30 + d, 30); add(T[o], 30, 30 + d); }
        for (const x of gs) for (const y of gs) if (x !== y) for (const h of x) for (const a of y) play(T, {h, a}, v); return rank(T); }); }
    for (const t of [...I.slice(0, 4), ...II.slice(0, 4)]) Q[t] = (Q[t] || 0) + 1; const c = knock(M, I, II); C[c] = (C[c] || 0) + 1; }
  for (const k in C) C[k] /= N; for (const k in Q) Q[k] /= N; return {C, Q, gsDone, grp, mr}; }
const champOf = G => { const f = G.find(g => g.L === 'Final' && g.kind === 'f4'); return f?.fin && f.hs !== f.as ? (f.hs > f.as ? f.h : f.a) : null; };

// ---------- run ----------
let Y = seasonOf(today); const ALL = []; for (let y = FIRST; y <= Y; y++) ALL.push(...await season(y));
if (mode === 'dump') { const o = {}; for (let y = FIRST; y < seasonOf(real); y++) o[y] = SEAS[y].map(g => [g.d, g.h, g.a, g.hs, g.as, g.kind, g.L]); fs.writeFileSync(HIST, JSON.stringify(o)); console.log('wrote', Object.entries(o).map(([y, g]) => y + ':' + g.length).join(' ')); process.exit(0); }
if (mode === 'check') { for (let y = FIRST; y <= Y; y++) { const G = SEAS[y] || [], c = k => G.filter(g => g.kind === k).length; console.log(`${y}: ${G.length} games (groups ${c('grp')}, main round ${c('mr')}, legs ${c('leg')}, final four ${c('f4')}) · played ${G.filter(g => g.fin).length} · undated ${G.filter(g => g.fin && !g.d).length} · champion ${champOf(G) ? nm(champOf(G)) : '—'}`); } process.exit(0); }
// ---------- every-champion profile (2026-12-27) ----------
// each club's record in this season's group-phase games (groups + main round), its group position, its rating at that point and its pre-season rating
const CANDS = [{k: 'ppg', dir: 1, label: 'Points %', value: true, rank: false}, {k: 'mgn', dir: 1, label: 'Goal diff/game', value: true, rank: false, dec: 2},
  {k: 'gfpg', dir: 1, label: 'Goals for/game', value: true, rank: false, dec: 2}, {k: 'gapg', dir: -1, label: 'Goals against/game', value: true, rank: false, dec: 2},
  {k: 'pos', dir: -1, label: 'Group position', value: true, rank: false, dec: 0}, {k: 'rtg', dir: 1, label: 'Rating', value: true, dec: 2}, {k: 'pre', dir: 1, label: 'Pre-season rating', value: true, dec: 2}];
function profile(pool, M, M0, posOf) { const rec = {}; for (const g of pool.filter(g => g.fin)) { add(rec[g.h] ||= blank(g.h), g.hs, g.as); add(rec[g.a] ||= blank(g.a), g.as, g.hs); }
  return Object.values(rec).map(r => ({id: r.id, gp: r.gp, ppg: r.p / (2 * r.gp), mgn: gd(r) / r.gp, gfpg: r.pf / r.gp, gapg: r.pa / r.gp, pos: posOf[r.id] ?? null, rtg: R(M, r.id), pre: R(M0, r.id)})); }
const FEATS = [{k: 'mgn', dir: 1, kind: 'value', label: 'Goal diff/g', cut: 1.07}, {k: 'gfpg', dir: 1, kind: 'value', label: 'Goals for/g', cut: 28.85},
  {k: 'gapg', dir: -1, kind: 'value', label: 'Goals against/g', cut: 29.93}, {k: 'rtg', dir: 1, kind: 'value', label: 'Rating', cut: 1.51}, {k: 'pre', dir: 1, kind: 'rank', label: 'Pre-season rating', cut: 15}];
const sgn = v => (v >= 0 ? '+' : '') + (+v).toFixed(2), fv = (k, v) => k === 'mgn' || k === 'rtg' || k === 'pre' ? sgn(v) : (+v).toFixed(2);
const firstGame = G => G.filter(g => (g.kind === 'grp' || g.kind === 'mr') && g.d).map(g => g.d).sort()[0];
if (mode === 'study') {   // past seasons at the bet checkpoint (group phase over, before the first knockout leg) -> study/data/ehfcl.json for study/criteria.mjs
  const o = {sport: 'ehfcl', label: 'EHF Champions League title', when: 'end of the group phase (before the first knockout tie)', fieldLabel: 'the knockout teams (play-offs, last 16 / quarter-finals)', universeLabel: 'every group-phase club that season', cands: CANDS, seasons: []};
  for (let y = 2012; y < seasonOf(real); y++) { if (y === 2020) continue;   // 2020: knockouts cancelled (COVID), Final Four seeded by ranking
    const G = SEAS[y], ch = champOf(G), first = G.filter(g => g.kind === 'leg' && g.d).map(g => g.d).sort()[0]; if (!ch || !first) continue;
    const pool = G.filter(g => g.kind === 'grp'), M = fit(ALL.filter(g => g.Y <= y), first), M0 = fit(ALL.filter(g => g.Y <= y), firstGame(G)), tb = tables(G, 'grp'), posOf = {};
    for (const L in tb.T) order(Object.values(tb.T[L]), tb.use).forEach((t, i) => posOf[t.id] = i + 1);
    const field = [...new Set(G.filter(g => (g.kind === 'leg' || g.kind === 'f4') && g.h && g.a).flatMap(g => [g.h, g.a]))];
    o.seasons.push({Y: y, champ: ch, champName: nm(ch), field, rows: profile(pool, M, M0, posOf).map(r => ({...r, name: nm(r.id)}))}); }
  fs.writeFileSync('C:/Users/User/baseball-blueprint/study/data/ehfcl.json', JSON.stringify(o));
  console.log(`dumped ${o.seasons.length} seasons · ` + o.seasons.map(s => { const c = s.rows.find(r => r.id === s.champ); return `${s.Y} ${s.champName} (#${c.pos}, ${(100 * c.ppg).toFixed(0)}%, rtg ${c.rtg.toFixed(1)}, field ${s.field.length}/${s.rows.length})`; }).join(', ')); process.exit(0); }
if (!(SEAS[Y] || []).some(g => g.kind === 'grp')) Y--;
if (Y < 2027) { console.error(`${Y}: only the 2026-27 format is simulated`); process.exit(1); }
const G = rewind(SEAS[Y]), pool = G.filter(g => g.kind === 'grp' || g.kind === 'mr'), koG = G.filter(g => g.kind === 'leg' || g.kind === 'f4'), koFirst = SEAS[Y].filter(g => g.kind === 'leg' && g.d).map(g => g.d).sort()[0] || `${Y}-03-24`;
const ch = champOf(G), started = koG.some(g => g.fin), stage = ch ? 'done' : started ? 'finals' : pool.some(g => g.fin) ? 'regular' : 'preseason', asOf = started ? koFirst : next(today);
const M = fit([...ALL.filter(g => g.Y < Y), ...G], asOf), T = simulate(M, G, NSIM), tb = T.gsDone ? T.mr : T.grp, played = pool.filter(g => g.fin).length;
const nMain = Math.max(48, pool.filter(g => g.kind === 'mr').length), total = pool.filter(g => g.kind === 'grp').length + nMain, poolsDone = T.gsDone && !T.mr.left.length;
const out = new Set(); if (started) { const by = {}; for (const g of koG.filter(g => g.kind === 'leg' && g.fin)) (by[[g.h, g.a].sort().join('|')] ||= []).push(g); for (const t of Object.values(by)) if (t.length === 2) { const a = t[0].h, x = t.reduce((s, g) => s + (g.h === a ? g.hs - g.as : g.as - g.hs), 0); const sf = koG.filter(g => g.kind === 'f4' && g.h).flatMap(g => [g.h, g.a]); out.add(x ? (x > 0 ? t[0].a : a) : sf.includes(a) ? t[0].a : a); }
  for (const g of koG.filter(g => g.kind === 'f4' && g.fin && !/^Third/.test(g.L))) out.add(g.hs > g.as ? g.a : g.h); }
const rows = []; for (const L of Object.keys(tb.T).sort()) order(Object.values(tb.T[L]), tb.use).forEach((t, i) => rows.push({...t, pos: i + 1, L}));
if (started) for (const t of rows) if (!(T.Q[t.id] > 0.5)) out.add(t.id);   // not among the eight
const rec = {}; for (const g of pool.filter(g => g.fin)) { add(rec[g.h] ||= blank(g.h), g.hs, g.as); add(rec[g.a] ||= blank(g.a), g.as, g.hs); }
const rt = rows.map(t => R(M, t.id)), lo = Math.min(...rt), hi = Math.max(...rt), rk = t => 1 + rows.filter(u => R(M, u.id) > R(M, t) + 1e-9).length, fair = p => p < .0005 ? '—' : p >= .5 ? '-' + Math.round(100 * p / (1 - p)) : '+' + Math.round(100 * (1 - p) / p);
rows.sort((a, b) => (T.C[b.id] || 0) - (T.C[a.id] || 0) || R(M, b.id) - R(M, a.id));
// checklist (see the top): every club that has played this season's group phase, ranked among themselves (the pre-season-rating rank needs the whole field)
const M0 = fit(ALL.filter(g => g.Y < Y), firstGame(SEAS[Y]) || `${Y - 1}-09-01`), PRO = new Map(rankRows(profile(pool, M, M0, Object.fromEntries(rows.map(t => [t.id, t.pos]))), FEATS).map(r => [r.id, tierScore(r, FEATS, FEATS.map(f => f.cut))]));
const chk = id => { const r = PRO.get(id); return r ? {score: r.score, q: r.q, vals: FEATS.map(f => fv(f.k, r[f.k]) + (f.kind === 'rank' ? ` #${r['r_' + f.k]}` : ''))} : {score: 0, q: FEATS.map(() => false), vals: FEATS.map(() => '—')}; };
console.log(`EHF Champions League odds -- ${Y - 1}-${String(Y).slice(2)}, through ${today} · ${played}/${total} group + main-round games · stage ${stage}${ch ? ' · CHAMPION ' + nm(ch) : ''} · home edge ${M.H.toFixed(2)}`);
for (const t of rows) { const p = T.C[t.id] || 0, r = rec[t.id]; console.log(`  ${nm(t.id).padEnd(22)} ${t.L.padEnd(9)} #${t.pos} ${String(t.p).padStart(2)} pts | ${r ? `${r.w}-${r.l}-${r.d} ${gd(r) >= 0 ? '+' : ''}${gd(r)}` : '0-0'} | rating ${R(M, t.id).toFixed(2)} | QF ${(100 * (T.Q[t.id] || 0)).toFixed(0)}% | title ${(100 * p).toFixed(1)}% (${fair(p)})${started ? (out.has(t.id) ? ' out' : ' ◀') : ''} | ${chk(t.id).score}/${FEATS.length} ${chk(t.id).q.map(x => x ? '✓' : '✗').join('')}`); }
console.log(`  checklist (every champion 2012-26 cleared all ${FEATS.length}; context only): ${FEATS.map(f => cutLabel(f, f.cut, v => fv(f.k, v))).join(' · ')}`);
if (arg('--book')) for (const x of arg('--book').split(',')) { const m = /^(.*?):([+-]?\d+)$/.exec(x.trim()); const t = m && rows.find(r => nm(r.id) === m[1]); if (t) { const a = +m[2], dec = a > 0 ? 1 + a / 100 : 1 + 100 / -a, ev = (T.C[t.id] || 0) * dec - 1; console.log(`  ${m[1]} ${m[2]} EV ${Math.round(100 * ev)}%`); } }
if (arg('--export')) fs.writeFileSync(arg('--export'), JSON.stringify({stage, season: Y - 1, season_label: `${Y - 1}-${String(Y).slice(2)}`, profile_season: Y - 1, cats: FEATS.map(f => cutLabel(f, f.cut, v => fv(f.k, v))), labels: FEATS.map(f => f.label), games_left: started ? 0 : total - played, sims: NSIM, sig: P.sig, hfa: null,
  pools_done: poolsDone, pools_end: SEAS[Y].filter(g => g.kind === 'mr' && g.d).map(g => g.d).sort().at(-1) || null, gp_now: [Math.min(...rows.map(t => rec[t.id]?.gp || 0)), Math.max(...rows.map(t => rec[t.id]?.gp || 0))], pct: started ? 100 : Math.round(100 * played / total), frac: played / total, first_final: koFirst, premier: ch ? nm(ch) : null,
  teams: rows.map(t => { const r = rec[t.id] || blank(t.id), x = R(M, t.id), k = rk(t.id); return {name: nm(t.id), pool: t.L.replace('Group ', ''), pos: t.pos, w: r.w, l: r.l, d: r.d, gp: r.gp, pf: r.pf, pa: r.pa, pts: t.p, ...chk(t.id), idx: hi > lo ? +(100 * (x - lo) / (hi - lo)).toFixed(1) : 50, rtg: +x.toFixed(2), reg: null, p: T.C[t.id] || 0, minor: null, alive: !started ? null : ch ? t.id === ch : !out.has(t.id)}; })}));
