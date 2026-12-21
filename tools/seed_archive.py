# (2026-12-21) Fill data/archive/<board>.json from git history: every committed version of data/<board>.json is one past refresh.
#   python tools/seed_archive.py [board ...]     (no args = every board). Uses build.py's archive_entry, so entries match new ones.
import json, os, subprocess, sys, importlib.util
os.environ.setdefault("LEAGUES", "")
spec = importlib.util.spec_from_file_location("build", os.path.join("scripts", "build.py")); B = importlib.util.module_from_spec(spec); spec.loader.exec_module(B)
idx = json.load(open("data/index.json", encoding="utf-8"))
boards = sys.argv[1:] or [s["key"] if isinstance(s, dict) else s for s in idx.get("sports", [])]
git = lambda *a: subprocess.run(["git", *a], capture_output=True, text=True, encoding="utf-8").stdout
for name in boards:
    revs = git("log", "--reverse", "--format=%H", "--", f"data/{name}.json").split()
    log = []
    for h in revs:
        try: data = json.loads(git("show", f"{h}:data/{name}.json"))
        except Exception: continue
        if data.get("status") == "preseason" or not data.get("teams") or not data.get("generated"): continue
        e = B.archive_entry(data)
        if log and log[-1]["at"] == e["at"]: continue
        same = lambda a, b: {k: v for k, v in a.items() if k not in ("at", "to", "pct")} == {k: v for k, v in b.items() if k not in ("at", "to", "pct")}
        if log and same(log[-1], e): log[-1]["to"] = e["at"]
        else: log.append(e)
    if not log: print(f"{name}: nothing"); continue
    os.makedirs("data/archive", exist_ok=True)
    arc = {"about": "Every board refresh: at, season %, stage, price date(s), top pick, best value, value plays, and teams = "
                    "{team: [rank, fair %, best price, EV %, tag, {book: price}]}. 'to' = the last refresh that showed the same. "
                    "Entries before 2026-12-21 were rebuilt from the site's git history.", "log": log}
    json.dump(arc, open(f"data/archive/{name}.json", "w", encoding="utf-8", newline="\n"), separators=(",", ":"), ensure_ascii=False)
    print(f"{name}: {len(revs)} versions -> {len(log)} entries, {log[0]['at'][:10]} .. {log[-1]['at'][:10]}, {os.path.getsize(f'data/archive/{name}.json')//1024} KB")
