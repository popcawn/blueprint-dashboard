"""Log, remove or cash out a futures slip in data/slips.json AND move the money, so the two can't drift apart.
  python tools/slip.py add DraftKings 6 3024 swissnl:"EV Zug" liiga:SaiPa      stake leaves the bankroll
  python tools/slip.py addfree DraftKings 4.35 10764.29 liiga:SaiPa ...         bonus / Crown Cash bet: stake 0 (nothing leaves the bankroll), "free" = the bonus used
  python tools/slip.py cashout s44 4.50        slip removed, the cash-out goes back in
  python tools/slip.py remove s44              slip was never placed: the stake goes back in
  python tools/slip.py check                   compares the staged file with HEAD (run by .git/hooks/pre-commit)
Why (2026-12-27): `bankroll` = cash left, NOT counting live stakes. The site's form takes each stake out; 11 slips logged by hand from chat
(s38-s43, s45-s49) didn't, so the bankroll read $599.84 instead of $465.89 and every Kelly stake quoted from it was 29% too big (599.84 / 465.89)."""
import datetime, json, os, subprocess, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); P = os.path.join(ROOT, "data", "slips.json")
load = lambda: json.load(open(P, encoding="utf-8"))
def save(s):
    s["updated"] = datetime.date.today().isoformat(); open(P, "w", encoding="utf-8", newline="\n").write(json.dumps(s, indent=1, ensure_ascii=False) + "\n")
def check(old, new):
    """Error text, or None. Money may move for other reasons (a win, a top-up) only in a commit that adds/removes no slip."""
    a, b = {x["id"]: x for x in old["slips"]}, {x["id"]: x for x in new["slips"]}
    added, gone = [b[i] for i in b if i not in a], [a[i] for i in a if i not in b]
    if not added and not gone: return None
    want, got = -sum(x["stake"] for x in added), round(new.get("bankroll", 0) - old.get("bankroll", 0), 2)
    hi = want + sum(max(x["stake"], x.get("pays") or 0) for x in gone)   # a removed slip can bring back anything from $0 to its payout
    if want - .005 <= got <= hi + .005: return None
    return f"slips changed (+{[x['id'] for x in added]} -{[x['id'] for x in gone]}) but the bankroll moved {got:+.2f}; expected {want:+.2f}" + (f" to {hi:+.2f}" if gone else "") + ". Use tools/slip.py."
def main(a):
    if a[0] == "check":
        g = lambda ref: json.loads(subprocess.run(["git", "show", ref + ":data/slips.json"], cwd=ROOT, capture_output=True, check=True).stdout.decode("utf-8"))
        e = check(g("HEAD"), g("")); print(e or "slips and bankroll agree"); return 1 if e else 0
    s = load()
    if a[0] in ("add", "addfree"):
        book, stake, pays, legs = a[1], float(a[2]), float(a[3]), [dict(zip(("lg", "team"), x.split(":", 1))) for x in a[4:]]
        assert legs and stake > 0 and pays > stake, "need a stake, a bigger payout and at least one leg"
        for l in legs:
            names = [t["name"] for t in json.load(open(os.path.join(ROOT, "data", l["lg"] + ".json"), encoding="utf-8"))["teams"]]
            assert l["team"] in names, f"{l['team']!r} is not on the {l['lg']} board: {names}"
        i = "s%02d" % (max(int(x["id"][1:]) for x in s["slips"]) + 1)
        s["slips"].append({"id": i, "book": book, "stake": stake, "pays": pays, "added": datetime.date.today().isoformat(), "legs": legs}); move = -stake
        if a[0] == "addfree": s["slips"][-1].update(stake=0, free=stake); move = 0.0
    else:
        i = a[1]; x = next(x for x in s["slips"] if x["id"] == i); s["slips"].remove(x); move = float(a[2]) if a[0] == "cashout" else x["stake"]
    s["bankroll"] = round(s["bankroll"] + move, 2); save(s)
    print(f"{a[0]} {i}: bankroll {move:+.2f} -> ${s['bankroll']:.2f} (size the next Kelly stake on this)"); return 0
if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
