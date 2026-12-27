"""Health check for the board files the site reads (data/<board>.json). Run by the refresh workflow after every build (warnings only) and by hand:
   python tools/check_boards.py [board ...]      LEAGUES=nfl,nba also works. Exit code 1 if anything is wrong (the workflow ignores it).
What it catches: a board that built but is broken -- odds that don't add up, a team whose checks don't match the checklist, no top pick,
a price that doesn't parse, a board marked failed in data/index.json, a board still "open" after its playoffs started."""
import json, os, sys, datetime, math
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); D = lambda *p: os.path.join(ROOT, "data", *p)
want = sys.argv[1:] or [x for x in os.environ.get("LEAGUES", "").split(",") if x]
idx = json.load(open(D("index.json"), encoding="utf-8")).get("builds", {}); PO = {x["key"]: x.get("po") for x in json.load(open(D("seasons.json"), encoding="utf-8"))["leagues"]}
boards = want or sorted(idx); bad = []; today = datetime.date.today()
def px(s):
    try: return float(str(s).replace("+", ""))
    except Exception: return None
for k in boards:
    E = []
    if k in idx and not idx[k].get("ok"): E.append(f"last build FAILED: {str(idx[k].get('error'))[:140]}")
    try: d = json.load(open(D(k + ".json"), encoding="utf-8"))
    except Exception as e: bad.append((k, [f"can't read data/{k}.json: {e}"])); continue
    T = d.get("teams") or []; cats = d.get("cats") or []
    if not T: E.append("no teams")
    fp = [t.get("fair_pct") for t in T if t.get("fair_pct") is not None]
    if any(isinstance(v, float) and math.isnan(v) for v in fp): E.append("a title chance is not a number")
    if fp and not 90 <= sum(fp) <= 106: E.append(f"title odds add up to {sum(fp):.1f}%, not ~100%")
    if T and not fp and d.get("stage") not in ("regular", "preseason", None): E.append("no title odds on any team")
    for t in T:
        q = t.get("q")
        if q is not None and cats and len(q) != len(cats): E.append(f"{t.get('name')}: {len(q)} checks for a {len(cats)}-check list"); break
        if q is not None and t.get("score") is not None and t["score"] != sum(bool(x) for x in q): E.append(f"{t.get('name')}: score {t['score']} but {sum(bool(x) for x in q)} checks passed"); break
        if t.get("market") not in (None, "") and px(t["market"]) is None: E.append(f"{t.get('name')}: price {t['market']!r} doesn't parse"); break
        if not t.get("name"): E.append("a team has no name"); break
    names = [t.get("name") for t in T]
    if len(names) != len(set(names)): E.append("the same team appears twice")
    for v in d.get("value_plays") or []:
        if v.get("name") not in names: E.append(f"value play {v.get('name')} isn't on the board")
    po = PO.get(k)
    if po and po <= today.isoformat() and (today - datetime.date.fromisoformat(po)).days < 200 and not d.get("window_closed") and d.get("stage") not in ("playoffs", "done", "finals", "post-season", "knockouts"):
        E.append(f"playoffs started {po} but the board still looks open (needs a rebuild)")
    if E: bad.append((k, E))
for k, E in bad:
    for e in E: print(f"::warning title=Board check: {k}::{e}")
print(f"checked {len(boards)} board(s): {len(boards) - len(bad)} fine, {len(bad)} with problems" + ("" if not bad else " -> " + ", ".join(k for k, _ in bad)))
sys.exit(1 if bad else 0)
