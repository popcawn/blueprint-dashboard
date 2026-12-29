"""STAKE CALCULATOR: how much to put on a futures ticket, given what the boards say and the slips already open.
   python tools/stake.py liiga:SaiPa swissnl:"EV Zug" --odds +8300        a ticket (one or more legs) at its American odds
   python tools/stake.py --exposure                                        what is riding on what right now

HOW IT SIZES (written 2026-12-27, user: "pull bet sizing up to A"; evidence in baseball-blueprint/study/sizing-calibration.py):
 1. Chance used = the BOARD's own %, on every board (2026-12-29, user: "stop the cautious mixed with odds"; same trust as the site's Blends panel).
    Until then it was board x books, capped (NFL = books only). That mix named champions better on 18 seasons of real prices (sizing-calibration.py),
    so these stakes run bigger than the tested version; it is the user's call. The books' price only sets the payout.
 2. Kelly on the WHOLE portfolio: 40,000 simulated seasons of every board with an open slip; the stake maximizes the expected log of
    cash + payouts, so a ticket that only pays in seasons your open slips already cash gets a smaller stake.
 3. Half of that for boards tested against real prices (nba, nhl, mlb, cbb); a QUARTER if any leg is on a board that never has been.
 4. Never more than Kelly on the ticket by itself: payouts that are only hoped for don't make the bankroll bigger.
 5. No value on the board's chance -> $0. Never inside the playoffs (a closed board -> $0).
 6. Spread: no new money on a team that already carries 20% or more of the open stakes.
 A warning (not a block) when the money already riding is more than the cash left."""
import json, os, sys, math, random, datetime
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); D = lambda *p: os.path.join(ROOT, "data", *p)
TESTED = {"nba", "nhl", "mlb", "cbb"}; POST = {"playoffs", "done", "finals", "post-season", "knockouts"}
dec = lambda a: 1 + a / 100 if a > 0 else 1 + 100 / -a
am = lambda d: f"+{round((d - 1) * 100):,}" if d >= 2 else f"-{round(100 / (d - 1)):,}"
def px(s):
    try: return float(str(s).replace("+", "").replace(",", ""))
    except Exception: return None
_B = {}
def board(k):
    """{team: board p} + flags. Eliminated teams (alive False) are 0; a finished board is its champion."""
    if k in _B: return _B[k]
    d = json.load(open(D(k + ".json"), encoding="utf-8")); T = d.get("teams") or []; closed = bool(d.get("window_closed")) or d.get("stage") in POST
    ch = d.get("champion") or (d.get("premier") if isinstance(d.get("premier"), str) else None)
    if d.get("stage") == "done" and not ch:
        al = [t["name"] for t in T if t.get("alive") is True]; ch = al[0] if len(al) == 1 else None
    p = {t["name"]: (0.0 if t.get("alive") is False else (t.get("fair_pct") or 0) / 100) for t in T}
    if ch: p = {n: float(n == ch) for n in p}
    z = sum(p.values()) or 1; p = {n: v / z for n, v in p.items()}   # the board's own chances, eliminated teams out
    out = {t["name"] for t in T if t.get("alive") is False}
    _B[k] = dict(p=p, closed=closed, champ=ch, names=list(p), out=out,
                 next_season=(str(d.get("first_playoff"))[:10] if d.get("stage") == "done" and d.get("first_playoff") else None)); return _B[k]
def leg_state(l, added=None):
    """The site's rule (index.html legState): lost only when the board SAYS so -- a named champion that isn't this team, or the team marked
       knocked out. A team that is simply not listed on an open board is still OPEN (2026-12-28: the NBA board lists only teams that pass a
       check, so three slips with a Raptors leg were being counted as dead); its chance is counted as 0 because the board has no number."""
    b = board(l["lg"]); r = l.get("res")
    if r in ("won", "lost"): return r
    if added and b["next_season"] and str(added)[:10] > b["next_season"]: return "open"   # placed after that season's playoffs began = next season
    if b["champ"]: return "won" if b["champ"] == l["team"] else "lost"
    return "lost" if l["team"] in b["out"] else "open"
