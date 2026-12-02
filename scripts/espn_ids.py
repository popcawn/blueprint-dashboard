"""ESPN team ids for every board team in an ESPN league -> data/espn_ids.json (2026-12-02).

The site's Games calendar loads each held team's schedule live from ESPN (teams/<id>/schedule sends a CORS header),
but ESPN's team list (teams?limit=1000) does not, so the page can't look the ids up itself. Ids never change;
the bot re-runs this each refresh (non-fatal) so new board teams get theirs.
"""
import json, os, re, sys, unicodedata, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ESPN = {"nfl": "football/nfl", "cfb": "football/college-football", "fcs": "football/college-football", "nba": "basketball/nba",
        "wnba": "basketball/wnba", "nhl": "hockey/nhl", "mlb": "baseball/mlb", "cbb": "basketball/mens-college-basketball",
        "wcbb": "basketball/womens-college-basketball", "mls": "soccer/usa.1", "nwsl": "soccer/usa.nwsl", "ligamx": "soccer/mex.1",
        "aleague": "soccer/aus.1", "nbl": "basketball/nbl"}


def nrm(s):  # same as the page's _nrm
    s = unicodedata.normalize("NFD", str(s or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c)).replace("&", " and ")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]+", " ", s)).strip()


def get(u):
    req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0 (blueprint-dashboard)"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


COLLEGE = {"cfb", "fcs", "cbb", "wcbb"}
ALIAS = {"d backs": "arizona diamondbacks"}


def find(name, lst):
    n = nrm(name)
    n = ALIAS.get(n, n)
    for key in ("displayName", "location", "shortDisplayName"):
        for t in lst:
            if nrm(t.get(key)) == n:
                return t
    for t in lst:
        if nrm(t.get("displayName")).startswith(n + " "):
            return t
    return None


def main():
    path = os.path.join(ROOT, "data", "espn_ids.json")
    try:
        out = json.load(open(path, encoding="utf-8"))
    except Exception:
        out = {}
    lists = {}
    try:
        slips = json.load(open(os.path.join(ROOT, "data", "slips.json"), encoding="utf-8")).get("slips") or []
    except Exception:
        slips = []
    for sp, p in ESPN.items():
        try:
            board = json.load(open(os.path.join(ROOT, "data", f"{sp}.json"), encoding="utf-8"))
        except Exception:
            continue
        names = [t["name"] for t in board.get("teams") or [] if t.get("name")]
        names += [L["team"] for s in slips for L in s.get("legs") or [] if L.get("lg") == sp and L.get("team") not in names]
        if not names:
            continue
        try:
            if p not in lists:
                j = get(f"https://site.api.espn.com/apis/site/v2/sports/{p}/teams?limit=1000")
                lists[p] = [x["team"] for x in j["sports"][0]["leagues"][0]["teams"]]
        except Exception as e:
            print(f"{sp}: team list failed ({e}) -- keeping the old ids", file=sys.stderr)
            continue
        ids, miss = dict(out.get(sp) or {}), []
        if sp not in COLLEGE:  # pro leagues: every team, so a slip team that isn't on the board still finds its games
            ids.update({t["displayName"]: t["id"] for t in lists[p]})
        for nm in names:
            t = find(nm, lists[p])
            if t:
                ids[nm] = t["id"]
            elif nm not in ids:
                miss.append(nm)
        out[sp] = dict(sorted(ids.items()))
        print(f"{sp}: {len(ids)} ids" + (f" · no match: {', '.join(miss[:8])}{' …' if len(miss) > 8 else ''}" if miss else ""))
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=0, sort_keys=True)
        f.write("\n")


if __name__ == "__main__":
    main()
