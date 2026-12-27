# How this site's numbers get tested

Written 2026-12-27 after a day in which three model changes were shipped as "tested" and had to be reverted. These are the rules now.

## 1. A change to a board's odds, rating or tiers ships only if it passes the gate
- Fix the options **before** running anything: the current method plus at most four alternatives.
- Run both tests with `baseball-blueprint/study/gate-general.mjs` (copy in `tools/gate-general.mjs`):
  - **Games**: walk-forward game predictions (ratings fit only on earlier games). Thousands of games, so this is the strong test.
  - **Titles**: the champion's odds at fixed checkpoints, two independent simulation runs.
- PASS = the option picked **without the season being judged** beats the current method in both halves of the seasons, and the option
  picked on the first half alone beats it on the second half. "It beat the old one in both halves" on its own is NOT a pass.
- Count every board tried. One pass among many boards is expected by luck (`study/gate-family.mjs`).
- Then check the shipped engine reproduces the tested numbers, and that with the change switched off the old numbers come back exactly.
- Record: Liiga index blend PASS (kept) · AFL scoring shots PASS (shipped) · Swiss NL, AHL, NWSL blends FAIL (reverted) ·
  NFL book lines, NWSL expected goals, World Juniors rosters, A-League shots: no change.

## 2. Betting rules are judged by season, on real prices
`baseball-blueprint/study/rules-recheck.py`, `nfl-recheck.py`. One season = one result (ten bets on one team are one bet).
Always report the result without its two best seasons.

## 3. The forward test is the final word
`python tools/forward_test.py`. Rules, checkpoints and the pass mark are written at the top of that file and may not be changed.
It only counts picks that were saved, with real prices, before the playoffs started. It needs 15 decided boards before it says anything.

## 4. Every rebuild is health-checked
`python tools/check_boards.py` runs in the refresh workflow after each build and flags a broken or stale board on the run page.

## 5. Money and stakes
- Slips are logged with `python tools/slip.py` so the stake leaves the bankroll.
- **Every stake comes from `python tools/stake.py <board>:<team> ... --odds +N`** (rules in its header; evidence in
  `baseball-blueprint/study/sizing-calibration.py` and `sizing-calib-check.py`):
  1. The chance used is the board's % mixed with the books' %, never above the more confident of the two. On 18 seasons of real prices the
     mix beat the board alone and the books alone in both halves; full trust in the board was the worse choice. NFL: the books' % only.
  2. Kelly with the open slips counted, and never more than Kelly on the ticket alone.
  3. Half of that on boards tested against real prices (NBA, NHL, MLB, men's college hoops), a quarter everywhere else.
  4. $0 when there is no value on the chance used, when the board is in its playoffs, or when a team on the ticket already carries
     20% or more of the open stakes.
- `python tools/stake.py --exposure` shows what is riding on what.