def slips():
    s = json.load(open(D("slips.json"), encoding="utf-8")); out = []
    for x in s["slips"]:
        st = [leg_state(l, x.get("added")) for l in x["legs"]]
        if "lost" not in st: out.append((x, st))
    return s, out
def simulate(boards, n, seed=11):
    rnd = random.Random(seed); cdf = {}
    for k in boards:
        b = board(k); acc = 0; c = []
        for nme in b["names"]: acc += b["p"][nme]; c.append(acc)
        cdf[k] = (b["names"] + [None], c + [max(1.0, acc)])        # any leftover from rounding = no slip leg on that board wins
    for _ in range(n):
        ch = {}
        for k, (names, c) in cdf.items():
            u = rnd.random() * c[-1]; lo, hi = 0, len(c) - 1
            while lo < hi:
                mid = (lo + hi) // 2
                if c[mid] < u: lo = mid + 1
                else: hi = mid
            ch[k] = names[lo]
        yield ch
def main(argv):
    S, live = slips(); cash = float(S.get("bankroll") or 0); staked = sum(x["stake"] for x, _ in live)
    legs = [dict(zip(("lg", "team"), a.split(":", 1))) for a in argv if ":" in a and not a.startswith("-")]
    odds = px(argv[argv.index("--odds") + 1]) if "--odds" in argv else None
    for l in legs:
        if l["team"] not in board(l["lg"])["names"]: sys.exit(f"{l['team']!r} is not on the {l['lg']} board: {board(l['lg'])['names']}")
    ks = sorted({l["lg"] for x, _ in live for l in x["legs"]} | {l["lg"] for l in legs}); N = 40000; base = []; hit = []
    for ch in simulate(ks, N):
        base.append(sum((x.get("pays") or 0) for x, st in live if all(s == "won" or ch[l["lg"]] == l["team"] for l, s in zip(x["legs"], st))))
        hit.append(all(ch[l["lg"]] == l["team"] for l in legs) if legs else False)
    any_cash = sum(b > 0 for b in base) / N
    if "--exposure" in argv or not legs:
        print(f"Cash for futures ${cash:,.2f} · riding on {len(live)} open slips ${staked:,.2f} ({100 * staked / (cash + staked):.0f}% of the total)")
        print(f"Chance at least one open slip cashes: {100 * any_cash:.0f}% · average payout across simulated seasons ${sum(base) / N:,.0f} (the boards' own chances)")
        team = {}
        for x, st in live:
            for l, s in zip(x["legs"], st):
                if s == "open": t = team.setdefault((l["lg"], l["team"]), [0, 0.0]); t[0] += 1; t[1] += x["stake"]
        ps = sorted(((math.prod(1.0 if s == "won" else board(l["lg"])["p"].get(l["team"], 0.0) for l, s in zip(x["legs"], st)), x) for x, st in live), key=lambda v: -v[0])
        print("Most likely to cash: " + " · ".join(f"{x['id']} {100 * p_:.0f}% pays ${x.get('pays') or 0:,.0f}" for p_, x in ps[:6]))
        print("Most money riding on one team (if it goes out, these slips die together):")
        for (k, t), (c, m) in sorted(team.items(), key=lambda kv: -kv[1][1])[:8]:
            b = board(k); print(f"  {t:26} {c:2} slips  ${m:7.2f}  {100 * m / staked:3.0f}% of open stakes · " + (f"board {100 * b['p'][t]:4.1f}%" if t in b["p"] else "not listed on the board: chance counted as 0%"))
        off = sorted({f"{l['team']} ({x['id']})" for x, st in live for l, s_ in zip(x["legs"], st) if s_ == "open" and l["team"] not in board(l["lg"])["p"]})
        if off: print("Open legs on teams the board doesn't list (still alive; chance counted as 0%): " + ", ".join(off))
        return 0
    if odds is None: sys.exit("give the ticket's odds: --odds +8300")
    d = dec(odds); pu = 1.0; q = 0.5; zero = None
    print(f"Ticket at {am(d)} (pays ${d:,.2f} per $1):")
    for l in legs:
        b = board(l["lg"]); t = l["team"]; pu *= b["p"][t]
        print(f"  {t:24} board {100 * b['p'][t]:5.1f}%   {l['lg']}: {'tested' if l['lg'] in TESTED else 'not yet tested'} vs real prices")
        if l["lg"] not in TESTED: q = 0.25
        if b["closed"]: zero = f"{l['lg']} is in or past its playoffs: no bets inside the playoffs"
    ev = pu * d - 1
    print(f"  all legs: {100 * pu:.2f}% (1 in {1 / max(pu, 1e-9):,.0f}) · value {100 * ev:+.0f}%")
    if ev <= 0 and not zero: zero = "no value at this price"
    # portfolio Kelly: maximize the mean log of (cash - s + open-slip payouts + s x odds when it hits)
    groups = {}
    for b0, hc in zip(base, hit): groups[(round(b0, 2), hc)] = groups.get((round(b0, 2), hc), 0) + 1
    # the simulation's hit rate is noisy for long shots -> reweight so the ticket hits exactly pu of the time
    nh = sum(c for (_, hc), c in groups.items() if hc); wt = {g: (pu / (nh / N) if g[1] else (1 - pu) / (1 - nh / N)) if 0 < nh < N else 1 for g in groups}
    def G(s): return sum(c * wt[g] * math.log(max(cash - s + g[0] + (s * d if g[1] else 0), 1e-9)) for g, c in groups.items()) / N
    best, s = 0.0, 0.0; top = 0.25 * cash
    while s <= top:
        if G(s) > G(best) + 1e-12: best = s
        s += 0.25
    simple = max(0.0, (pu * d - 1) / (d - 1)) * cash; team_m = {}
    for x, st in live:
        for l_, s_ in zip(x["legs"], st):
            if s_ == "open": team_m[(l_["lg"], l_["team"])] = team_m.get((l_["lg"], l_["team"]), 0) + x["stake"]
    for l in legs:
        if not zero and staked and team_m.get((l["lg"], l["team"]), 0) / staked >= 0.20: zero = f"{l['team']} already carries {100 * team_m[(l['lg'], l['team'])] / staked:.0f}% of your open stakes (${team_m[(l['lg'], l['team'])]:.2f}); the limit is 20%"
    kelly = min(best, simple); size = math.floor(q * kelly * 4) / 4; rec = 0.0 if zero else size; capped = bool(zero) and "the limit is 20%" in zero
    overlap = sum(c for (b0, hc), c in groups.items() if hc and b0 > 0) / max(1, nh)
    print(f"\n  STAKE: ${rec:,.2f}" + (f"   ({zero})" if zero else f"   = {'half' if q == 0.5 else 'a quarter'} of ${kelly:,.2f} (the smaller of Kelly with your open slips counted, ${best:,.2f}, and on this ticket alone, ${simple:,.2f}); pays ${rec * d:,.2f}"))
    if capped: print(f"  without the 20% team limit: ${size:,.2f} (pays ${size * d:,.2f})")
    print(f"  Kelly on this ticket alone: full ${simple:,.2f} · half ${simple / 2:,.2f} · quarter ${simple / 4:,.2f} · cash ${cash:,.2f} · already riding ${staked:,.2f}")
    if nh: print(f"  When it hits, it is your ONLY cash in {100 * (1 - overlap):.0f}% of those seasons (overall, some open slip cashes in {100 * any_cash:.0f}% of seasons).")
    if staked > cash: print(f"  NOTE: ${staked:,.2f} is already riding, more than the ${cash:,.2f} cash left.")
    return 0
if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
