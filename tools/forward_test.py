"""FORWARD TEST: how did the boards' picks do against REAL prices, on results nobody could see when the pick was made?
   python tools/forward_test.py            prints the scoreboard (also run with --md to write data/forward_test.md)

Written down on 2026-12-27, BEFORE most of this season's titles are decided (user: "pull testing up to A"). Nothing here may be tuned later.

WHAT COUNTS. One result per board per season. Evidence = an entry in data/archive/<board>.json (every refresh is saved there; git history is
the tamper-proof record) that (1) was saved BEFORE that board's playoffs/finals/knockouts started, (2) carries real book prices.
Boards that were added to the site after their season was decided have no such entry and are listed as "rebuilt afterwards -- not counted".
ALSO COUNTED (added 2026-12-27, the same day, at the user's correction): seasons decided before the site board existed, where a dated chat run
logged the pick before the playoffs -- data/forward_extra.json, which must list EVERY such season, winners or not (today: MLB and WNBA 2026).
A tie for #1 splits the stake between the tied teams.

CHECKPOINTS. close = the LAST counted entry before the playoffs (the last moment a bet is allowed).
             early = the FIRST counted entry while the board was still below its trust stage (games played < SIGNAL_THRESH trust).

RULES, $10 flat at the best price shown that day (fixed in advance):
  top        the board's #1 by fair title odds, at any price
  top+value  the #1 only if its value is >= +10% and its price is +2500 or shorter
  best value the biggest value among the board's top 3, value >= +10%, +2500 or shorter
  site play  the "Value play" the site actually showed that day (whatever rule that board ran)
  favorite   the books' own favorite (shortest price) -- the yardstick
VERDICT, per rule, pooled over all boards: "beats the books" only when it has >= 15 decided bets, has won more than the books' own
no-vig odds expected with p < 0.05, AND is still in profit without its two best results. Anything less = "not enough yet" / "no edge shown"."""
import json, os, re, sys, glob, datetime
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); D = lambda *p: os.path.join(ROOT, "data", *p)
POST = {"playoffs", "done", "finals", "post-season", "knockouts"}
dec = lambda a: 1 + a / 100 if a > 0 else 1 + 100 / -a
def px(s):
    try: return float(str(s).replace("+", ""))
    except Exception: return None
TH = eval(re.search(r"SIGNAL_THRESH = (\{.*?\})\n", open(os.path.join(ROOT, "scripts", "build.py"), encoding="utf-8").read()).group(1))
PO = {x["key"]: x for x in json.load(open(D("seasons.json"), encoding="utf-8"))["leagues"]}
def champion(d):
    if d.get("stage") != "done": return None
    ch = d.get("champion") or (d.get("premier") if isinstance(d.get("premier"), str) else None)
    if ch: return ch
    al = [t["name"] for t in d.get("teams", []) if t.get("alive") is True or t.get("premier") is True]
    return al[0] if len(al) == 1 else None
def picks(e):
    T = [dict(n=n, r=v[0], p=(v[1] or 0) / 100, pr=px(v[2])) for n, v in e["teams"].items() if v[1]]
    P = [t for t in T if t["pr"] is not None]
    if len(P) < 3: return None
    z = sum(1 / dec(t["pr"]) for t in P)
    for t in P: t["m"] = 1 / dec(t["pr"]) / z; t["ev"] = t["p"] * dec(t["pr"]) - 1
    T.sort(key=lambda t: -t["p"]); tops = [t for t in T if abs(t["p"] - T[0]["p"]) < 5e-4]; tops = tops if all(t["pr"] is not None for t in tops) else []   # a tie for #1 splits the stake
    v = [t for t in T[:max(3, len(tops))] if t["pr"] is not None and t["ev"] >= .10 and t["pr"] <= 2500]
    site = next((t for t in P if e.get("vp") and t["n"] == e["vp"][0]), None); one = lambda t: [t] if t else []
    return {"top": tops, "top+value": [t for t in tops if t in v], "best value": one(max(v, key=lambda t: t["ev"]) if v else None), "site play": one(site), "favorite": one(max(P, key=lambda t: t["m"]))}
def luck(B, won):   # chance the books' own no-vig odds give at least this many wins (split stakes count as fractions); 100,000 simulated seasons
    import random; rnd = random.Random(7); ge = 0
    for _ in range(100000):
        tot = 0.0
        for _, _, ts, _ in B:
            u = rnd.random(); acc = 0.0
            for t in ts:
                acc += t["m"]
                if u < acc: tot += 1 / len(ts); break
        if tot >= won - 1e-9: ge += 1
    return ge / 100000
