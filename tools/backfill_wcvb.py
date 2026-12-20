"""Week-by-week history for the 2026 women's college volleyball season (2026-12-20, user: "add women's volleyball to site").
The board joined the site after the title match, so it had no history. The engine takes its date from BP_TODAY, so this runs the
site's own build (scripts/build.py build_wcvb -> scripts/college/run.mjs wcvb) as of each Sunday from the first one with a board
up to the day before the bracket (later dates only repeat the frozen board) and writes data/history/wcvb.json. No prices exist.
Usage: python -X utf8 tools/backfill_wcvb.py 2026-09-06 2026-12-02 [--write]"""
import sys, os, json, datetime
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "scripts")); os.environ.setdefault("ODDS_API_KEY", "")
import build as B
d, last = datetime.date.fromisoformat(sys.argv[1]), datetime.date.fromisoformat(sys.argv[2]); days = []
while d < last: days.append(d); d += datetime.timedelta(days=7)
days.append(last); snaps = []
for d in days:
    os.environ["BP_TODAY"] = d.isoformat()
    try:
        data = B.build_wcvb()
        T = data["teams"]; byp = sorted(T, key=lambda t: -(t.get("fair_pct") or 0))
        snaps.append({"date": d.isoformat(), "gp": data.get("gp_max"), "mx": len(data["cats"]),
                      "teams": {t["name"]: {"sc": t["score"], "idx": t["index"], "fp": t.get("fair_pct"), "mkt": None, "ev": None} for t in T}})
        print(f"  through {d}  stage {data['stage']}  GP {data['gp_min']}-{data['gp_max']}  {len(T)} teams | top 5: " + " · ".join(f"{t['name']} {t['fair_pct']}% ({t['score']}/5)" for t in byp[:5]))
    except Exception as e:
        print(f"  through {d}  no board ({type(e).__name__}: {str(e)[:90]})")
os.environ.pop("BP_TODAY", None)
if "--write" in sys.argv and snaps:
    json.dump(snaps, open(os.path.join(HERE, "data", "history", "wcvb.json"), "w", encoding="utf-8"), indent=1)
    print(f"  wrote {len(snaps)} weekly snapshots")
