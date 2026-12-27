// ONE JUDGE for any proposed change to a board (2026-12-27, user: "yes test all"). node gate-general.mjs <name> [fake seasons]
// Reads results/gate2/<name>.1.json (+ .2.json = a second, independent simulation run if there is one). Seasons must be in time order.
//   TITLE records: {Y, cp, ch, opts: {current: [[team, p], ...], <option>: [[team, p], ...]}}   one per season x checkpoint
//   GAME  records: {Y, n, ll: {current: x, <option>: y}}   one per season: n games, mean -ln(p given to what happened), ratings fit on EARLIER games only
// "current" = exactly what the site does today, and is itself an option (so "change nothing" can win).
// A  nested : for each season pick the option on the OTHER seasons, score the hidden one -> must beat current in BOTH halves
// B  forward: pick on the 1st half only -> must beat current on the 2nd half
// PASS = A and B. Titles also get: how often pure luck passes (champions drawn from the current odds) and a luck p-value for the gain.
// Games get a 90% range for the gain, resampling whole seasons.
import fs from 'node:fs';
const nm = process.argv[2], NS = +(process.argv[3] || 2000), DIR = (process.env.GATE_DIR || 'C:/Users/User/baseball-blueprint/study/results/gate2').replace(/[\\/]*$/, '/');
const LL = p => -Math.log(Math.max(p || 0, 1e-4)), mean = a => a.reduce((x, y) => x + y, 0) / a.length, x3 = v => v.toFixed(3);
let sd = 20261227; const rnd = () => { sd ^= sd << 13; sd ^= sd >>> 17; sd ^= sd << 5; return (sd >>> 0) / 4294967296; };
function prep(f) {
  const R = JSON.parse(fs.readFileSync(f, 'utf8')), game = R[0].ll != null, names = ['current', ...Object.keys(game ? R[0].ll : R[0].opts).filter(n => n !== 'current')];
  for (const r of R) for (const n of names) if ((game ? r.ll : r.opts)[n] == null) throw new Error(`${f}: season ${r.Y} has no option "${n}"`);
  if (game) return {game, names, S: R.map(r => ({Y: String(r.Y), n: r.n, T: Float64Array.from(names, n => r.ll[n])}))};
  const Ys = [...new Set(R.map(r => String(r.Y)))], warn = new Set();
  const S = Ys.map(Y => { const rs = R.filter(r => String(r.Y) === Y), maps = rs.map(r => names.map(n => new Map(r.opts[n])));
    rs.forEach((r, i) => names.forEach((n, k) => { const s = [...maps[i][k].values()].reduce((a, b) => a + b, 0); if (Math.abs(s - 1) > 0.03) warn.add(`${n} sums to ${s.toFixed(2)} in ${Y} ${r.cp}`); }));
    const ids = [...new Set(maps.flatMap(m => m.flatMap(q => [...q.keys()])))], ch = ids.indexOf(rs[0].ch); if (ch < 0) throw new Error(`${f}: ${Y} champion ${rs[0].ch} is not among the teams`);
    const L = ids.map(id => Float64Array.from(names, (_, k) => mean(maps.map(m => LL(m[k].get(id)))))), cdf = k => { const w = ids.map(id => maps.at(-1)[k].get(id) || 0), z = w.reduce((a, b) => a + b, 0); let acc = 0; return w.map(v => (acc += v / z)); };
    return {Y, n: 1, L, ch, T: L[ch], cdfs: names.map((_, k) => cdf(k))}; });
  if (warn.size) console.log('  WARNING odds do not sum to 1: ' + [...warn].slice(0, 4).join(' · '));
  return {game, names, S};
}
function gate(T, W) {   // T[i] = losses per option in season i, W[i] = weight (games); nested + forward
  const n = T.length, K = T[0].length, h = Math.ceil(n / 2), all = [...Array(n).keys()], H1 = all.slice(0, h), H2 = all.slice(h), tot = new Float64Array(K);
  T.forEach((t, i) => { for (let k = 0; k < K; k++) tot[k] += W[i] * t[k]; });
  const on = (k, I) => I.reduce((a, i) => a + W[i] * T[i][k], 0) / I.reduce((a, i) => a + W[i], 0);
  const pk = all.map(i => { let b = 0; for (let k = 1; k < K; k++) if (tot[k] - W[i] * T[i][k] < tot[b] - W[i] * T[i][b] - 1e-12) b = k; return b; });
  const nest = I => I.reduce((a, i) => a + W[i] * T[i][pk[i]], 0) / I.reduce((a, i) => a + W[i], 0);
  let f = 0; for (let k = 1; k < K; k++) if (on(k, H1) < on(f, H1) - 1e-12) f = k; let full = 0; for (let k = 1; k < K; k++) if (tot[k] < tot[full]) full = k;
  const A = nest(H1) < on(0, H1) && nest(H2) < on(0, H2), B = f > 0 && on(f, H2) < on(0, H2);
  return {pass: A && B, A, B, gain: on(0, all) - nest(all), a: [nest(H1), on(0, H1), nest(H2), on(0, H2)], f, b: [on(f, H2), on(0, H2)], full, pk, on, all, H1, H2, wins: all.filter(i => T[i][pk[i]] < T[i][0] - 1e-12).length};
}
const files = [1, 2].map(i => DIR + nm + '.' + i + '.json').filter(f => fs.existsSync(f)); if (!files.length) throw new Error('no ' + DIR + nm + '.1.json');
const runs = files.map(prep), {game, names, S} = runs[0], G = runs.map(r => gate(r.S.map(s => s.T), r.S.map(s => s.n))), g = G[0], n = S.length;
console.log(`\n=== ${nm}: ${G.map(q => q.pass ? 'PASS' : 'FAIL').join(' / ')} === ${game ? 'GAMES' : 'TITLES'}, ${n} seasons${game ? ', ' + S.reduce((a, s) => a + s.n, 0) + ' games' : ''}, ${names.length} options incl. current, ${files.length} run(s)`);
console.log(`  A nested : ${x3(g.a[0])} v current ${x3(g.a[1])} | ${x3(g.a[2])} v ${x3(g.a[3])}  ${g.A ? 'ok' : 'FAIL'} · gain ${G.map(q => q.gain.toFixed(4)).join(' / ')} · better in ${g.wins}/${n} seasons · picked ${JSON.stringify(Object.fromEntries(names.map((nm2, k) => [nm2, g.pk.filter(v => v === k).length]).filter(v => v[1])))}`);
console.log(`  B forward: 1st half picks "${names[g.f]}" -> 2nd half ${x3(g.b[0])} v ${x3(g.b[1])}  ${g.B ? 'ok' : 'FAIL'} · best on all seasons: "${names[g.full]}"`);
for (const [k, nm2] of names.entries()) console.log(`    ${nm2.padEnd(26)} ${x3(g.on(k, g.all))}  (${x3(g.on(k, g.H1))} | ${x3(g.on(k, g.H2))})  better than current in ${S.filter(s => s.T[k] < s.T[0] - 1e-12).length}/${n} seasons`);
if (game) { const d = k => { const m = []; for (let b = 0; b < 5000; b++) { let a = 0, w = 0; for (let j = 0; j < n; j++) { const i = Math.floor(rnd() * n), s = S[i], kk = k < 0 ? g.pk[i] : k; a += s.n * (s.T[0] - s.T[kk]); w += s.n; } m.push(a / w); } m.sort((p, q) => p - q); return `${m[250].toFixed(4)} to ${m[4750].toFixed(4)}, chance it is not real ${(m.filter(v => v <= 0).length / 5000).toFixed(3)}`; };
  console.log(`  luck check (whole seasons resampled): nested gain 90% range ${d(-1)} · "${names[g.full]}" ${d(g.full)}`); }
else { const draw = (s, k) => { const u = rnd(), i = s.cdfs[k].findIndex(c => c >= u); return i < 0 ? s.cdfs[k].length - 1 : i; }, sim = k => { let pass = 0, ge = 0; for (let b = 0; b < NS; b++) { const q = gate(S.map(s => s.L[draw(s, k)]), S.map(() => 1)); if (q.pass) pass++; if (q.gain >= g.gain) ge++; } return [100 * pass / NS, (ge + 1) / (NS + 1)]; };
  const z = sim(0), pw = sim(g.full || 1); console.log(`  luck check: if the current odds were exactly right, this test would still say PASS ${z[0].toFixed(1)}% of the time; chance of a gain this big by luck p=${z[1].toFixed(3)} · if "${names[g.full || 1]}" were exactly right it would PASS ${pw[0].toFixed(0)}% of the time`); }