rows, notes = [], []
for f in sorted(glob.glob(D("archive", "*.json"))):
    k = os.path.basename(f)[:-5]
    if k not in TH or not os.path.exists(D(k + ".json")): continue
    board = json.load(open(D(k + ".json"), encoding="utf-8")); L = json.load(open(f, encoding="utf-8"))["log"]; ch = champion(board)
    try: H = json.load(open(D("history", k + ".json"), encoding="utf-8"))
    except Exception: H = []
    po = (PO.get(k) or {}).get("po"); today = datetime.date.today().isoformat()
    closed = bool(board.get("window_closed")) or board.get("stage") in POST or bool(po and po <= today and (datetime.date.today() - datetime.date.fromisoformat(po)).days < 200)   # a stale board whose playoffs have started is closed too
    first_post = min((e["at"][:10] for e in L if e.get("stage") in POST), default=None)   # the day the site itself first showed the playoffs
    def ok(e):
        d = e["at"][:10]
        if e.get("stage") in POST or (first_post and d >= first_post): return False
        if po and closed and d >= po and (datetime.date.fromisoformat(d) - datetime.date.fromisoformat(po)).days < 200: return False
        return picks(e) is not None
    E = [e for e in L if ok(e)]
    if not E:
        if ch: notes.append(f"{k}: champion {ch} -- rebuilt afterwards or never priced before the playoffs, not counted")
        continue
    def gp(e):
        g = None
        for s in H:
            if s["date"] <= e["at"][:10]: g = s.get("gp")
        return g
    close = E[-1]; early = next((e for e in E if gp(e) is not None and gp(e) < TH[k][0]), None)
    rows.append(dict(k=k, ch=ch, closed=closed, close=(close["at"][:10], picks(close)), early=(early["at"][:10], picks(early)) if early else None))
EX = json.load(open(D("forward_extra.json"), encoding="utf-8"))["entries"] if os.path.exists(D("forward_extra.json")) else []
for x in EX:   # chat-era records: same rules, same scoring
    e = {"at": x["date"], "vp": [], "teams": {n: [0, v[0], v[1]] for n, v in x["teams"].items()}}
    rows.append(dict(k=x["k"] + " (chat log)", ch=x["champion"], closed=True, close=(x["date"], picks(e)), early=None)); notes[:] = [n for n in notes if not n.startswith(x["k"] + ":")]
def score(cp, rule):
    B = [(r["k"], r[cp][0], r[cp][1][rule], r["ch"]) for r in rows if r[cp] and r[cp][1][rule] and r["ch"]]
    if not B: return None
    w = [sum(t["n"] == ch for t in ts) / len(ts) for _, _, ts, ch in B]; m = [sum(t["m"] for t in ts) / len(ts) for _, _, ts, _ in B]
    pl = sorted((sum((dec(t["pr"]) - 1) * 10 if t["n"] == ch else -10 for t in ts) / len(ts) for _, _, ts, ch in B), reverse=True)
    return dict(n=len(B), w=sum(w), exp=sum(m), pl=sum(pl), pl2=sum(pl[2:]), p=luck(B, sum(w)), B=B, wl=w)
out = []; say = out.append
dec_n = sum(1 for r in rows if r["ch"]); pend = [r["k"] for r in rows if not r["ch"] and r["closed"]]; open_ = [r["k"] for r in rows if not r["ch"] and not r["closed"]]
say(f"FORWARD TEST as of {datetime.date.today()} -- decided boards with real pre-playoff prices: {dec_n} | in their playoffs now: {', '.join(pend) or 'none'} | still open: {len(open_)}")
for cp, lab in (("close", "AT THE CLOSE (last build before the playoffs)"), ("early", "EARLY (first priced build before the trust stage)")):
    say(f"\n{lab}\n  rule         bets  won  books expected  profit ($10 each)  without best two  luck p   verdict")
    for rule in ("top", "top+value", "best value", "site play", "favorite"):
        s = score(cp, rule)
        if not s: say(f"  {rule:11}    0"); continue
        v = "not enough yet (needs 15 decided bets)" if s["n"] < 15 else "BEATS THE BOOKS" if s["w"] > s["exp"] and s["p"] < .05 and s["pl2"] > 0 else "no edge shown"
        say(f"  {rule:11} {s['n']:4} {s['w']:4.1f}   {s['exp']:8.1f}        {s['pl']:+8.0f}          {s['pl2']:+8.0f}       {s['p']:.3f}   {v}")
        if rule in ("top", "favorite") or cp == "early": say("      " + " · ".join(f"{k} {' / '.join(t['n'] + ' %+.0f' % t['pr'] for t in ts)} {'WON' if x == 1 else 'lost' if x == 0 else 'half won (tie for #1)'}" for (k, _, ts, _), x in zip(s["B"], s["wl"])))
say("\nNOT COUNTED\n  " + "\n  ".join(notes or ["none"]))
say("\nWAITING (picks already locked in the archive; scored when the title is decided)")
for r in rows:
    if not r["ch"]: c = r["close"][1]; nm = lambda ts: " / ".join(t["n"] + " %+.0f" % t["pr"] for t in ts) or "-"; say(f"  {r['k']:11} {'closed ' if r['closed'] else 'open   '} last priced build {r['close'][0]}: top {nm(c['top'])} · value {nm(c['best value'])} · books' favorite {nm(c['favorite'])}")
txt = "\n".join(out); print(txt)
if "--md" in sys.argv: open(D("forward_test.md"), "w", encoding="utf-8", newline="\n").write("```\n" + txt + "\n```\n")
