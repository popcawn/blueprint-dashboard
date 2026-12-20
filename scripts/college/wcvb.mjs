// Women's college volleyball (D1) adapter -- NCAA.com's scoreboard: data.ncaa.com daily files through 2024 (it stopped
// posting scores in 2025), the ncaa-api mirror of the live NCAA.com scoreboard from 2025 on. Score = sets won.
// NCAA-tournament matches carry a bracketRound ("First Round" ... "Championship"); the feed also carries a few Division II
// tournament matches, which are dropped (any match with a team that has < 8 regular-season matches).
import {ncaaDay, henryDay, pool, dayList, tourney as baseTourney} from './lib.mjs';

export const sport = 'wcvb', label = "Women's college volleyball", cmd = 'volleyball-blueprint';
export const seasons = [2012, 2013, 2014, 2015, 2016, 2017, 2018, 2019, 2021, 2022, 2023, 2024, 2025];   // 2020 = spring-2021 COVID season, skipped
export const currentSeason = today => { const [y, m] = today.split('-').map(Number); return m >= 6 ? y : y - 1; };
export const asOfFor = (Y, mmdd) => `${Y}-${mmdd}`;
export const cfg = {cap: 3, topN: 50, minFrac: 0.4};
export const dec = 2;
// every-champion rule (2026-11-06 search, 13 champions 2012-25): each cutoff = the loosest champion's value, so every past champion clears all 5
export let crit = [{f: 'adjO', kind: 'rank'}, {f: 'adjD', kind: 'rank'}, {f: 'off', kind: 'rank'}, {f: 'rpi', kind: 'rank'}, {f: 'wpTop', kind: 'rank'}];
export const cover = 1;
export let W = {srs: 30, adjD: 20, adjO: 20, rpi: 15, wpTop: 15};
export const alias = {'northern iowa': 'uni'};   // Kalshi name -> NCAA.com short name (both normalised)
export const isFinal = g => /^championship$/i.test(g.round);

export async function load(Y, today) {
  const to = `${Y}-12-23` < today ? `${Y}-12-23` : today;
  const rows = [];
  if (Y >= 2025) await pool(dayList(`${Y}-08-20`, to), 3, async d => { rows.push(...await henryDay(sport, 'volleyball-women', d, today)); });
  else await pool(dayList(`${Y}-08-20`, to), 10, async d => { rows.push(...await ncaaDay(sport, 'volleyball-women', d, today)); });
  const key = r => r.id || `${r.d}|${r.a}|${r.b}|${r.as}|${r.bs}`;   // pre-2014 rows have no gameID
  const seen = new Set(), games = rows.filter(r => !seen.has(key(r)) && seen.add(key(r))).sort((x, y) => x.d.localeCompare(y.d));
  const names = new Map();
  for (const g of games) { names.set(g.a, g.an); names.set(g.b, g.bn); }
  return {Y, games, names};
}
export function tourney(S) {
  const cnt = new Map();
  for (const g of S.games) if (!g.round) for (const t of [g.a, g.b]) cnt.set(t, (cnt.get(t) || 0) + 1);
  S.games = S.games.filter(g => !g.round || ((cnt.get(g.a) || 0) >= 8 && (cnt.get(g.b) || 0) >= 8));
  return baseTourney(S, isFinal);
}
