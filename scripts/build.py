#!/usr/bin/env python3
"""
Blueprint Dashboard build script.
Pulls live data (ESPN, free) + optional FanDuel futures (Odds API, needs ODDS_API_KEY),
computes the NFL and CFB championship blueprints, and writes data/nfl.json + data/cfb.json.

Run locally:  python scripts/build.py
In CI:        ODDS_API_KEY=... python scripts/build.py   (key = repo secret)

Ported from the Claude Code /nfl-blueprint and /cfb-blueprint engines:
- NFL: 5 categories derived from 23 Super Bowl champions, AFC/NFC fair-odds split.
- CFB: 5 user criteria, SOS-weighted fair odds (exponent 3, backtested), + SRS reality-check column.
"""
import json, math, os, re, sys, time, datetime, urllib.request

def run_engine(cmd, timeout=1500):
    """Run a Node engine. Its error text still goes to the Actions log, and a failure now names the reason
    (2026-12-27: the Czech board failed for a week as just 'exit status 1', with no way to see why from the site)."""
    import subprocess
    r = subprocess.run(cmd, timeout=timeout, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    if r.stderr: sys.stderr.write(r.stderr)
    if r.returncode:
        tail = " | ".join([l.strip() for l in r.stderr.splitlines() if len(l.strip()) > 2 and not re.match(r"\s*(at |Node\.js v|\^|[{}\[\]])", l)][-2:])   # skip stack frames / code excerpts
        raise RuntimeError(f"{os.path.basename(cmd[1])} {' '.join(str(c) for c in cmd[2:3])} exited {r.returncode}: {tail or 'no error text'}")


YEAR = int(os.environ.get("SEASON_YEAR", datetime.datetime.now().year if datetime.datetime.now().month >= 7 else datetime.datetime.now().year - 1))
ODDS_KEY = os.environ.get("ODDS_API_KEY", "").strip()
LEAGUES = [x.strip() for x in os.environ.get("LEAGUES", "nfl,cfb,nhl,nba,wnba,mlb,cbb,wcbb,mls,fcs,wcvb,cfl,nwsl,afl,nrl,superleague,euroleague,nbl,aleague,liiga,ligamx,superrugby,urc,ahl,swissnl,czech,del,wjc,ecc,ehfcl,uel").split(",") if x.strip()]  # which to build (run-button inputs)
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(HERE, "data")
SEASON_GAMES = {"nfl": 17, "cfb": 12, "nhl": 84, "nba": 82, "wnba": 44, "mlb": 162, "cbb": 31, "wcbb": 30, "mls": 34, "fcs": 11, "wcvb": 30, "chk": 34, "cfl": 18, "nwsl": 30, "afl": 23, "nrl": 24, "superleague": 27, "euroleague": 38, "nbl": 33, "aleague": 26, "liiga": 64, "ligamx": 17, "superrugby": 14, "urc": 18, "ahl": 72, "swissnl": 52, "czech": 52, "del": 52, "wjc": 4, "ecc": 4, "ehfcl": 14, "uel": 8}   # regular-season games per team (for season %)

def season_pct(rows, sport):
    if not rows: return 0
    avg = sum(t["gp"] for t in rows) / len(rows)
    return max(1, min(100, round(avg / SEASON_GAMES[sport] * 100)))

# Signal reliability: stat stabilization is an ABSOLUTE game count (~15-20), not a %,
# so short football seasons never reach a big sample (lean on point differential) while
# NHL/NBA firm up at ~25% of the season. Thresholds = games played by the leaders (gp_max).
#  trust (>=): board is actionable on stats | firming: directional | early: records are schedule-noise.
# (2026-12-03, user: "move all") re-timed from when past champions actually showed up on the board (5-season weekly rewinds,
#  baseball-blueprint/study/trust-vs-champ.py): LATER for MLB 50->81 (champ found ~50% of the season), AFL 10->16 (~70%), NBA 15->25
#  (shakiest at ~20%; 25 = when the index adds record vs .500+); EARLIER where the board was steady long before the old mark:
#  WCBB 15->8, NRL 10->5, Super League 10->5, NBL 16->10, WNBA 14->10. Firming moved with each.
#  Same day, the 7 later boards (weekly5-new7.py rewinds): A-League 13->11 (champ top 3 from ~40%), Liiga 30->24 (~40%), Liga MX 9->4
#  (steady from ~20%), Super Rugby 7->6, Swiss NL 26->10 (steady from ~10%); URC and AHL kept (URC firms ~50-80%; AHL never sharp).
# (2026-12-20) Czech Extraliga 22 / 11 (champion in the top 3: 14 of 25 seasons at 11 games, 19 at 22, flat after), DEL 11 / 6 (19 of 25 by 9 games, flat
#  after): baseball-blueprint/pro/trust-euhockey.mjs, 25 seasons rewound to each share of the season.
SIGNAL_THRESH = {"nfl": (8, 5), "cfb": (6, 4), "nhl": (20, 12), "nba": (25, 15), "wnba": (10, 6), "mlb": (81, 50), "cbb": (15, 8), "wcbb": (8, 5), "mls": (30, 17), "fcs": (6, 4), "wcvb": (22, 12), "chk": (12, 8), "cfl": (9, 5), "nwsl": (15, 9), "afl": (16, 10), "nrl": (5, 3), "superleague": (5, 3), "euroleague": (27, 19), "nbl": (10, 6), "aleague": (11, 7), "liiga": (24, 15), "ligamx": (4, 2), "superrugby": (6, 4), "urc": (9, 5), "ahl": (36, 20), "swissnl": (10, 5), "czech": (22, 11), "del": (11, 6), "wjc": (4, 0), "ecc": (4, 4), "ehfcl": (14, 6), "uel": (8, 1)}

def _price_num(mk):
    """Parse a stored American-odds string like '+1500' / '-120' to int, or None."""
    if not mk: return None
    try: return int(str(mk).replace("+", ""))
    except Exception: return None

TOP3_NOTE = "top 3 by fair title odds"
def top3_names(teams):
    """The board's top 3 by fair title odds (2026-11-22 best-value cutoff)."""
    return {t["name"] for t in sorted([t for t in teams if t.get("fair_pct")], key=lambda t: -t["fair_pct"])[:3]}

def value_plays(teams, maxcat, sport=None):
    """(2026-11-22, user: "yes ship top 3") Every board's value play -- and so its BEST VALUE crown -- must be in the board's TOP 3 BY
       FAIR TITLE ODDS, except CFB (its held-#1 rule is already the #1). Price test, $10 a bet at every checkpoint before the playoffs,
       rule A = today's biggest value vs B = the same inside the top 3: MLB 2022-26 +$710 -> +$965 (late season 0/20 -> 4/16), NFL
       2020-25 -$305 -> -$248 (A's late picks outside the top 3 went 0/9), NHL 2022-26 -$5 -> +$165, men's CBB 2024-26 +$50 -> +$115,
       CFB 2023-25 +$103 -> +$113. Extra "held top 3 at the last check" / "fair odds not falling" filters were inconsistent -> not used.
       Scripts: baseball-blueprint/nfl-bestvalue-rules.py, strong-swarm/{mlb/value_rules.py, nhl/bestvalue_rules.py, cbb/value_rule_test.py},
       cfb-trust-by-week.mjs --bvrule. Fewer losing bets, not more winners -- still not a proven edge outside CFB."""
    out = _value_plays(teams, maxcat, sport)
    # (2026-12-03, user: "in the instance of two teams being best value, how to handle") the crown (out[0]) = the highest EV; EV is a
    # whole percent, so an exact tie goes to the team with the better fair title odds (the likelier champion)
    fp = {t["name"]: t.get("fair_pct") or 0 for t in teams}
    out.sort(key=lambda x: (-(x.get("ev") or 0), -fp.get(x["name"], 0)))
    if sport == "cfb": return out
    top = top3_names(teams)
    return [x for x in out if x["name"] in top]

def _value_plays(teams, maxcat, sport=None):
    """QUALIFIED VALUE = complete profile (score >= maxcat-1) + a 🟢 trust read + positive EV
       + a believable price (<= +2500). Backtested on 5 odds-era seasons (2021-22..2025-26):
       isolates the value-DOG champions (GSW '22 +68%, DEN '23 +100%, NYK '26 +140/+174%) and
       correctly stays empty when the champ is chalk (BOS '24, OKC '25 — fade or bet the favorite).
       This replaces raw 'best EV', which lights up junk longshots (e.g. a 40000-1 phantom line).
       2026-11-16: removed for a few hours in the over-engineering audit (only the CFB rule was ever tested against real prices; the
       others are hand-set, and NFL value plays went 0 for 5, NHL 1 for 5, MLB 3 for 12), then BROUGHT BACK at the user's request
       ("bring back best value"). Unproven outside CFB: do not tune these further without a price test."""
    out = []
    if sport == "cfb":
        # CFB (2026-11-09, user: "switch the cfb value play to that rule but only if it makes sense"): the value play is the board's
        # #1 (the uncapped index x schedule x playoff-odds order = the Top pick) ONCE IT HAS HELD #1 THROUGH A COMMITTEE RELEASE
        # (held >= 2, set in build_cfb), at EV >= +10% and a believable price (<= +2500). Tested against real FanDuel prices 2023-25
        # (baseball-blueprint/cfb-trust-by-week.mjs --rule, 23 checkpoints, $10 a bet): this rule 8 bets / 8 won / +$316; the old rule
        # (best EV >= +10% in the model's top 4, SRS top-10) 22 / 3 / +$103 and 1 for 17 once the committee ranked (Ohio State +750,
        # Notre Dame +2000, Texas Tech +1600 ...). Only 3 seasons have FanDuel CFB prices: a lean, not proof (no prices 2014-22, when
        # the board's #1 at the 2nd release won 2/6 in 2014-19 and 6/6 in 2020-25). Empty before a #1 has held through a release,
        # when the #1 is priced fairly, and once a CFP game has been played (build_cfb sets held = 0 -- never bet within the playoffs).
        # 2026-11-16 (user: "should fanduel test go back further than 2023"): 2014-22 on hand-collected prices (baseball-blueprint/
        # cfb-hand-prices.json, mixed books; cfb-trust-by-week.mjs --hand): 12 bets, 6 won, +$129 (+$123 to +$135 across books); it lost in
        # 2014, 2015, 2016, 2019 and won in 2018 (Clemson x5 at +300..+400) and 2021 (Georgia -110); one bet a season 2/6, +$9. No rule change.
        top = max((t for t in teams if t.get("mw")), key=lambda t: t["mw"], default=None)
        if top and (top.get("held") or 0) >= 2:
            p = _price_num(top.get("market"))
            if (top.get("ev") or 0) >= 10 and p is not None and p <= 2500:
                out.append({"name": top["name"], "ev": top["ev"], "market": top.get("market"), "fair_odds": top.get("fair_odds")})
        return out
    if sport == "mls":
        # MLS (2026-11-06): only teams that clear all 5 every-champion criteria (every champion 2010-25 had all 5; a hidden
        # season's champion still did 11/15) + EV >= +10% at a believable price (<= +2500). Not odds-backtested: no
        # historical MLS Cup prices without Kalshi, which the user doesn't use.
        for t in teams:
            p = _price_num(t.get("market"))
            if t.get("bet_ok", True) and t.get("score") == 5 and (t.get("ev") or 0) >= 10 and p is not None and p <= 2500:   # bet_ok: not within the playoffs
                out.append({"name": t["name"], "ev": t["ev"], "market": t.get("market"), "fair_odds": t.get("fair_odds")})
        out.sort(key=lambda x: -x["ev"])
        return out
    if sport in ("afl", "nrl", "superleague"):
        # AFL / NRL / Super League (2026-11-07), all fair-rated, small stakes. Only while the betting window is open (regular season: not
        # within the finals, and not the untested preseason stage -> bet_ok), EV >= +15% at a believable price (<= +2500), and
        # AFL/NRL: all 5 every-champion criteria · Super League: a top-2 ladder spot (a top-2 seed won 9 of the 10 title seasons tested;
        # its profile did no better than a coin flip). Not odds-backtested: no title-price history for these leagues.
        for t in teams:
            p = _price_num(t.get("market"))
            ok = t.get("score") == 5 if sport != "superleague" else (t.get("pos") or 99) <= 2
            if t.get("bet_ok") and ok and (t.get("ev") or 0) >= 15 and p is not None and p <= 2500:
                out.append({"name": t["name"], "ev": t["ev"], "market": t.get("market"), "fair_odds": t.get("fair_odds")})
        out.sort(key=lambda x: -x["ev"])
        return out
    if sport in ("wjc", "ecc", "ehfcl", "uel"):
        # Europa League (2026-12-20, user: "Add Europa league"; first turned down Dec 14 as too thin): beat equal odds + club pedigree in both halves, but at the
        # knockouts it only ties the plain team rating -> same rule, bet_ok only once the league phase is done (Jan 28), until the first knockout tie.
        # EHF Champions League (handball, 2026-12-20, user: "Add it"): fair but thin (14 titles), a brand-new format, ratings blind to transfers -> same rule,
        # bet_ok only once the main round is played out (like the Champions Cup), until the first quarter-final.
        # Champions Cup (rugby, 2026-12-14, user: "yes add champions cup to site"): fair only AFTER the pools (18 editions 2009-26: beat equal
        # odds + knock-out seed in both halves; before the pools it lost the 2nd half to last season's finish) -> same rule, bet_ok only once
        # every pool game is played (build_footy), until the round of 16.
        # World Juniors (2026-12-14, user: "push to site"): fair on title odds (31 editions 1996-2026: beat equal odds AND previous-WJC finish /
        # group finish in both halves, pre-tournament and after the group stage; never tested vs prices). Rule: a top-3 team by fair odds,
        # EV >= +20%, <= +2500, only before the first quarterfinal (bet_ok). Ratings see results only, not rosters -> small stakes.
        top3 = {t["name"] for t in sorted([t for t in teams if t.get("fair_pct")], key=lambda t: -t["fair_pct"])[:3]}
        for t in teams:
            p = _price_num(t.get("market"))
            if t.get("bet_ok") and t["name"] in top3 and (t.get("ev") or 0) >= 20 and p is not None and p <= 2500:
                out.append({"name": t["name"], "ev": t["ev"], "market": t.get("market"), "fair_odds": t.get("fair_odds")})
        out.sort(key=lambda x: -x["ev"])
        return out
    if sport in ("euroleague", "nbl"):
        # EuroLeague / NBL (2026-11-24, user: "add euroleague and nbl to the site"): both fair on title odds only (their every-champion
        # profiles lost to a coin flip -> tiers are context). EuroLeague: thin edge at the post-season start, clear at 75% of the season ->
        # value play only from 75% of the regular season to the play-in (bet_ok, set in build_footy), a top-3 team (the general top-3 rule),
        # EV >= +20%. NBL: chalky (the minor premier won 11/17; the model's #1 12/17) -> the board's #1 or #2 by fair odds, EV >= +20%,
        # before the play-in. Both <= +2500. No title-price history -> small stakes. Last-season rewind (baseball-blueprint/pro/weekly-2526.py):
        # EuroLeague champ Olympiacos #1 from 65% of the season on, NBL champ Sydney #1 from late December.
        # (2026-11-25; 5 since 12-29) NBL tiers = 5 fixed checks that pass the hidden-season test (scripts/pro/nbl.mjs FEATS), Super Rugby 2; the value rules here do not use them.
        top2 = {t["name"] for t in sorted([t for t in teams if t.get("fair_pct")], key=lambda t: -t["fair_pct"])[:2]}
        for t in teams:
            p = _price_num(t.get("market"))
            ok = sport == "euroleague" or t["name"] in top2
            if t.get("bet_ok") and ok and (t.get("ev") or 0) >= 20 and p is not None and p <= 2500:
                out.append({"name": t["name"], "ev": t["ev"], "market": t.get("market"), "fair_odds": t.get("fair_odds")})
        out.sort(key=lambda x: -x["ev"])
        return out
    if sport == "ligamx":
        # Liga MX (2026-11-24, user: "mexican liga mx is on dk"): fair on title odds (beat equal odds AND seed history in both halves at the
        # start of the liguilla, 29 single-table titles; the checklist only tied a coin flip in the 1st half -> context). A top-3 team (the
        # general rule), EV >= +15%, <= +2500, only before the first liguilla match (bet_ok). Each Apertura / Clausura is its own title.
        for t in teams:
            p = _price_num(t.get("market"))
            if t.get("bet_ok") and (t.get("ev") or 0) >= 15 and p is not None and p <= 2500:
                out.append({"name": t["name"], "ev": t["ev"], "market": t.get("market"), "fair_odds": t.get("fair_odds")})
        out.sort(key=lambda x: -x["ev"])
        return out
    if sport == "swissnl":
        # Swiss National League (2026-11-24, user: "swiss nla, dk"): fair on only 8 title seasons (the feed has 2017 + 2019-27), so a wider
        # margin: top 3 (the general rule), EV >= +20%, <= +2500, regular season only. Smallest stakes.
        for t in teams:
            p = _price_num(t.get("market"))
            if t.get("bet_ok") and (t.get("ev") or 0) >= 20 and p is not None and p <= 2500:
                out.append({"name": t["name"], "ev": t["ev"], "market": t.get("market"), "fair_odds": t.get("fair_odds")})
        out.sort(key=lambda x: -x["ev"])
        return out
    if sport in ("aleague", "liiga", "superrugby", "urc", "ahl", "czech", "del"):
        # A-League Men / Liiga (2026-11-24, user: "add a league and liiga to the site"): both fair on title odds (beat equal odds AND seed
        # history in both halves at the start of the playoffs; every-champion profiles context only). A top-3 team (the general rule),
        # EV >= +15%, <= +2500, before the first final. A-League also needs a top-2 ladder spot and opens only at 75% of the season
        # (bet_ok, build_footy): the premiers won 11/21 and the board is trusted from ~75%. Liiga: the model's #1 won 13/22 at the playoff start.
        # Super Rugby / URC / AHL (2026-11-24, user: "Super Rugby Pacific, dk" / "urc, dk" / "ahl, dk"): same rule (top 3, EV >= +15%,
        # <= +2500, regular season only -- never the untested preseason, never within the playoffs). All three fair; URC and AHL thin.
        # Czech Extraliga / DEL (2026-12-20, user: DraftKings screenshots, "yes" to adding both): fair over 25 title seasons each, same rule.
        for t in teams:
            p = _price_num(t.get("market"))
            ok = sport != "aleague" or (t.get("pos") or 99) <= 2   # only A-League needs a top-2 ladder spot (fixed 2026-11-24: URC/Super Rugby/AHL were wrongly held to it)
            if t.get("bet_ok") and ok and (t.get("ev") or 0) >= 15 and p is not None and p <= 2500:
                out.append({"name": t["name"], "ev": t["ev"], "market": t.get("market"), "fair_odds": t.get("fair_odds")})
        out.sort(key=lambda x: -x["ev"])
        return out
    if sport == "nwsl":
        # NWSL (2026-11-07) is NOT bet-able: knockout matches have been no better than "the home side advances" and the title a coin
        # flip since 2022. Odds exist only once the bracket is set, and EV only until the first playoff game (the user never bets within
        # the playoffs), so a value play needs a wide margin: 5/5 + EV >= +25% + price <= +2500.
        for t in teams:
            p = _price_num(t.get("market"))
            # bet_ok (2026-11-07): the frozen board keeps each card's EV vs the pre-playoff prices, but crowns no value play once a playoff game is played
            if t.get("bet_ok", True) and (t.get("score") or 0) >= 5 and (t.get("ev") or 0) >= 25 and p is not None and p <= 2500:
                out.append({"name": t["name"], "ev": t["ev"], "market": t.get("market"), "fair_odds": t.get("fair_odds")})
        out.sort(key=lambda x: -x["ev"])
        return out
    if sport == "cfl":
        # CFL (2026-11-06) is NOT bet-able (once four teams are left the model has been worse than a coin flip since 2017), so a value
        # play needs a WIDE margin: alive + EV >= +25% + price <= +2500 + 4/5 or better. Check injuries first (QB news moves CFL prices).
        for t in teams:
            p = _price_num(t.get("market"))
            if t.get("alive") and (t.get("score") or 0) >= 4 and (t.get("ev") or 0) >= 25 and p is not None and p <= 2500:
                out.append({"name": t["name"], "ev": t["ev"], "market": t.get("market"), "fair_odds": t.get("fair_odds")})
        out.sort(key=lambda x: -x["ev"])
        return out
    if sport == "chk":
        # College hockey (2026-11-10, user: "improve from weak to fair"): a value play only from March 1 until the first NCAA-tournament game (bet_ok),
        # a team in the board's top 5 by title odds (the champion was there at Mar 1 in 14 of 17 seasons, all 8 since 2018), EV >= +25% (a wide
        # margin: the #1 still wins only ~1 title in 6) at <= +2500. Never price-tested (no title-price history) -> small stakes.
        for t in sorted([t for t in teams if t.get("fair_pct")], key=lambda t: -t["fair_pct"])[:5]:
            p = _price_num(t.get("market"))
            if t.get("bet_ok") and (t.get("ev") or 0) >= 25 and p is not None and p <= 2500:
                out.append({"name": t["name"], "ev": t["ev"], "market": t.get("market"), "fair_odds": t.get("fair_odds")})
        out.sort(key=lambda x: -x["ev"])
        return out
    if sport == "wcvb":
        # Women's college volleyball (2026-12-20): small stakes, before the first NCAA-tournament match only (bet_ok). The engine's rule: a 5/5 team
        # priced longer than BOTH fair odds (blueprint and rating-only -- the 20% cap ties the top teams, the rating separates them), EV >= +10%
        # at <= +2500. Backtest (13 seasons, leave-one-out): at the bracket the champion was in the top 5 in 12 of 13; the #1 won only 2.
        # Never tested against prices (no title-price history; the books rarely list this market).
        for t in teams:
            p = _price_num(t.get("market"))
            if (t.get("bet_ok", True) and t.get("score") == 5 and (t.get("ev") or 0) >= 10 and p is not None and p <= 2500
                    and (t.get("alt_ev") or -1) >= 0):
                out.append({"name": t["name"], "ev": t["ev"], "market": t.get("market"), "fair_odds": t.get("fair_odds")})
        out.sort(key=lambda x: -x["ev"])
        return out
    if sport == "fcs":
        # FCS (2026-11-06) is PAPER: 10 of the 15 titles 2010-25 were North Dakota State (now FBS). If a screenshot is posted,
        # a value play must be 5/5 + EV >= +10% at <= +2500 + longer than the RATING-ONLY fair odds too (alt_ev >= 0) +
        # SRS top-15 (the soft-schedule check: Stephen F. Austin / Tarleton-type records). Not odds-backtested.
        for t in teams:
            p = _price_num(t.get("market"))
            if (t.get("bet_ok", True) and t.get("score") == 5 and (t.get("ev") or 0) >= 10 and p is not None and p <= 2500   # bet_ok: not within the playoffs
                    and (t.get("alt_ev") or -1) >= 0 and (t.get("srsrank") or 999) <= 15):
                out.append({"name": t["name"], "ev": t["ev"], "market": t.get("market"), "fair_odds": t.get("fair_odds")})
        out.sort(key=lambda x: -x["ev"])
        return out
    if sport == "nba":
        # NBA (2026-12-01, user: "switch"): the value play is the board's #1 by fair title odds at EV >= +10% and <= +2500 (like CFB's #1).
        # Price test vs real FanDuel prices every Monday before the playoffs, 2021-22..2025-26, $10 a bet (baseball-blueprint/study/
        # nba-price-test.py, 1,220 credits): this rule 55 bets / 17 won / +$834 (2021-23 +$653, 2023-26 +$181, no losing season; +$695..
        # +$1002 at EV 0-30%), backed all 5 champions; the old rule (biggest value in the top 3) 109 / 10 / +$35 (≈ breakeven).
        # 5 seasons, weekly bets on one team are correlated, index built on champions incl. these seasons -> some in-sample.
        top = max((t for t in teams if t.get("fair_pct")), key=lambda t: t["fair_pct"], default=None)
        p = _price_num(top.get("market")) if top else None
        if top and top.get("bet_ok", True) and (top.get("ev") or 0) >= 10 and p is not None and p <= 2500:
            out.append({"name": top["name"], "ev": top["ev"], "market": top.get("market"), "fair_odds": top.get("fair_odds")})
        return out
    if sport in ("cbb", "wcbb"):
        # College hoops has no trust reads. Value = the backtested shortlist (by fair title odds: men top-5 —
        # champion top-5 in 11/15; women top-3 — top-3 in 8/9) + EV >= +10% at <= +5000 (college futures run
        # longer than pro). Not odds-backtested (no historical college-hoops futures).
        n = 5 if sport == "cbb" else 3
        for t in sorted([t for t in teams if t.get("fair_pct")], key=lambda t: -t["fair_pct"])[:n]:
            p = _price_num(t.get("market"))
            if (t.get("ev") or 0) >= 10 and p is not None and p <= 5000:
                out.append({"name": t["name"], "ev": t["ev"], "market": t.get("market"), "fair_odds": t.get("fair_odds")})
        out.sort(key=lambda x: -x["ev"])
        return out
    for t in teams:
        if t.get("score", 0) < maxcat - 1: continue
        if (t.get("read") or {}).get("v") != "trust": continue
        if t.get("ev") is None or t["ev"] <= 0: continue
        p = _price_num(t.get("market"))
        if p is None or p > 2500: continue
        out.append({"name": t["name"], "ev": t["ev"], "market": t.get("market"), "fair_odds": t.get("fair_odds")})
    out.sort(key=lambda x: -x["ev"])
    return out

# (2026-12-27, user: "switch what provides the best accuracy") site tiers per board = the most accurate rule from the hidden-season tests
# (baseball-blueprint/study/improve-criteria-test.mjs; lowest log-loss among the rules that beat a coin flip over the play-off field in BOTH
# halves). The engines' every-champion lists stay in the chat commands; here the board's checks are replaced. tier 2 = "the next 2" as tested.
# CORRECTION the same day: these were the best of 52-62 rules on the SAME seasons. Picked without the season they are judged on, only URC's held in both
# halves -> the others show a "context only" note (CTXCK in index.html). A rule may lose that note only with a nested PASS (pro/nested-gate.mjs idea).
def _rank_checks(data, key, field_n, top, nxt, label, desc):
    T = [t for t in data["teams"] if t.get(key) is not None]
    for t in data["teams"]:
        r = t.get(key)
        t["q"] = [r is not None and r <= top, r is not None and r <= top + nxt]
        t["score"] = sum(t["q"]); t["vals"] = [f"#{r}" if r is not None else "—"] * 2
    data["cats"] = [f"{label} top {top}{desc}", f"{label} top {top + nxt}{desc}"]
    data["labels"] = [f"{label} top {top}", f"{label} top {top + nxt}"]

def site_tiers(name, data):
    T = data.get("teams") or []
    if not T: return
    if name in ("urc", "aleague"):   # URC: top half of the 8 play-off places by ladder (champion in it 15/17); A-League: top 2 of the 6 (18/21)
        top = 4 if name == "urc" else 2
        _rank_checks(data, "pos", 8 if name == "urc" else 6, top, 2, "Ladder", "")
    elif name == "superleague":   # top half (3) of the 6 play-off places by index (21/22)
        F = sorted([t for t in T if t.get("pos") and t["pos"] <= 6], key=lambda t: -(t.get("index") or 0))
        for t in T: t["_fr"] = None
        for i, t in enumerate(F): t["_fr"] = i + 1
        _rank_checks(data, "_fr", 6, 3, 2, "Index", " of the play-off places")
        for t in T: t.pop("_fr", None)
    elif name == "swissnl":   # the engine's 4 checks + rating >= 0.533; top tier = 4 of the 5 (8/8, ~1.6 teams a season)
        for t in T:
            ok = t.get("rtg") is not None and t["rtg"] >= 0.533
            t["q"] = list(t.get("q") or [])[:4] + [ok]; t["vals"] = list(t.get("vals") or [])[:4] + [f"{t['rtg']:+.2f}" if t.get("rtg") is not None else "—"]
            t["score"] = sum(t["q"])
        data["cats"] = list(data.get("cats") or [])[:4] + ["Rating ≥ +0.533"]; data["labels"] = list(data.get("labels") or [])[:4] + ["Rating"]
    # World Juniors: the engine's own 5 checks since 2026-12-29 (user: "can you add more criteria", then "yes"). From 12-27 it kept only goal diff + pre-tournament
    # rating; with goals for, regulation wins and top-5 rating back, the hidden champion still passes 30/31 and log-loss is lower in both halves
    # (1.322 v 1.416 | 1.625 v 1.644), ~3.7 teams v ~4.0. Medals / opponent-adjusted margin / worst game / best win did not help (pro/wjc-more-checks.mjs).
    elif name in ("nwsl", "cfl", "del"):   # one check kept / one new / one + the engine's own
        if name == "nwsl": keep = [3]   # goals against/game <= 1.09 (every champion; 8/8, ~3 teams a season)
        else: keep = None
        if keep is not None:
            for t in T:
                t["q"] = [t["q"][i] for i in keep]; t["vals"] = [t["vals"][i] for i in keep]; t["score"] = sum(t["q"])
            data["cats"] = [data["cats"][i] for i in keep]; data["labels"] = [data["labels"][i] for i in keep]
        elif name == "cfl":   # division place <= 2 (16/17, 4 teams)
            for t in T:
                try: pl = int(str((t.get("vals") or [None] * 4)[3]).strip())
                except (TypeError, ValueError): pl = None
                t["q"] = [pl is not None and pl <= 2]; t["vals"] = [str(pl) if pl else "—"]; t["score"] = sum(t["q"])
            data["cats"], data["labels"] = ["Division place ≤ 2"], ["Division place"]
        else:   # del: index >= 81.4 (the cutoff 80% of the 25 champions cleared; 20/25, ~2.6 teams) + (2026-12-29, user: "can you raise del to 5") four of the
            # engine's own every-champion checks. Hidden-season test: 5 of 5 = the same 20/25 and ~2.6 teams as the index alone, same log-loss in both halves
            # (1.918 | 1.117); tighter extra cutoffs were worse (pro/del-more-checks.mjs). They only spread the teams below the top tier.
            keep = [0, 1, 2, 4]   # goals for, rating, regulation wins, away pts% (home pts% left out)
            data["cats"] = ["Index ≥ 81.4"] + [data["cats"][i] for i in keep]; data["labels"] = ["Index"] + [data["labels"][i] for i in keep]
            for t in T:
                ok = t.get("index") is not None and t["index"] >= 81.4
                t["q"] = [ok] + [t["q"][i] for i in keep]; t["vals"] = [f"{t['index']:.1f}" if t.get("index") is not None else "—"] + [t["vals"][i] for i in keep]; t["score"] = sum(t["q"])

def signal_status(sport, gp):
    trust, firm = SIGNAL_THRESH[sport]
    if sport == "ecc":   # (2026-12-14) tested only after the pools (beat both baselines both halves); before them it lost the 2nd half
        if gp >= trust:
            return {"status": "trust", "emoji": "🟢", "label": "Trust the board",
                    "note": "Pools done — the tested checkpoint (the model's #1 won 7 of 18 from here, the champion averaged #2.5). Value plays until the round of 16."}
        return {"status": "early", "emoji": "🔴", "label": "Too early",
                "note": f"{gp} of 4 pool games in. Before the pools finish the model lost to last season's finish in recent years (Leinster, the favourite 2021-24, lost all four) — shortlist only."}
    if sport == "ehfcl":   # (2026-12-20) handball Champions League: tested fair from a quarter of the groups on, but thin and the 2026-27 format is new
        if gp >= trust:
            return {"status": "trust", "emoji": "🟢", "label": "Main round done", "note": "The quarter-finalists are set — the tested checkpoint (the model's #1 won 6 of 14 from here, the champion was in the top 3 in 8). Value plays until the first quarter-final, small stakes."}
        if gp >= firm:
            return {"status": "firming", "emoji": "🟡", "label": "Firming up", "note": f"{gp} of 14 games in. Shortlist only until the main round ends (Mar 4): the format is new this season and the ratings see only Champions League results, not transfers or injuries."}
        return {"status": "early", "emoji": "🔴", "label": "Too early", "note": f"{gp} of 14 games in — the ratings still lean on past seasons."}
    if sport == "uel":   # (2026-12-20) Europa League: strong before and during the league phase, only a tie with the plain rating at the knockouts
        if gp >= trust:
            return {"status": "trust", "emoji": "🟢", "label": "League phase done", "note": "The knockout field is set — the tested checkpoint (the model's #1 won 6 of 22 from here). One of the thinnest boards: value plays until the first knockout tie, smallest stakes."}
        if gp >= firm:
            return {"status": "firming", "emoji": "🟡", "label": "Firming up", "note": f"{gp} of 8 games in. Shortlist only until the league phase ends (Jan 28). Clubs from Croatia, Czechia, Poland, Serbia and Hungary are rated on European games alone, so their numbers are rough."}
        return {"status": "early", "emoji": "🔴", "label": "Too early", "note": "The league phase hasn't started."}
    if sport == "wjc":   # (2026-12-14) a tournament: the pre-tournament board is a tested checkpoint (fair), the after-groups board the sharper one
        if gp >= trust:
            return {"status": "trust", "emoji": "🟢", "label": "Trust the board",
                    "note": "Group stage done — the sharpest tested point (the model's #1 won 18 of 31 from here). The knockouts start now, so the bet window is closed."}
        return {"status": "firming", "emoji": "🟡", "label": "Firming up",
                "note": (f"{gp} of 4 group games in. " if gp else "Before the tournament. ") + "Ratings come from past World Juniors (tested: beat simple baselines before a puck drops, #1 won 13 of 31); "
                        "they don't see this year's rosters. Sharper after the group stage."}
    if gp >= trust:
        return {"status": "trust", "emoji": "🟢", "label": "Trust the board",
                "note": f"{gp} games in — stats have stabilized, so the board is as reliable as it gets. Still a shortlist, not a lock."}
    if gp >= firm:
        return {"status": "firming", "emoji": "🟡", "label": "Firming up",
                "note": f"{gp} games in — directional, but records still carry schedule noise. Lean on point differential."}
    return {"status": "early", "emoji": "🔴", "label": "Too early",
            "note": f"only {gp} games — records are mostly schedule luck; don't bet the board on stats alone yet."}

def get(url, timeout=50):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (blueprint-dashboard)"})
    return json.load(urllib.request.urlopen(req, timeout=timeout))

def get_text(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (blueprint-dashboard)"})
    return urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "replace")

def ranks(items, key, reverse):
    order = sorted(items, key=lambda t: t[key], reverse=reverse)
    out, prev, r = {}, None, 0
    for i, t in enumerate(order):
        v = t[key]
        if v != prev:
            r, prev = i + 1, v
        out[t["name"]] = r
    return out

def norm(items, key, reverse):
    vals = [t[key] for t in items]
    lo, hi = min(vals), max(vals)
    out = {}
    for t in items:
        n = 50 if hi == lo else (t[key] - lo) / (hi - lo) * 100
        out[t["name"]] = n if reverse else 100 - n
    return out

def american(p):
    if p <= 0: return None
    if p < 1/501: return "+50000+"   # bottom-of-board teams: books cap around here, a 7-digit price is just noise
    return f"+{round(100*(1-p)/p)}" if p < 0.5 else f"-{round(100*p/(1-p))}"

BOOKS = {"fanduel": "FanDuel", "draftkings": "DraftKings", "betmgm": "BetMGM",   # the books the user bets at; BetMGM added 2026-12-09
         "williamhill_us": "Caesars", "fanatics": "Fanatics", "espnbet": "theScore Bet"}   # + these same day (user picked them); BetRivers REMOVED 2026-12-15 (user: "remove betrivers as a book")
# (user: "blend suggest this bet on fanduel but higher odds on betmgm", then "can any other books be added?"). With bookmakers= set the
# feed ignores regions; every 10 bookmakers cost one credit, so 7 books = still ONE credit a pull. espnbet = theScore Bet (formerly ESPN Bet).
# PER-BOARD BOOKS (2026-12-09, user: "go through each board and see which books carry their odds then add the books to that board
# refresh"): checked that day with every US book (regions us,us2). Caesars and Fanatics carried NO title futures on any board; offshore
# books (Bovada, BetOnline, LowVig) left out. MLB was in its offseason (no market) -> the full list until it can be checked.
SPORT_BOOKS = {
    "americanfootball_nfl_super_bowl_winner":     ["fanduel", "draftkings", "betmgm", "espnbet"],
    "americanfootball_ncaaf_championship_winner": ["fanduel", "draftkings", "betmgm"],
    "basketball_nba_championship_winner":         ["fanduel", "betmgm", "espnbet"],
    "basketball_ncaab_championship_winner":       ["fanduel", "betmgm", "espnbet"],
    "icehockey_nhl_championship_winner":          ["fanduel", "betmgm", "espnbet"],
}
_dec = lambda a: 1 + a / 100 if a > 0 else 1 + 100 / abs(a)

class Prices(dict):
    """{team: best American price}; .books = {team: {book: price}} for the cards (which book has the better number)."""
    books = {}

def fetch_futures(sport_key):
    """Title futures from FanDuel AND DraftKings (2026-11-16, user: "blueprints should pull odds from fanduel and draftkings" -- DraftKings
       had the Wild +1100 against FanDuel's +850). Returns ({team: the better of the two prices}, credits left); the per-book prices ride
       along as .books so each card can show both. Still one credit a pull (up to 10 bookmakers count as one region). {} if no key / error."""
    if not ODDS_KEY:
        return {}, None
    url = (f"https://api.the-odds-api.com/v4/sports/{sport_key}/odds/"
           f"?apiKey={ODDS_KEY}&regions=us&markets=outrights&oddsFormat=american&bookmakers={','.join(SPORT_BOOKS.get(sport_key, BOOKS))}")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "blueprint-dashboard"})
        resp = urllib.request.urlopen(req, timeout=40)
        remaining = resp.headers.get("x-requests-remaining")
        d = json.load(resp); per = {}
        for ev in d:
            for b in ev.get("bookmakers", []):
                if b["key"] not in BOOKS: continue
                for m in b.get("markets", []):
                    for o in m.get("outcomes", []): per.setdefault(o["name"], {})[BOOKS[b["key"]]] = o["price"]
        if not per: raise ValueError("no prices from any of the books in the feed")
        out = Prices({n: max(v.values(), key=_dec) for n, v in per.items()}); out.books = per
        return out, remaining
    except Exception as e:
        print(f"  odds pull failed ({sport_key}): {e}", file=sys.stderr)
        return {}, None

def with_books(matched, live, matcher):
    """Keep the per-book prices when a board renames the feed's teams: matched = {board name: best price}, matcher = the same renaming."""
    out = Prices(matched); per = {}
    for bk in BOOKS.values():
        for n, px in matcher({k: v[bk] for k, v in getattr(live, "books", {}).items() if bk in v}).items(): per.setdefault(n, {})[bk] = px
    out.books = per
    return out

DK_ASOF = {}   # board -> "Nov 16": the date of the DraftKings screenshot it used (main() puts it on the board as dk_asof)
# ---- pasted price files with BOTH books (2026-11-23, user: "in this scenario where i have to paste dk and fd odds ... i currently
# overwrite the odds when repasted"). A screenshot-priced board's file (data/<x>_book.json, mls_dk.json, wcbb_fd.json) may hold
#   {"books": {"FanDuel": {"date", "odds"}, "DraftKings": {"date", "odds"}}, "date", "book", "odds"}
# -- the site's Update prices box replaces only the book being pasted. The top-level date/book/odds stay filled in (best price per team,
# newest date) so older readers (the chat engines) keep working; old one-book files {date, book, odds} still load.
PASTED_FILE = {"wcbb": "wcbb_fd.json", "mls": "mls_dk.json", "fcs": "fcs_book.json", "wcvb": "wcvb_book.json", "chk": "chk_book.json", "cfl": "cfl_book.json",
               "nwsl": "nwsl_book.json", "afl": "afl_book.json", "nrl": "nrl_book.json", "superleague": "superleague_book.json",
               "euroleague": "euroleague_book.json", "nbl": "nbl_book.json", "aleague": "aleague_book.json", "liiga": "liiga_book.json", "ligamx": "ligamx_book.json", "superrugby": "superrugby_book.json", "urc": "urc_book.json", "ahl": "ahl_book.json", "swissnl": "swissnl_book.json", "czech": "czech_book.json", "del": "del_book.json", "wjc": "wjc_book.json", "ecc": "ecc_book.json", "ehfcl": "ehfcl_book.json", "uel": "uel_book.json"}
PASTED_BOOKS = {}   # file -> {"per": {team: {book: price}}, "dates": {book: "YYYY-MM-DD"}} for main() to put on the cards
def load_pasted(fname):
    """The builders' snapshot shape {date, book, odds}: odds = each team's best price over the books used, date = the newest of them.
       Books used = those <= 14 days old when any is; otherwise all of them (a board frozen for the playoffs prices against its last
       pre-playoff screenshots, whatever their age -- the builder checks that date itself)."""
    raw = json.load(open(os.path.join(DATA, fname), encoding="utf-8"))
    books = raw.get("books") or ({raw.get("book") or "DraftKings": {"date": raw.get("date"), "odds": raw.get("odds") or {}}} if raw.get("odds") else {})
    today, ok = datetime.date.today(), {}
    for b, e in books.items():
        try: d = datetime.date.fromisoformat(str(e.get("date"))[:10])
        except Exception: continue
        if e.get("odds"): ok[b] = (d, e["odds"])
    fresh = {b: v for b, v in ok.items() if (today - v[0]).days <= 14}
    use = fresh or ok
    if not use: return {}
    per = {}
    for b, (d, odds) in use.items():
        for team, px in odds.items():
            try: per.setdefault(team, {})[b] = int(px)
            except Exception: pass
    PASTED_BOOKS[fname] = {"per": per, "dates": {b: v[0].isoformat() for b, v in use.items()}}
    return {"date": max(v[0] for v in use.values()).isoformat(), "book": " / ".join(use), "source": raw.get("source"),
            "odds": {team: max(v.values(), key=_dec) for team, v in per.items()}}

def second_book(name, fd, names):
    """DraftKings prices from the user's screenshot, for the boards whose odds feed has FanDuel but no DraftKings title market (NHL, NBA,
       men's college hoops). 2026-11-16, user: "add the screenshot box for draftkings on nhl nba cbb". The site's box saves
       data/<name>_dk.json = {date, book, odds: {team: price}}; while it is <= 14 days old each team's DraftKings price joins its FanDuel
       one and the board uses the better of the two. Returns the merged Prices (fd unchanged if there is no fresh file)."""
    try:
        snap = json.load(open(os.path.join(DATA, f"{name}_dk.json"), encoding="utf-8")); d0 = datetime.date.fromisoformat(str(snap.get("date"))[:10])
    except Exception:
        return fd
    if not snap.get("odds") or not 0 <= (datetime.date.today() - d0).days <= 14: return fd
    out = Prices(fd); out.books = {k: dict(v) for k, v in getattr(fd, "books", {}).items()}
    for n in out: out.books.setdefault(n, {"FanDuel": out[n]})
    for n, px in match_book(names, snap["odds"]).items():
        out.books.setdefault(n, {})["DraftKings"] = px
        out[n] = max(out.books[n].values(), key=_dec)
    DK_ASOF[name] = f"{d0:%b} {d0.day}"
    return out

def fetch_game_lines(sport_key, book="fanduel"):
    """(2026-11-08, user: "pull prices from fanduel") upcoming games' moneylines + spreads from ONE book via the Odds API -- for the NFL
       tab's automatic weekly parlay (index.html wkpGames). The key stays server-side (the site is public). Cost: 2 credits a call
       (2 markets x 1 region). -> ({"book", "at", "games": [{home, away, commence, updated, ml: {team: price}, spread: {team: [point, price]}}]}, remaining)"""
    if not ODDS_KEY:
        return None, None
    url = (f"https://api.the-odds-api.com/v4/sports/{sport_key}/odds/?apiKey={ODDS_KEY}&regions=us&markets=h2h,spreads"
           f"&oddsFormat=american&bookmakers={book}")
    try:
        resp = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "blueprint-dashboard"}), timeout=40)
        rem = resp.headers.get("x-requests-remaining"); d = json.load(resp)
    except Exception as e:
        print(f"  game lines pull failed ({sport_key}): {e}", file=sys.stderr)
        return None, None
    games = []
    for ev in d or []:
        bk = next((b for b in ev.get("bookmakers", []) if b.get("key") == book), None)
        if not bk: continue
        g = {"home": ev.get("home_team"), "away": ev.get("away_team"), "commence": ev.get("commence_time"), "updated": bk.get("last_update"), "ml": {}, "spread": {}}
        for m in bk.get("markets", []):
            for o in m.get("outcomes", []):
                if m.get("key") == "h2h": g["ml"][o["name"]] = o.get("price")
                elif m.get("key") == "spreads": g["spread"][o["name"]] = [o.get("point"), o.get("price")]
        games.append(g)
    return {"book": {"fanduel": "FanDuel", "draftkings": "DraftKings"}.get(book, book), "at": now_iso(), "games": games}, rem

# ----------------------------------------------------------------------------- NFL
# (restored 2026-11-07: the Kalshi-removal commit 0c6fcff deleted this set along with fetch_kalshi, and every NFL build since crashed
#  with NameError -- the board sat frozen at the Nov 6 12:45Z data)
NFL_AFC = {"Baltimore Ravens","Cincinnati Bengals","Cleveland Browns","Pittsburgh Steelers","Buffalo Bills",
    "Miami Dolphins","New England Patriots","New York Jets","Houston Texans","Indianapolis Colts","Jacksonville Jaguars",
    "Tennessee Titans","Denver Broncos","Kansas City Chiefs","Las Vegas Raiders","Los Angeles Chargers"}

# Matchup-sim rating (2026-11-08, user: "what could improve the classic nfl" -> "yes if it helps"): each team starts from last season's
# points-per-game margin, regressed to 45%, worth 7 games; this season's games take over as they're played:
#   rtg = (7 * 0.45 * last season's PD/g + gp * this season's PD/g) / (7 + gp), win% = Phi(margin / 13.5) (data file "sig")
# Backtest (baseball-blueprint/matchup-lines-backtest.mjs nfl, 2,368 games 2015-25, weeks 4+, ESPN pre-game lines): log-loss on who won
# 0.6404 -> 0.6286 (2015-19) and 0.6453 -> 0.6372 (2020-25), straight-up 63.7% -> 64.2%; projected margins now match the size of real
# spreads (weeks 4-6 median 3.9 pts vs the old 7.5; books 3.5). The old raw PD/g needed SD 24.5 to stay calibrated.
# Classic TAKEs (early weeks = LEAN PASS) still lose: -8.4% -> -5.9% and -4.3% -> -2.0% per $1, but other settings near the best fit
# ranged -2% to -7%, so the betting gain is not proven. Settings picked by model accuracy on all seasons, not by betting results.
# Tried and NOT kept (helped one half, hurt the other, or both worse): shrink-only, opponent-adjusted SRS, recent-games weighting,
# blowout caps, a QB-change filter (nflverse starters), and betting the opening line (2023-25 openers).
NFL_MU_K, NFL_MU_R, NFL_MU_SD = 7, 0.45, 13.5

def nfl_standings(season):
    """{displayName: {stat: value, ..., "_id": espn team id}} from ESPN's NFL standings (regular season)."""
    d = get(f"https://cdn.espn.com/core/nfl/standings?xhr=1&season={season}")
    teams = {}
    def walk(o):
        if isinstance(o, dict):
            if isinstance(o.get("entries"), list):
                for e in o["entries"]:
                    nm = e.get("team", {}).get("displayName")
                    if nm and nm not in teams:
                        teams[nm] = {s.get("name"): s.get("value") for s in e.get("stats", [])}
                        teams[nm]["_id"] = str(e.get("team", {}).get("id", ""))
            for v in o.values(): walk(v)
        elif isinstance(o, list):
            for v in o: walk(v)
    walk(d)
    return teams

def nfl_prior_pdg():
    """Last season's final PD/g by team name and by ESPN id; {} if the pull fails (ratings then just shrink toward average)."""
    out = {}
    try:
        for nm, st in nfl_standings(YEAR - 1).items():
            g = sum(int(float(st.get(k, 0) or 0)) for k in ("wins", "losses", "ties"))
            if not g: continue
            v = (float(st.get("pointsFor", 0)) - float(st.get("pointsAgainst", 0))) / g
            out[nm] = v
            if st.get("_id"): out["#" + st["_id"]] = v
    except Exception as e:
        print(f"::warning::NFL last-season standings failed ({e}); matchup ratings use no prior", file=sys.stderr)
    return out

def nfl_mu_rating(pdg, gp, prior):
    return (NFL_MU_K * NFL_MU_R * prior + gp * pdg) / (NFL_MU_K + gp)

def build_nfl():
    teams = nfl_standings(YEAR)
    prior = nfl_prior_pdg()
    rows = []
    for nm, st in teams.items():
        try:
            w = int(float(st.get("wins", 0))); l = int(float(st.get("losses", 0))); ti = int(float(st.get("ties", 0)))
            pf = float(st.get("pointsFor", 0)); pa = float(st.get("pointsAgainst", 0))
        except Exception: continue
        g = w + l + ti
        if g == 0: continue
        pr = prior.get("#" + st.get("_id", ""), prior.get(nm, 0.0))
        rows.append({"name": nm, "conf": "AFC" if nm in NFL_AFC else "NFC",
            "rec": f"{w}-{l}" + (f"-{ti}" if ti else ""), "gp": g,
            "winpct": (w + 0.5 * ti) / g, "ppg": pf / g, "oppppg": pa / g,
            "ptdiff": pf - pa, "pdg": (pf - pa) / g, "mrtg": nfl_mu_rating((pf - pa) / g, g, pr)})
    rk_pd = ranks(rows, "ptdiff", True); rk_ppg = ranks(rows, "ppg", True); rk_opp = ranks(rows, "oppppg", False); rk_win = ranks(rows, "winpct", True)
    for t in rows:
        t["rk_pd"], t["rk_ppg"], t["rk_opp"], t["rk_win"] = rk_pd[t["name"]], rk_ppg[t["name"]], rk_opp[t["name"]], rk_win[t["name"]]
        t["q"] = [t["winpct"] >= 0.625, t["rk_pd"] <= 6, t["rk_ppg"] <= 10, t["rk_opp"] <= 10, t["pdg"] >= 5.0]
        t["score"] = sum(t["q"])
    npd = norm(rows, "ptdiff", True); npg = norm(rows, "pdg", True); no = norm(rows, "oppppg", False)
    nf = norm(rows, "ppg", True); nw = norm(rows, "winpct", True)
    for t in rows:
        t["index"] = round(npd[t["name"]]*.25 + npg[t["name"]]*.20 + no[t["name"]]*.20 + nf[t["name"]]*.20 + nw[t["name"]]*.15, 1)
    # NEW INDEX (2026-11-25, user: "improve the weakest ones"; study baseball-blueprint/study/improve-nfl-index.py, 24 champions 2002-25,
    # halves 2002-13 / 2014-25): index = 50 x game rating + 50 x Win%, each scaled 0-100 across the league. The game rating is the season
    # sim's own (SRS on capped margins + last season's final rating as an 8-game prior at half strength). Champion's average rank vs the
    # old index above: week 8 4.67 / 3.92 vs 6.17 / 4.33, week 12 4.33 / 3.83 vs 5.67 / 4.83, season end 4.08 / 3.58 vs 5.83 / 3.58;
    # top-3, top-5 and log-loss same or better in both halves at all three; picked on each half separately and in all 24 leave-one-
    # season-out folds out of 118 candidates. The one cell that got worse: #1 hits at season end 2014-25 (2 vs 4). Its form was chosen
    # after a first look at all 24 seasons -> a real but modest gain, biggest mid-season. The old index is kept only as the fallback
    # when the sim fails. Tested and not shipped: prior blends on the old index, SRS alone, re-cut criteria (all failed a half).
    nfl_new, nfl_post, nfl_adj, sim, RT = None, False, {}, None, {}
    try:
        nfl_adj = nfl_load_adjust()
        sim, nfl_post = nfl_season_odds(YEAR, adjust={k: v["pts"] for k, v in nfl_adj.items()}, ratings_out=RT)
    except Exception as e:
        sim = None
        print(f"  nfl season sim failed, index odds kept: {e}", file=sys.stderr)
    for t in rows: t["grt"] = RT.get(NFL_CODE.get(t["name"], ""))
    idx_model = "points"
    if sim and all(t["grt"] is not None for t in rows):
        ngr = norm(rows, "grt", True)
        for t in rows: t["index"] = round(ngr[t["name"]]*.50 + nw[t["name"]]*.50, 1)
        idx_model = "rating+win"
    for t in rows: t["read"] = team_read(t, "nfl", len(rows), 5)
    # fair odds: AFC/NFC split, cap 22%. Raised from 17% after a 16-season calibration backtest
    # (2010-2025): the model's #1 fair-odds team won the SB in 4/16 seasons (~25%), so a 17% cap
    # systematically UNDER-rated dominant favorites and made the model fade eventual champions
    # (e.g. 2025 Seattle: 17% fair vs the market's 20.4% = a wrong fade; at 22% it's correctly valued).
    # Champion IDENTIFICATION (categories/index) was already near-optimal -- reweighting it did NOT
    # survive split-half validation, and turnover differential did not help -- so the cap was the fix.
    # every team on the board gets a price: 0-1/5 teams join the pool at the bottom of the tier ladder
    # (it only shaves the pool's odds; the 2/5+ order and the cap are unchanged). Tail weights are set so
    # the below-pool teams hold ~5-8% combined -- champions almost never come from these tiers.
    pool = list(rows)
    tm = {5:1.6,4:1.25,3:1.0,2:0.7,1:0.3,0:0.15}
    for cf in ("AFC","NFC"):
        cs = [t for t in pool if t["conf"] == cf]; tot = sum((max(t["index"], 5)**3)/1e5*tm[t["score"]] for t in cs)
        for t in cs: t["_pc"] = ((max(t["index"], 5)**3)/1e5*tm[t["score"]]) / tot if tot else 0
    for t in pool: t["p"] = t.get("_pc", 0) * 0.5
    cap_odds(pool, 0.22)
    # NEW ODDS (2026-11-10, user: "bring nfl from fair to strong, dont stop until you do"; study baseball-blueprint/nfl-strong.py, 2002-25):
    # a season simulation -- game rating = SRS on point margins (capped 21, home field removed) + last season's final rating x0.5 as an 8-game prior;
    # P(home) = logistic(0.14 x rating gap + 0.2); the rest of the schedule simulated, seeded (division winners, wild cards), then the playoffs
    # with byes and reseeding. Super Bowl log-loss vs the index odds above, BOTH halves (2002-13 / 2014-25): week 6 2.68/2.49 vs 2.74/2.80, week 9
    # 2.38/2.21 vs 2.76/2.37, week 12 2.74/2.22 vs 2.95/2.56, week 15 2.83/2.18 vs 3.14/2.41, at the playoffs 2.35/1.99 vs 2.73/2.17 (field only);
    # champion's average rank #3.6 vs #5.0, #1 won 6/24 vs 3/24. vs FanDuel 2021-25 it is closer than the index at most checkpoints but still
    # BEHIND the market at every one (e.g. pre-playoff 2.27 vs 2.11) -> fair, not strong. Tested and NOT added: EPA margins, recency, the Read in
    # the odds, a backup-QB penalty (helps single games, not Super Bowl odds).
    # 2026-11-11: NFL tiebreakers in the simulation + the manual adjustment file data/nfl_adjust.json (see nfl_season_odds / nfl_load_adjust)
    avail_on = False
    if sim:   # the sim ran above (the index needs its rating)
        av = nfl_availability(YEAR)   # starter availability (see nfl_availability): odds x avail^2 inside each conference
        if av and all(c in av for c in sim):
            afc = {c for d, v in NFL_DIVS.items() if d.startswith("AFC") for c in v.split()}; adj = {}
            for conf in (True, False):
                cs = [c for c in sim if (c in afc) == conf]; tot = sum(sim[c] for c in cs); w = {c: sim[c] * max(av[c], .05) ** NFL_AVAIL_K for c in cs}; z = sum(w.values())
                for c in cs: adj[c] = tot * w[c] / z if z else sim[c]
            sim = adj; avail_on = True
        for t in rows: t["avail"] = round(av[NFL_CODE[t["name"]]], 3) if av and NFL_CODE.get(t["name"]) in av else None
        for t in pool: t["p"] = sim.get(NFL_CODE.get(t["name"], ""), 0.0)
        for t in pool: t["fair_odds"] = american(t["p"]) if t.get("p") else None
        nfl_new = "season sim"
    fd, rem = fetch_futures("americanfootball_nfl_super_bowl_winner")
    attach(rows, pool, fd)
    pred = make_prediction(rows, 5)
    rows.sort(key=lambda t: (-t["score"], -t["index"]))
    # this week's FanDuel game lines for the weekly parlay card (2 credits; NFL months only -- Sep to mid-Feb)
    lines, rem2 = fetch_game_lines("americanfootball_nfl") if (datetime.date.today().month >= 9 or datetime.date.today().month <= 2) else (None, None)
    if rem2 is not None: rem = rem2   # the later pull's count is the current one
    return {"sport": "NFL", "season": f"{YEAR}", "generated": now_iso(), "odds_remaining": rem, "prediction": pred, "game_lines": lines,
            "odds_model": nfl_new, "index_model": idx_model, "avail_on": avail_on, **({"window_closed": True, "stage": "playoffs"} if nfl_post else {}),
            "manual_adjust": [{"team": next((n for n, c in NFL_CODE.items() if c == k), k), **v} for k, v in sorted(nfl_adj.items())] if nfl_new else [],
            "sig": NFL_MU_SD,   # matchup SD that goes with the prior-blended rtg (index.html's MU_SD.nfl 24.5 = the old raw-PD/g fallback)
            "gp_min": min(t["gp"] for t in rows), "gp_max": max(t["gp"] for t in rows),
            "season_pct": season_pct(rows, "nfl"),
            "cats": ["Win% ≥.625", "Pt Diff top-6", "PPG top-10", "Opp PPG top-10", "PD/g ≥+5"],
            "labels": ["Win%", "Pt Diff", "PPG", "Opp PPG", "PD/g"],
            "teams": [nfl_row(t) for t in rows]}

NFL_CODE = {"Arizona Cardinals": "ARI", "Atlanta Falcons": "ATL", "Baltimore Ravens": "BAL", "Buffalo Bills": "BUF", "Carolina Panthers": "CAR",
    "Chicago Bears": "CHI", "Cincinnati Bengals": "CIN", "Cleveland Browns": "CLE", "Dallas Cowboys": "DAL", "Denver Broncos": "DEN", "Detroit Lions": "DET",
    "Green Bay Packers": "GB", "Houston Texans": "HOU", "Indianapolis Colts": "IND", "Jacksonville Jaguars": "JAX", "Kansas City Chiefs": "KC",
    "Las Vegas Raiders": "LV", "Los Angeles Chargers": "LAC", "Los Angeles Rams": "LA", "Miami Dolphins": "MIA", "Minnesota Vikings": "MIN",
    "New England Patriots": "NE", "New Orleans Saints": "NO", "New York Giants": "NYG", "New York Jets": "NYJ", "Philadelphia Eagles": "PHI",
    "Pittsburgh Steelers": "PIT", "San Francisco 49ers": "SF", "Seattle Seahawks": "SEA", "Tampa Bay Buccaneers": "TB", "Tennessee Titans": "TEN",
    "Washington Commanders": "WAS"}
NFL_DIVS = {"AFC East": "BUF MIA NE NYJ", "AFC North": "BAL CIN CLE PIT", "AFC South": "HOU IND JAX TEN", "AFC West": "DEN KC LV LAC",
            "NFC East": "DAL NYG PHI WAS", "NFC North": "CHI DET GB MIN", "NFC South": "ATL CAR NO TB", "NFC West": "ARI LA SF SEA"}
NFL_SIM = {"cap": 21, "prior_games": 8, "prior_keep": 0.5, "scale": 0.14, "home": 0.2, "sims": 50000, "tiebreak": "nfl"}
def nfl_official_seeds(year):
    """{conference: {seed: nflverse code}} for seeds 1-7 from ESPN's standings (playoffSeed). Only meaningful once the regular season is over."""
    fix = {"LAR": "LA", "WSH": "WAS"}; out = {}
    for c in get(f"https://site.api.espn.com/apis/v2/sports/football/nfl/standings?season={year}&seasontype=2")["children"]:
        d = {}
        for e in c["standings"]["entries"]:
            sd = next((x.get("value") for x in e["stats"] if x.get("name") == "playoffSeed"), None); ab = e["team"]["abbreviation"]
            if sd and 1 <= int(sd) <= 7: d[int(sd)] = fix.get(ab, ab)
        out[c["abbreviation"]] = d
    teams = {t for v in NFL_DIVS.values() for t in v.split()}
    if set(out) != {"AFC", "NFC"} or any(sorted(d) != [1, 2, 3, 4, 5, 6, 7] or not set(d.values()) <= teams for d in out.values()): raise ValueError(f"bad seeds {out}")
    return out
def nfl_load_adjust(path=None, today=None):
    """Manual rating adjustments (2026-11-11, user: "yes put it on the site"): data/nfl_adjust.json, hand-edited, e.g.
    {"KC": {"pts": -4.5, "until": "2026-12-15", "note": "QB out"}}. Key = team code (KC) or full name; pts = points added to the team's rating
    (negative = worse), limited to +/-10; a row is ignored after its `until` date (a row without one never expires). The box scores cannot
    see a quarterback injury until the losses arrive; this is the user's judgment and is NOT backtested, so the site shows a notice while one is active.
    Returns {code: {"pts", "until", "note"}}."""
    path = path or os.path.join(HERE, "data", "nfl_adjust.json"); today = today or datetime.date.today().isoformat()
    try: raw = json.load(open(path, encoding="utf-8"))
    except Exception: return {}
    codes = set(NFL_CODE.values()); byname = {k.lower(): v for k, v in NFL_CODE.items()}; out = {}
    for k, v in (raw.items() if isinstance(raw, dict) else []):
        code = k.upper() if k.upper() in codes else byname.get(str(k).lower())
        try: pts = float(v.get("pts", 0)) if isinstance(v, dict) else None
        except Exception: pts = None
        if not code or not pts or str(v.get("until") or "9999-12-31") < today: continue
        out[code] = {"pts": max(-10.0, min(10.0, pts)), "until": v.get("until"), "note": str(v.get("note") or "")[:120]}
    return out
def nfl_season_odds(year, through_week=None, games_csv=None, seed=7, sims=None, tiebreak=None, adjust=None, ratings_out=None):
    """({nflverse code: P(win the Super Bowl)}, playoffs_started) from the season simulation (see build_nfl). Data: nflverse games.csv
    (scores + the remaining schedule). through_week: score only games up to that week (backtests). adjust: {code: points} added to the ratings.
    REWRITTEN 2026-11-11 (audit: baseball-blueprint/nfl-audit.py; user: "yes put it on the site") -- the rating and the win model are unchanged:
    * vectorized with numpy: 50,000 runs in ~1.5 s (the old Python loop did 10,000); same odds within simulation noise on the old rule (audit `equiv`)
    * tiebreak "nfl": wins -> head-to-head among the tied clubs -> division record (division title) / conference record -> strength of victory ->
      point differential -> coin. The old rule ("pd": wins -> point differential) reproduced the real playoff field in 10 of 24 seasons and the exact
      seeds in 2; this one 17 and 13 (common games and the multi-club restart are not modelled). Super Bowl log-loss, 2002-13 / 2014-25, old -> new:
      week 6 2.703/2.496 -> 2.664/2.507, week 9 2.415/2.208 -> 2.411/2.220, week 12 2.703/2.204 -> 2.643/2.206, week 15 2.774/2.189 -> 2.672/2.141
      (older half better everywhere; newer half within noise through week 12, better at week 15).
    Tested in the same audit and NOT changed: the exact SRS solve (worse: 0.6247/0.6402 vs 0.6244/0.6383 game log-loss), a fixed home edge (no gain),
    the prior inside the solve (games better, Super Bowl odds worse in the older half)."""
    import csv, io
    import numpy as np
    C = NFL_SIM; sims = sims or C["sims"]; tiebreak = tiebreak or C["tiebreak"]
    rows = list(csv.DictReader(io.StringIO(games_csv if games_csv is not None else get_text("https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv", timeout=60))))
    num = lambda x: float(x) if x not in ("", "NA", None) else None
    reg = lambda y: [g for g in rows if int(g["season"]) == y and g["game_type"] == "REG"]
    scored = lambda g: num(g["home_score"]) is not None and num(g["away_score"]) is not None
    cur = reg(year); prev = [g for g in reg(year - 1) if scored(g)]
    isp = lambda g: scored(g) and (through_week is None or int(g["week"]) <= through_week)
    played = [g for g in cur if isp(g)]; left = [g for g in cur if not isp(g)]
    post = through_week is None and any(int(g["season"]) == year and g["game_type"] != "REG" and scored(g) for g in rows)
    def srs(G):
        if not G: return {}
        nn = [g for g in G if g.get("location") != "Neutral"]; hfa = sum(num(g["home_score"]) - num(g["away_score"]) for g in nn) / max(1, len(nn))
        T = {}
        for g in G:
            m = max(-C["cap"], min(C["cap"], num(g["home_score"]) - num(g["away_score"]) - (0 if g.get("location") == "Neutral" else hfa)))
            T.setdefault(g["home_team"], []).append((g["away_team"], m)); T.setdefault(g["away_team"], []).append((g["home_team"], -m))
        R = {t: 0.0 for t in T}
        for _ in range(60):
            N = {t: 0.5 * R[t] + 0.5 * sum(m + R[o] for o, m in L) / len(L) for t, L in T.items()}
            mu = sum(N.values()) / len(N); R = {t: v - mu for t, v in N.items()}
        return R
    Rp, Rc = srs(prev), srs(played)
    teams = sorted(t for d in NFL_DIVS.values() for t in d.split()); ix = {t: i for i, t in enumerate(teams)}; n = len(teams)
    ng = {t: 0 for t in teams}
    for g in played: ng[g["home_team"]] = ng.get(g["home_team"], 0) + 1; ng[g["away_team"]] = ng.get(g["away_team"], 0) + 1
    R = {t: (ng[t] * Rc.get(t, 0.0) + C["prior_games"] * C["prior_keep"] * Rp.get(t, 0.0)) / (ng[t] + C["prior_games"]) + float((adjust or {}).get(t, 0.0)) for t in teams}
    # ---- arrays
    dname = sorted(NFL_DIVS); div = np.zeros(n, int); conf = np.zeros(n, int)
    for d, v in NFL_DIVS.items():
        for t in v.split(): div[ix[t]] = dname.index(d); conf[ix[t]] = 0 if d.startswith("AFC") else 1
    if ratings_out is not None: ratings_out.update(R)   # (2026-11-25) the game rating per team code, for the board's index
    r = np.array([R[t] for t in teams]); gap = r[:, None] - r[None, :]
    Ph = 1 / (1 + np.exp(-(C["scale"] * gap + C["home"]))); Pn = 1 / (1 + np.exp(-C["scale"] * gap))
    w0 = np.zeros(n); pd0 = np.zeros(n); W0 = np.zeros((n, n))
    for g in played:
        i, j = ix[g["home_team"]], ix[g["away_team"]]; hs, as_ = num(g["home_score"]), num(g["away_score"]); res = 1.0 if hs > as_ else 0.5 if hs == as_ else 0.0
        w0[i] += res; w0[j] += 1 - res; pd0[i] += hs - as_; pd0[j] -= hs - as_; W0[i, j] += res; W0[j, i] += 1 - res
    gh = np.array([ix[g["home_team"]] for g in left], int); ga = np.array([ix[g["away_team"]] for g in left], int); G = len(left)
    gp = np.array([(Pn if g.get("location") == "Neutral" else Ph)[ix[g["home_team"]], ix[g["away_team"]]] for g in left])
    # Regular season over -> the OFFICIAL seeds (2026-11-10, baseball-blueprint/strong-swarm/nfl/t1_seeds.py): pre-playoff Super Bowl log-loss
    # 2002-13 / 2014-25 2.403/2.126 with the old tiebreak -> 2.358/1.987 on the real seeds (what the nfl-strong.py study scored).
    fixed = None
    if cur and not left and through_week is None:
        try: s_ = nfl_official_seeds(year); fixed = [np.array([ix[s_[c][k]] for k in range(1, 8)]) for c in ("AFC", "NFC")]
        except Exception as e: print(f"  nfl official seeds unavailable, tiebreak rule kept: {e}", file=sys.stderr)
    # ---- simulation, 10,000 seasons at a time
    rng = np.random.default_rng(seed); title = np.zeros(n)
    same_div = div[:, None] == div[None, :]; same_conf = conf[:, None] == conf[None, :]
    Hm = np.zeros((G, n)); Am = np.zeros((G, n)); Hm[np.arange(G), gh] = 1; Am[np.arange(G), ga] = 1
    gdiv = same_div[gh, ga].astype(float); gconf = same_conf[gh, ga].astype(float); dw0 = (W0 * same_div).sum(1); cw0 = (W0 * same_conf).sum(1)
    for c0 in range(0, sims, 10000):
        m = min(10000, sims - c0); ar = np.arange(m)
        HW = (rng.random((m, G)) < gp).astype(np.float64); AW = 1 - HW                 # every remaining game, every run
        w = w0 + HW @ Hm + AW @ Am; jit = rng.random((m, n))                           # wins; one coin per team per run
        if tiebreak == "pd": dkey = w * 1e4 + pd0 + 2000 + jit
        else:
            dw = dw0 + (HW * gdiv) @ Hm + (AW * gdiv) @ Am; cw = cw0 + (HW * gconf) @ Hm + (AW * gconf) @ Am      # division / conference wins
            Wt = np.broadcast_to(W0, (m, n, n)).copy()                                 # Wt[run, i, j] = i's wins over j
            for g in range(G): Wt[:, gh[g], ga[g]] += HW[:, g]; Wt[:, ga[g], gh[g]] += AW[:, g]
            eq = w[:, :, None] == w[:, None, :]; net = Wt - Wt.transpose(0, 2, 1)
            tail = np.round((Wt * w[:, None, :]).sum(2) / np.maximum(w, 0.5), 2) * 5e3 + pd0 + 2000 + jit      # strength of victory, point diff, coin (< 1e5)
            dkey = ((((2 * w) * 32 + 2 * (Wt * (eq & same_div)).sum(2)) * 32 + 2 * dw) * 32 + 2 * cw) * 1e5 + tail   # division title
        champs = []
        for cf in (0, 1):
            if fixed is not None: sd = np.broadcast_to(fixed[cf], (m, 7))
            else:
                winners = np.stack([idx[np.argmax(dkey[:, idx], axis=1)] for idx in (np.where(div == d)[0] for d in sorted(set(div[conf == cf])))], 1)
                cidx = np.where(conf == cf)[0]; isw = (cidx[None, None, :] == winners[:, :, None]).any(1)
                if tiebreak == "pd": sk = np.take_along_axis(dkey, winners, 1); rest = dkey[:, cidx].copy()
                else:   # seeds 1-4 among the division winners, then the wild cards among the rest: wins, net head-to-head vs the tied clubs, conference record
                    ww = np.take_along_axis(w, winners, 1); netw = net[ar[:, None, None], winners[:, :, None], winners[:, None, :]]
                    sk = (((2 * ww) * 64 + (2 * (netw * (ww[:, :, None] == ww[:, None, :])).sum(2) + 32)) * 32 + 2 * np.take_along_axis(cw, winners, 1)) * 1e5 + np.take_along_axis(tail, winners, 1)
                    wc_ = w[:, cidx]; eqr = (wc_[:, :, None] == wc_[:, None, :]) & ~isw[:, :, None] & ~isw[:, None, :]
                    rest = (((2 * wc_) * 64 + (2 * (net[:, cidx][:, :, cidx] * eqr).sum(2) + 32)) * 32 + 2 * cw[:, cidx]) * 1e5 + tail[:, cidx]
                winners = np.take_along_axis(winners, np.argsort(-sk, axis=1), 1); rest[isw] = -1e18
                sd = np.concatenate([winners, cidx[np.argsort(-rest, axis=1)[:, :3]]], 1)   # (runs, 7) team by seed
            def play(sa, sb): return np.where(rng.random(m) < Ph[sd[ar, sa], sd[ar, sb]], sa, sb)   # seed position sa hosts sb
            full = lambda v: np.full(m, v)
            wl = np.stack([play(full(1), full(6)), play(full(2), full(5)), play(full(3), full(4))], 1); wl.sort(axis=1)
            a1 = play(full(0), wl[:, 2]); a2 = play(wl[:, 0], wl[:, 1])                # reseeding: the 1 seed hosts the worst seed left
            champs.append(sd[ar, play(np.minimum(a1, a2), np.maximum(a1, a2))])
        a, b = champs; title += np.bincount(np.where(rng.random(m) < Pn[a, b], a, b), minlength=n)   # Super Bowl: neutral site
    return {t: title[i] / sims for i, t in enumerate(teams)}, post

# NFL STARTER AVAILABILITY (2026-11-27, user: "something similar for nfl" -> "yes" add it). Each team's top 22 = its top 11 offense
# (one QB) + top 11 defense by snap share per game (this season + last, 4+ games), among players who played for the team this season or are
# on its injury list now (injured reserve / PUP / non-football injury) with last-season snaps. avail = games played / team games possible,
# counted from week 1 for last season's players, else from their first game for the team. Super Bowl odds x avail^2, re-normalised inside
# each conference (conference total kept). Test: baseball-blueprint/study/nfl-avail-test.py (S22b; nflverse snap counts 2013-2025, the
# site's own 50,000-run sim at every week): better weekly / playoff-start / 75%-of-season log-loss in BOTH halves (2013-19: 2.140->2.131,
# 1.701->1.678, 1.886->1.860; 2020-25: 2.642->2.552, 2.286->2.190, 2.441->2.357), no added week-to-week movement, 200-shuffle control
# passed 1/200 (nfl-avail-control.py). QB availability alone FAILED (champions won without their QB in 2015-17). Leaving out starters on
# IR all season tested worse (nfl-avail-rule.py), so they count. On any failure the board runs without it (avail_on false).
NFL_AVAIL_K = 2
_NFL_INJ = {"RES", "PUP", "NON"}
def nfl_availability(year):
    """{nflverse team code: avail 0-1} for the current regular season, or {} on any failure."""
    try:
        import io as _io
        import pandas as pd
        fx = {"OAK": "LV", "SD": "LAC", "STL": "LA"}
        rel = "https://github.com/nflverse/nflverse-data/releases/download"
        def csv_(url, **kw):
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (blueprint-dashboard)"})
            return pd.read_csv(_io.BytesIO(urllib.request.urlopen(req, timeout=120).read()), low_memory=False, **kw)
        cur = csv_(f"{rel}/snap_counts/snap_counts_{year}.csv"); prv = csv_(f"{rel}/snap_counts/snap_counts_{year - 1}.csv")
        ros = csv_(f"{rel}/weekly_rosters/roster_weekly_{year}.csv", usecols=["team", "position", "status", "full_name", "pfr_id", "week", "game_type"])
        for d in (cur, prv, ros): d["team"] = d.team.map(lambda t: fx.get(t, t))
        cur = cur[(cur.game_type == "REG") & cur.pfr_player_id.notna()].sort_values("week"); prv = prv[prv.pfr_player_id.notna()].sort_values("week")
        ros = ros[(ros.game_type == "REG") & ros.pfr_id.notna()]
        if cur.empty: return {}
        snapwk = cur.groupby("team").week.agg(lambda x: sorted(set(x))).to_dict()
        g = cur.groupby("pfr_player_id"); pl = pd.DataFrame({"team": g.team.last(), "pos": g.position.last()})
        tw = cur.groupby(["pfr_player_id", "team"]).week.agg(lambda x: set(x))
        prev_team = prv.groupby("pfr_player_id").team.last().to_dict()
        cols = ["pfr_player_id", "offense_snaps", "defense_snaps", "offense_pct", "defense_pct"]
        agg = pd.concat([cur[cols], prv[cols]]).groupby("pfr_player_id").agg(os_=("offense_snaps", "sum"), ds_=("defense_snaps", "sum"),
                                                                          op=("offense_pct", "mean"), dp=("defense_pct", "mean"), n=("offense_pct", "size"))
        last = ros.sort_values("week").groupby("pfr_id").last()
        extra = last[last.status.isin(_NFL_INJ) & ~last.index.isin(pl.index) & last.index.isin(agg.index)]
        pl = pd.concat([pl, pd.DataFrame({"team": extra.team, "pos": extra.position})]).join(agg, how="inner")
        pl = pl[pl.n >= 4].copy(); pl["side"] = (pl.os_ >= pl.ds_).map({True: "O", False: "D"}); pl["val"] = pl.op.where(pl.side == "O", pl.dp)
        out = {}
        for t, sub in pl.groupby("team"):
            wk = snapwk.get(t)
            if not wk: continue
            off = sub[sub.side == "O"].sort_values("val", ascending=False); qbs = off.index[off.pos == "QB"]
            if len(qbs): off = off[(off.pos != "QB") | (off.index == qbs[0])]
            top = pd.concat([off.head(11), sub[sub.side == "D"].nlargest(11, "val")]); p_ = n_ = 0
            for pid, r in top.iterrows():
                mine = tw.get((pid, t), set())
                first = wk[0] if (prev_team.get(pid) == t or not mine) else min(mine)
                poss = [w for w in wk if w >= first]; p_ += sum(w in mine for w in poss); n_ += len(poss)
            if n_: out[t] = p_ / n_
        return out
    except Exception as e:
        print(f"  nfl availability skipped: {e}", file=sys.stderr)
        return {}

def nfl_row(t):
    return {"name": t["name"], "conf": t["conf"], "rec": t["rec"], "score": t["score"], "index": t["index"],
        "q": [bool(x) for x in t["q"]],
        "vals": [f"{t['winpct']:.3f}", f"{t['ptdiff']:+.0f} #{t['rk_pd']}", f"{t['ppg']:.1f} #{t['rk_ppg']}",
                 f"{t['oppppg']:.1f} #{t['rk_opp']}", f"{t['pdg']:+.1f}"],
        "rtg": round(t['mrtg'], 1),   # matchup rating: last season's PD/g as a 7-game prior (see NFL_MU_*)
        "fair_pct": round(t["p"]*100, 1) if t.get("p") else None, "fair_odds": t.get("fair_odds"),
        "market": t.get("market"), "books": t.get("books"), "ev": t.get("ev"), "verdict": t.get("verdict"), "read": t.get("read"), "avail": t.get("avail")}

# ----------------------------------------------------------------------------- CFB
def build_cfb():
    # 1) byteam stats
    bt = get(f"https://site.web.api.espn.com/apis/common/v3/sports/football/college-football/statistics/byteam?region=us&lang=en&contentorigin=espn&season={YEAR}&seasontype=2")
    pc = [c for c in bt["categories"] if c["name"] == "passing"][0]
    PI, YI = pc["names"].index("totalPointsPerGame"), pc["names"].index("yardsPerGame")
    stats = {}
    id2name = {str(t["team"]["id"]): t["team"]["displayName"] for t in bt["teams"]}
    for t in bt["teams"]:
        nm = t["team"]["displayName"]; own = opp = None
        for c in t["categories"]:
            if c.get("name") == "passing" and c.get("displayName") == "Own Passing": own = c["values"]
            if c.get("name") == "passing" and c.get("displayName") == "Opponent Passing": opp = c["values"]
        if own and opp and own[PI] is not None and opp[PI] is not None and opp[YI] is not None:
            stats[nm] = {"ppg": own[PI], "oppppg": opp[PI], "oppypg": opp[YI], "margin": own[PI] - opp[PI]}
    # 2) records / win%
    sd = get(f"https://cdn.espn.com/core/college-football/standings?xhr=1&season={YEAR}")
    recs, wp, conf = {}, {}, {}
    CFB_CONF = {"Southeastern": "SEC", "Big Ten": "B1G", "Big 12": "Big 12", "Atlantic Coast": "ACC", "Pac-12": "Pac-12", "FBS Independents": "Ind"}
    def walk(o):
        if isinstance(o, dict):
            stx = o.get("standings") if isinstance(o.get("standings"), dict) else None
            if stx and isinstance(stx.get("entries"), list):
                gname = o.get("name") or ""; tag = next((v for k, v in CFB_CONF.items() if k in gname), "G5")
                for e in stx["entries"]:
                    nm = e.get("team", {}).get("displayName"); ov = None
                    for x in e.get("stats", []):
                        if x.get("type") == "total" or x.get("name") == "overall": ov = x.get("displayValue")
                    if nm:
                        conf[nm] = tag
                        if ov and "-" in str(ov):
                            try:
                                w, l = [int(z) for z in ov.split("-")[:2]]; recs[nm] = ov; wp[nm] = w/(w+l) if w+l else 0
                            except Exception: pass
            for v in o.values(): walk(v)
        elif isinstance(o, list):
            for v in o: walk(v)
    walk(sd)
    # 3) scoreboards -> opponent lists (SOS) + game scores (SRS)
    opp_list, games = {}, []
    for wk in range(1, 17):
        try:
            d = get(f"https://site.api.espn.com/apis/site/v2/sports/football/college-football/scoreboard?dates={YEAR}&seasontype=2&week={wk}&groups=80&limit=300")
        except Exception: continue
        for e in d.get("events", []):
            try:
                c = e["competitions"][0]
                if not c.get("status", {}).get("type", {}).get("completed"): continue
                cs = c["competitors"]
                if len(cs) != 2: continue
                a, b = cs[0]["team"]["displayName"], cs[1]["team"]["displayName"]
                opp_list.setdefault(a, []).append(b); opp_list.setdefault(b, []).append(a)
                games.append((a, b, int(cs[0]["score"]), int(cs[1]["score"])))
            except Exception: continue
    srs = compute_srs(games, set(stats.keys()))
    # build teams
    teams = []
    for nm, s in stats.items():
        if nm not in recs: continue
        try:
            w, l = [int(x) for x in recs[nm].split("-")[:2]]
        except Exception: continue
        gp = w + l
        if gp == 0: continue
        ops = opp_list.get(nm, [])
        teams.append({"name": nm, "conf": conf.get(nm, "G5"), "rec": recs[nm], "gp": gp, "winpct": w/gp,
            "sos": sum(wp.get(x, 0.15) for x in ops)/len(ops) if ops else 0.30, **s})
    rp = ranks(teams, "ppg", True); ro = ranks(teams, "oppppg", False); ry = ranks(teams, "oppypg", False); rm = ranks(teams, "margin", True)
    for t in teams:
        t["rk_ppg"], t["rk_oppppg"], t["rk_oppypg"], t["rk_margin"] = rp[t["name"]], ro[t["name"]], ry[t["name"]], rm[t["name"]]
        t["q"] = [t["winpct"] >= 0.900, t["rk_ppg"] <= 15, t["rk_oppppg"] <= 10, t["rk_oppypg"] <= 10, t["rk_margin"] <= 5]
        t["score"] = sum(t["q"])
    nm_ = norm(teams, "margin", True); nw = norm(teams, "winpct", True); no = norm(teams, "oppppg", False)
    ny = norm(teams, "oppypg", False); npp = norm(teams, "ppg", True)
    for t in teams:
        t["index"] = round(nm_[t["name"]]*.30 + nw[t["name"]]*.20 + no[t["name"]]*.18 + ny[t["name"]]*.17 + npp[t["name"]]*.15, 1)
    avg = sum(t["sos"] for t in teams)/len(teams)
    srs_rank = {t: i+1 for i, (t, _) in enumerate(sorted(srs.items(), key=lambda kv: -kv[1]))}
    for t in teams:
        t["sosrank"] = sorted(teams, key=lambda x: -x["sos"]).index(t) + 1
        t["srsrank"] = srs_rank.get(t["name"], 999)
        t["srs"] = srs.get(t["name"], 0.0)
    for t in teams: t["read"] = team_read(t, "cfb", len(teams), 5)
    # fair odds: weight = index^3 * SOS^3 (NO tier multiplier), no cap since 2026-11-07 (see below). Backtested 2026-10-28 on all
    # 12 CFP-era seasons (2014-2025, rebuilt from game data via cfb-sos-backtest.mjs): dropping the
    # tier multiplier lifts the champion to the model's #1 fair-odds pick in 10/12 seasons (avg rank
    # 1.42), vs 8/12 (avg 1.83) with tier x index^3. The tier boost was docking elite 3/5 champions
    # (2020 Alabama #4->#1, 2024 Ohio State #2->#1) below less-complete 4-5/5 teams; index^3 already
    # rewards quality, so the extra tier weight was redundant and harmful. Robust across k=1-3 and
    # both SOS methods. Remaining misses: 2016 Clemson, 2019 LSU (genuinely low-index champions).
    pool = [t for t in teams if t["score"] >= 3]
    tot = sum((t["index"]**3)/1e5*(t["sos"]/avg)**3 for t in pool)
    for t in pool: t["p"] = ((t["index"]**3)/1e5*(t["sos"]/avg)**3) / tot if tot else 0
    for t in pool: t["mw"] = t["p"]   # 3/5+ weight: THE backtested order (10/12); the fair odds below also price the 2/5 tail
    # 2/5 teams are on the board too: price them at quarter weight. (FCS-to-FBS movers like 2026 North Dakota State
    # count: the NCAA dropped the 2-year postseason ban on 2026-06-24, so they are CFP-eligible in year one.)
    # They get a fair price but no mw, so the backtested ranking/pick above is untouched.
    tail = [t for t in teams if t["score"] == 2 and t.get("sos")]
    if tail and tot:
        tw = {t["name"]: 0.25*(t["index"]**3)/1e5*(t["sos"]/avg)**3 / tot for t in tail}
        scale = 1 / (1 + sum(tw.values()))
        for t in pool: t["p"] *= scale
        for t in tail: t["p"] = tw[t["name"]] * scale
        pool = pool + tail
    # 3) committee selection: a futures ticket is dead if the team misses the 12-team field, so once the CFP
    # committee has ranked teams, every weight (fair odds AND the mw pick order) is multiplied by P(make the field
    # | latest committee rank). Rates = how teams at each first-ranking rank finished (final top-12), 2014-25.
    # Backtest 2026-11-04 (board rebuilt from games before each season's first release, rates leave-one-season-out,
    # baseball-blueprint/cfb-firstcfp-backtest.mjs): champ top-3 7/12 -> 8/12, champ avg prob 20% -> 27%,
    # log-loss 2.20 -> 2.12, #1 pick unchanged 6/12. The one champion it hurt: 2014 Ohio State (first ranked #16).
    cfp, cfp_week, cfp_rel, cfp_n = fetch_cfp_ranks(id2name)
    if cfp:
        for t in pool:
            r = cfp.get(t["name"]); t["cfp"] = r; t["infield"] = cfp_infield(r, cfp_rel)
            t["p"] *= t["infield"]
            if t.get("mw"): t["mw"] *= t["infield"]
        tp = sum(t["p"] for t in pool); tm_ = sum(t.get("mw") or 0 for t in pool)
        for t in pool:
            t["p"] = t["p"] / tp if tp else 0
            if t.get("mw"): t["mw"] /= tm_
    # NO CAP (2026-11-07, cfb-blindspot-backtest.mjs --caps): the 24% cap made the board too cautious about its favourite -- at the
    # first committee release its #1 was priced 24% but won 4 of 12; uncapped it averages 38.7% and won 5 of 12. Removing it scored
    # better in both halves at every checkpoint (champion log-loss: first release 2.35 -> 2.10, every release 1.75 -> 1.55, final
    # ranking 1.46 -> 1.25). cap_odds(pool, 1.0) only sets the fair odds.
    cap_odds(pool, 1.0)
    fd, rem = fetch_futures("americanfootball_ncaaf_championship_winner")
    attach(teams, pool, fd, srs_rank)
    # the pick IS the backtested #1 (uncapped index x schedule) — not the cleanest-read team
    ranked = sorted([t for t in pool if t.get("mw")], key=lambda t: -t["mw"])
    if ranked:
        a = ranked[0]; odds = a.get("fair_odds")
        sel = f" Committee has it <b>#{a['cfp']}</b> ({round(a['infield']*100)}% to make the field)." if a.get("cfp") else ""
        pred = {"pick": a["name"], "why": f"<b>{a['name']}</b> is the pick — the model's #1 by index × schedule{' × playoff odds' if cfp else ''}{f' (fair {odds})' if odds else ''}, the order that picked 10 of 12 CFP champions.{sel} {a['read']['why']}"}
    else:
        pred = make_prediction(teams, 5)
    # HELD #1 (2026-11-09) for the value play (value_plays): rel_tops = the board's #1 at each committee release (recorded by the first
    # build after the release comes out, carried from the last data/cfb.json); held = how many releases in a row, up to the latest,
    # had today's #1 on top (0 if today's #1 is not the latest release's #1). Switched off (0) once a CFP game has been played.
    top = ranked[0]["name"] if ranked else None
    rel_tops, held = cfb_held(top, cfp_n, cfp_week)
    started, champ = cfb_cfp_status(id2name) if cfp_rel == "F" else (False, None)
    for t in teams: t["held"] = held if (t["name"] == top and not started) else 0
    teams.sort(key=lambda t: (-t["score"], -t["index"]))
    # gauntlet watch: SRS top-10 not in pool
    poolnames = {t["name"] for t in pool if t.get("mw")}
    gauntlet = [{"name": t, "srsrank": srs_rank[t]} for t, _ in sorted(srs.items(), key=lambda kv: -kv[1])[:10] if t not in poolnames]
    return {"sport": "CFB", "season": f"{YEAR}", "generated": now_iso(), "odds_remaining": rem, "prediction": pred,
            "gp_min": min(t["gp"] for t in teams), "gp_max": max(t["gp"] for t in teams),
            "season_pct": season_pct(teams, "cfb"),
            "cats": ["Win% ≥.900", "PPG top-15", "Opp PPG top-10", "Opp YPG top-10", "Margin top-5"],
            "labels": ["Win%", "PPG", "Opp PPG", "Opp YPG", "Margin"],
            "teams": [cfb_row(t) for t in teams if t["score"] >= 2], "gauntlet": gauntlet, "cfp_week": cfp_week,
            "rel_tops": rel_tops, "held_top": {"name": top, "releases": held} if top else None,
            **({"stage": "done" if champ else "playoffs", "window_closed": True, "champion": champ} if started else {}),
            "rtgs": {t["name"]: round(0.5 * t["margin"] + 0.5 * t.get("srs", 0.0), 1) for t in teams}}   # every FBS team, for the matchup sim

def cfb_row(t):
    sr = t["srsrank"]
    # Backtested champion band: every clean CFP champion was SRS top-6.
    srs_flag = "elite" if sr <= 6 else ("ok" if sr <= 15 else "mirage")
    return {"name": t["name"], "conf": t.get("conf"), "rec": t["rec"], "score": t["score"], "index": t["index"],
        "q": [bool(x) for x in t["q"]], "sosrank": t["sosrank"], "srsrank": sr,
        "srs_flag": srs_flag,
        "vals": [f"{t['winpct']:.3f}", f"{t['ppg']:.1f} #{t['rk_ppg']}", f"{t['oppppg']:.1f} #{t['rk_oppppg']}",
                 f"{t['oppypg']:.0f} #{t['rk_oppypg']}", f"{t['margin']:+.1f} #{t['rk_margin']}"],
        # Matchup rating blends raw margin with opponent-adjusted SRS (both in points).
        # Backtested 2026-10-26 (2431 games, walk-forward): 0.5m+0.5srs beats pure margin
        # out-of-sample (70.8% vs 70.0%, Brier .1916 vs .1969) by deflating soft-schedule margins.
        "rtg": round(0.5 * t['margin'] + 0.5 * t.get('srs', 0.0), 1),
        "fair_pct": round(t["p"]*100, 1) if t.get("p") else None, "fair_odds": t.get("fair_odds"),
        "market": t.get("market"), "books": t.get("books"), "ev": t.get("ev"), "verdict": t.get("verdict"), "read": t.get("read"),
        "mw": round(t["mw"]*100, 2) if t.get("mw") else None,
        "held": t.get("held") or 0,   # the #1's releases in a row on top (value-play gate, see cfb_held)
        "cfp": t.get("cfp"), "infield": round(t["infield"]*100) if t.get("infield") is not None else None}

# P(final top-12 | committee rank) BY RELEASE (2026-11-07, baseball-blueprint/cfb-blindspot-backtest.mjs --sel). The board used the FIRST
# release's table all season, so a top-4 team stayed at 85% even on selection day. Each release now uses the same release of 2014-25
# (0 = first, 4 = fifth; the last = selection day, when the field is set). Tested with no cap: champion log-loss over every release
# 1.554 -> 1.484, at the final ranking 1.247 -> 1.061, better in both halves (2014-19, 2020-25). Ranks 1-4 / 5-8 / 9-12 / 13-18 / 19-25;
# unranked .01. Selection day uses the top 12 as the field (a low-ranked autobid conference champion is not special-cased).
CFP_BUCKETS = (4, 8, 12, 18, 25)
CFP_INFIELD = {0: (.833, .833, .656, .291, .045), 1: (.922, .722, .589, .321, .135), 2: (.967, .789, .656, .321, .058),
               3: (.989, .833, .722, .261, .032), 4: (.989, .967, .811, .127, .019), "F": (.989, .989, .989, .007, .006)}
def cfp_infield(r, rel=0):
    if r is None: return .01
    tab = CFP_INFIELD["F"] if rel == "F" else CFP_INFIELD[min(int(rel or 0), 4)]
    return next((p for hi, p in zip(CFP_BUCKETS, tab) if r <= hi), .01)

def fetch_cfp_ranks(id2name):
    """Latest CFP committee top 25 as {ESPN displayName: rank}, its ESPN week, which release it is (0 = first ... 4; "F" = selection day)
    and how many releases there have been (1 = the first); ({}, None, 0, 0) before the first release."""
    try:
        idx = get(f"https://sports.core.api.espn.com/v2/sports/football/leagues/college-football/seasons/{YEAR}/rankings/21?limit=50")
        tw = lambda u: (int(re.search(r"types/(\d+)", u).group(1)), int(re.search(r"weeks/(\d+)", u).group(1)))
        refs = sorted((r["$ref"] for r in (idx or {}).get("rankings", []) if r.get("$ref")), key=tw)
        if not refs: return {}, None, 0, 0
        j = get(refs[-1].replace("http://", "https://"))
        out = {}
        for r in j.get("ranks", []):
            nm = id2name.get(re.search(r"teams/(\d+)", r["team"]["$ref"]).group(1))
            if nm: out[nm] = r["current"]
        # selection day: weekly rankings come out on Tuesdays; the final one on the Sunday after the conference title games
        # (2015-25 all Sunday; 2014/2020's carry the postseason type 3 and a "Final Rankings" headline)
        try: sunday = datetime.date.fromisoformat(str(j.get("date", ""))[:10]).weekday() == 6
        except Exception: sunday = False
        final = tw(refs[-1])[0] == 3 or "Final" in str(j.get("headline", "")) or sunday
        return out, tw(refs[-1])[1], ("F" if final else len(refs) - 1), len(refs)
    except Exception as e:
        print(f"  cfp rankings pull failed: {e}", file=sys.stderr)
        return {}, None, 0, 0

# The board's #1 right after the FIRST 2026 committee release (Nov 3), from the git history of data/cfb.json: every build Nov 4-7 had
# Miami on top; Georgia took over on Nov 8 after Miami lost at Notre Dame. Seeds rel_tops so the first build with the held rule doesn't
# record today's #1 for a release it never topped. Values carried in data/cfb.json win over the seed.
CFB_REL_SEED = {2026: {"1": {"top": "Miami Hurricanes", "week": 10, "date": "2026-11-04"}}}
def cfb_held(top, cfp_n, cfp_week):
    """(rel_tops, held). rel_tops = {release # (1 = first): {top, week, date}}, carried from the last data/cfb.json (this season only),
    plus today's release if it isn't recorded yet -- the first build after a release comes out records the board's #1 then. held = how
    many releases in a row, counting back from the latest, had today's #1 on top (0 when today's #1 isn't the latest release's #1)."""
    try: prev = json.load(open(os.path.join(DATA, "cfb.json"), encoding="utf-8"))
    except Exception: prev = {}
    rel = {**CFB_REL_SEED.get(YEAR, {}), **((prev.get("rel_tops") or {}) if str(prev.get("season")) == str(YEAR) else {})}
    if top and cfp_n and str(cfp_n) not in rel:
        rel[str(cfp_n)] = {"top": top, "week": cfp_week, "date": now_iso()[:10]}
    held = 0
    for k in sorted(rel, key=int, reverse=True):
        if rel[k].get("top") != top: break
        held += 1
    return rel, held

def cfb_cfp_status(id2name):
    """(started, champion) for this season's College Football Playoff. ESPN files every bowl and CFP game under seasontype 3, week 1;
    CFP games carry a 'College Football Playoff ...' note (checked on 2025: First Round Game, Quarterfinal at ..., Semifinal at ...,
    National Championship). The user never bets within the playoffs, so the value play switches off at the first completed CFP game."""
    try:
        j = get(f"https://site.api.espn.com/apis/site/v2/sports/football/college-football/scoreboard?dates={YEAR}&seasontype=3&week=1&groups=80&limit=300")
        started, champ = False, None
        for e in (j or {}).get("events", []):
            c = (e.get("competitions") or [{}])[0]
            note = " ".join(n.get("headline", "") for n in (c.get("notes") or []))
            if "College Football Playoff" not in note or not ((c.get("status") or {}).get("type") or {}).get("completed"): continue
            started = True
            if "National Championship" in note:
                w = next((x for x in c.get("competitors", []) if x.get("winner")), None)
                if w: champ = id2name.get(str(w["team"]["id"]), w["team"].get("displayName"))
        return started, champ
    except Exception as e:
        print(f"  cfp status pull failed: {e}", file=sys.stderr)
        return False, None

def compute_srs(games, fbs):
    sched = {}
    for an, bn, a, b in games:
        sched.setdefault(an, []).append((a, b, bn)); sched.setdefault(bn, []).append((b, a, an))
    teams = list(sched.keys())
    if not teams: return {}
    mov = {t: sum(pf-pa for pf, pa, o in sched[t])/len(sched[t]) for t in teams}
    srs = dict(mov)
    for _ in range(25):
        new = {t: mov[t] + sum(srs.get(o, 0) for pf, pa, o in sched[t])/len(sched[t]) for t in teams}
        m = sum(new.values())/len(new); srs = {t: new[t]-m for t in new}
    return {t: round(srs[t], 2) for t in teams if t in fbs}

# ----------------------------------------------------------------------------- NHL (MoneyPuck, curl-friendly)
NHL_TEAMS = {
  "BOS":("Boston Bruins","E"),"BUF":("Buffalo Sabres","E"),"DET":("Detroit Red Wings","E"),
  "FLA":("Florida Panthers","E"),"MTL":("Montreal Canadiens","E"),"OTT":("Ottawa Senators","E"),
  "TBL":("Tampa Bay Lightning","E"),"TOR":("Toronto Maple Leafs","E"),"CAR":("Carolina Hurricanes","E"),
  "CBJ":("Columbus Blue Jackets","E"),"NJD":("New Jersey Devils","E"),"NYI":("New York Islanders","E"),
  "NYR":("New York Rangers","E"),"PHI":("Philadelphia Flyers","E"),"PIT":("Pittsburgh Penguins","E"),
  "WSH":("Washington Capitals","E"),"ANA":("Anaheim Ducks","W"),"CGY":("Calgary Flames","W"),
  "COL":("Colorado Avalanche","W"),"DAL":("Dallas Stars","W"),"EDM":("Edmonton Oilers","W"),
  "LAK":("Los Angeles Kings","W"),"MIN":("Minnesota Wild","W"),"NSH":("Nashville Predators","W"),
  "SJS":("San Jose Sharks","W"),"SEA":("Seattle Kraken","W"),"STL":("St Louis Blues","W"),
  "VAN":("Vancouver Canucks","W"),"VGK":("Vegas Golden Knights","W"),"WPG":("Winnipeg Jets","W"),
  "UTA":("Utah Mammoth","W"),"CHI":("Chicago Blackhawks","W")}

def build_nhl():
    import csv, io
    req = urllib.request.Request(f"https://moneypuck.com/moneypuck/playerData/seasonSummary/{YEAR}/regular/teams.csv",
                                 headers={"User-Agent": "Mozilla/5.0 (blueprint-dashboard)"})
    text = urllib.request.urlopen(req, timeout=50).read().decode("utf-8", "replace")
    rows_raw = list(csv.DictReader(io.StringIO(text)))
    by = {}  # abbrev -> {situation: row}
    for r in rows_raw:
        by.setdefault(r["team"], {})[r["situation"]] = r
    rows = []
    for ab, sits in by.items():
        if ab not in NHL_TEAMS or "5on5" not in sits or "all" not in sits: continue
        f, a = sits["5on5"], sits["all"]
        try:
            gf, ga5 = float(f["goalsFor"]), float(f["goalsAgainst"])
            sa, saved = float(f["shotsOnGoalAgainst"]), float(f["savedShotsOnGoalAgainst"])
            corsi = float(f["corsiPercentage"]) * 100
            total_ga = float(a["goalsAgainst"]); gp = int(float(f["games_played"]))
            gf_all = float(a["goalsFor"]); axgf, axga = float(a["xGoalsFor"]), float(a["xGoalsAgainst"])
        except Exception: continue
        name, conf = NHL_TEAMS[ab]
        rows.append({"name": name, "ab": ab, "conf": conf, "rec": None, "gp": gp,
            "esdiff": gf - ga5, "essv": (saved/sa*100) if sa else 0, "corsi": corsi, "totalGA": total_ga,
            "gdpg": (gf_all - total_ga)/gp if gp else 0,                       # overall goal diff / game — best champ signal
            "xgpct": (axgf/(axgf+axga)*100) if (axgf+axga) else 0})            # all-situations expected-goals share
    # records (2026-11-16, user: "add records to nhl"): W-L-OTL from the NHL's standings feed; the card showed only "21 GP". Display only.
    try:
        for s_ in get("https://api-web.nhle.com/v1/standings/now").get("standings", []):
            ab_ = {"PHX": "ARI"}.get((s_.get("teamAbbrev") or {}).get("default"), (s_.get("teamAbbrev") or {}).get("default"))
            for t in rows:
                if t["ab"] == ab_: t["rec"] = f"{s_.get('wins', 0)}-{s_.get('losses', 0)}-{s_.get('otLosses', 0)}"
    except Exception as e:
        print(f"  nhl records unavailable, showing games played: {e}", file=sys.stderr)
    rk_ed = ranks(rows, "esdiff", True); rk_sv = ranks(rows, "essv", True)   # rk_sv/rk_cf still feed the hot-goalie Read
    rk_cf = ranks(rows, "corsi", True); rk_ga = ranks(rows, "totalGA", False)
    rk_gd = ranks(rows, "gdpg", True); rk_xg = ranks(rows, "xgpct", True)
    for t in rows:
        t["rk_ed"], t["rk_sv"], t["rk_cf"], t["rk_ga"] = rk_ed[t["name"]], rk_sv[t["name"]], rk_cf[t["name"]], rk_ga[t["name"]]
        t["rk_gd"], t["rk_xg"] = rk_gd[t["name"]], rk_xg[t["name"]]
        # Categories reweighted 2026-10-28 after a 15-season champion backtest (champs 2012-2026,
        # authoritative MoneyPuck season data). ES save% was the single WORST champion predictor
        # (champ top-5 only 5/15) so it is dropped; overall goal diff/game and all-situations xG% are
        # added (best predictors). Corsi is KEPT — it was actually a strong predictor (best top-3/5).
        t["q"] = [t["rk_gd"] <= 10, t["rk_cf"] <= 14, t["rk_xg"] <= 12, t["rk_ga"] <= 12]
        t["score"] = sum(t["q"])
    # Index 15-season backtest vs old (esdiff.30/essv.25/GA.25/corsi.20): identical top-3 (7/15) and
    # top-5 (9/15) champion-PICKING, but top-8 12/15 vs 10/15 -- a strictly better CONTENDER POOL with
    # no regression. NHL is the lowest-chalk sport: this sharpens the filter, it does not pick winners.
    # Dropping ES save% also aligns the index with the Read (which flags hot sv% as unsustainable).
    ngd = norm(rows, "gdpg", True); ncf = norm(rows, "corsi", True); nxg = norm(rows, "xgpct", True); nga = norm(rows, "totalGA", False)
    for t in rows:
        t["index"] = round(ngd[t["name"]]*.30 + ncf[t["name"]]*.25 + nxg[t["name"]]*.25 + nga[t["name"]]*.20, 1)
    for t in rows: t["read"] = team_read(t, "nhl", len(rows), 4)
    # Odds fixes (2026-11-07, user: "can we improve the nhl blend, currently its weak"; scratchpad nhl/nhl_title*.py, Cups 2014-26):
    # (1) a 0/4 team keeps a small share (tier 0.3) instead of 0% -- the 2018 Capitals were 0/4 and won the Cup;
    # (2) once the playoff bracket exists, only the 16 playoff teams are priced.
    # Champion log-loss 2.541 vs 2.925 before, better in both halves (2014-19 2.804 vs 3.547; 2020-26 2.316 vs 2.392).
    # The index blend itself stays: on 225 playoff series 2012-26 it beat every single stat and a fresh weight search
    # (series log-loss 0.662 vs 0.669 best single stat, 0.677 searched blend, 0.693 coin; the higher seed won only 56%).
    field = set(); br_series = []
    try:
        br = get(f"https://api-web.nhle.com/v1/playoff-bracket/{YEAR + 1}")
        br_series = br.get("series", []) or []
        for sr in br.get("series", []):
            if sr.get("playoffRound") == 1:
                for k in ("topSeedTeam", "bottomSeedTeam"):
                    ab2 = (sr.get(k) or {}).get("abbrev")
                    if ab2: field.add({"PHX": "ARI"}.get(ab2, ab2))
    except Exception:
        field = set()
    if not nhl_bracket_real(rows, br_series): field, br_series = set(), []
    if len(field) < 16: field = set()
    pool = [t for t in rows if not field or t["ab"] in field]   # every team in-season (0/4 at the bottom of the ladder); the 16 playoff teams once the bracket is set
    tm = {4:1.6,3:1.15,2:0.8,1:0.5,0:0.3}
    for cf in ("E","W"):
        cs = [t for t in pool if t["conf"] == cf]; tot = sum((max(t["index"], 5)**3)/1e5*tm[t["score"]] for t in cs)
        for t in cs: t["_pc"] = ((max(t["index"], 5)**3)/1e5*tm[t["score"]]) / tot if tot else 0
    for t in pool: t["p"] = t.get("_pc", 0) * 0.5
    cap_odds(pool, 0.13)
    # NEW ODDS (2026-11-10, user: "do the same for nhl ... improve from weak to fair"; study baseball-blueprint/nhl-study.py on MoneyPuck game
    # logs 2008-26 + 225 playoff series + 15 Cups): a game rating r = 0.5 x goal diff/game / 0.4906 + 0.5 x score/venue-adjusted xG diff/game
    # / 0.3753 (league-centred), with last season's r as a 30-game prior at 60%. Game: P(home) = logistic(0.4 x (r_home - r_away) + 0.175).
    #  - playoff series log-loss 0.656/0.633 vs the index's 0.669/0.654 (2012-19 / 2020-26), no tuning on playoff games
    #  - in-season Cup odds = 50/50 mix of the index odds above and a conference softmax of r: better than the index alone in BOTH halves on
    #    Dec 1, Jan 1, Feb 1 and Mar 1 (e.g. Jan 1 3.46/2.56 vs 3.65/2.77); Apr 1 about even
    #  - once the 16-team bracket exists: an exact bracket simulation (best-of-7, 2-2-1-1-1 home ice by points %), frozen on regular-season
    #    numbers: Cup log-loss 2.63/2.32 vs 2.69/2.34 for the index odds
    #  - vs FanDuel at the start of the playoffs 2022-26 (5 Cups): 2.24 vs the market's 2.20, and its value plays went 0 for 5 -> fair, NOT an edge
    nhl_new = None
    try:
        R = nhl_rating(by, YEAR)
        bk = nhl_bracket(br_series, field)
        if bk:
            sim = nhl_bracket_sim(bk, R, {t["ab"]: (t.get("read") or {}).get("v", "caution") for t in rows})
            for t in pool: t["p"] = sim.get(t["ab"], 0.0)
            nhl_new = "bracket"
        else:
            mo = (datetime.date.today().month, datetime.date.today().day)
            beta = 3.0 if (3, 15) <= mo < (7, 1) else 2.5 if (2, 15) <= mo < (7, 1) else 2.0
            soft = {}
            for cf in ("E", "W"):
                cs = [t for t in pool if t["conf"] == cf]; z = {t["ab"]: math.exp(beta * R.get(t["ab"], 0.0)) for t in cs}; tot = sum(z.values())
                for t in cs: soft[t["ab"]] = z[t["ab"]] / tot * 0.5 if tot else 0
            for t in pool: t["p"] = 0.5 * t["p"] + 0.5 * soft.get(t["ab"], 0.0)
            nhl_new = "mix"
            # (2026-11-24, user: "take the read out of in-season odds") The Read no longer multiplies the in-season odds from March 1 (it
            # did since 2026-11-10, x e^(1.0 x verdict)). Multi-season test baseball-blueprint/study/nhl-read-multiseason.py (Cups 2009-26):
            # in-season it helped 2009-17 but HURT 2018-26 (Mar 1 log-loss 2.534 -> 2.554, 75% mark 2.541 -> 2.571), ~0 leave-one-season-out,
            # worse on the 3 never-fit seasons 2009-11; a 'caution' champion at Mar 1 in 9/18 seasons (5 of the last 9, e.g. Carolina 2026
            # cut 13.8% -> 8.2%). It stays as the card label, in the value-play trust filter, and in the bracket sim (better in both halves).
    except Exception as e:
        print(f"  nhl new odds failed, index odds kept: {e}", file=sys.stderr)
    for t in pool: t["fair_odds"] = american(t["p"]) if t.get("p") else None   # (2026-11-10 fix) cap_odds set these from the index odds; the cards showed +669 beside 23.5%
    bk_started = any((sr.get("topSeedWins") or 0) + (sr.get("bottomSeedWins") or 0) > 0 for sr in br_series if sr.get("playoffRound") == 1)
    fin_ser = next((sr for sr in br_series if sr.get("seriesLetter") == "O" and sr.get("winningTeamId")), None)
    nhl_champ = None
    if fin_ser:
        wid = fin_ser["winningTeamId"]; wt = fin_ser.get("topSeedTeam") if (fin_ser.get("topSeedTeam") or {}).get("id") == wid else fin_ser.get("bottomSeedTeam")
        ab_ = (wt or {}).get("abbrev"); nhl_champ = NHL_TEAMS.get({"PHX": "ARI"}.get(ab_, ab_), (None,))[0]
    fd, rem = fetch_futures("icehockey_nhl_championship_winner")
    fd = second_book("nhl", fd, [t["name"] for t in rows])   # + the user's DraftKings screenshot, if one is fresh
    attach(rows, pool, fd)
    pred = make_prediction(rows, 4)
    if pred and max(t["gp"] for t in rows) < 20:
        pred["why"] += " (It's early and the NHL is the lowest-chalk sport — treat it as 'best profile,' not a lock.)"
    rows.sort(key=lambda t: (-t["score"], -t["index"]))
    return {"sport": "NHL", "season": f"{YEAR}-{str(YEAR+1)[2:]}", "generated": now_iso(), "odds_remaining": rem, "prediction": pred,
            "gp_min": min(t["gp"] for t in rows), "gp_max": max(t["gp"] for t in rows),
            "season_pct": season_pct(rows, "nhl"),
            "cats": ["Goal diff/game top-10", "Corsi top-14", "xGoals% top-12", "Goals Against top-12"],
            "labels": ["GD/g", "Corsi", "xG%", "GA"],
            "teams": [nhl_row(t) for t in rows if t["score"] >= 1 or (t.get("p") or 0) >= 0.01],
            "odds_model": nhl_new,   # "mix" in-season, "bracket" once the 16-team bracket exists, None = the new rating failed (index odds only)
            **({"window_closed": True, "stage": "done" if nhl_champ else "playoffs", "champion": nhl_champ} if bk_started else {}),
            "rtgs": {t["name"]: nhl_row(t)["rtg"] for t in rows}}   # every team, for the matchup sim

NHL_SD_G, NHL_SD_X, NHL_PRIOR_GAMES, NHL_PRIOR_KEEP, NHL_SCALE, NHL_HOME = 0.4906, 0.3753, 30, 0.6, 0.4, 0.175
# The Read in the odds (2026-11-10, user: "do both"; nhl-study.py readodds/readrobust/readmkt). Verdict weight trust 2 / caution 1 / fool's gold 0.
# Series: logit + 0.6 x (verdict difference) -- the weight was 0.6 in all 15 leave-one-season-out fits; Cup log-loss 2.30/1.99 vs 2.63/2.32 without it,
# series 0.625/0.622 vs 0.657/0.633, robust to nudged Read thresholds; 11 of 15 champions were read "trust" vs 56 of 240 playoff teams.
# vs FanDuel 2022-26 (5 Cups): 1.95 vs the market's 2.20 (the model alone 2.24); value plays 1 of 5 (+$30 at $10). Small sample, and the Read's rules
# were written (Oct 2026) with past seasons in view -> promising, not proven. In-season: from March 1 only (k = 1.0; it hurt on Dec 1-Feb 1).
NHL_VW, NHL_SERIES_C, NHL_READ_K = {"trust": 2, "caution": 1, "fools_gold": 0}, 0.6, 1.0
def _nhl_z(by_sit):
    """({abbrev: 0.5 x goal diff/g / SD + 0.5 x adjusted xG diff/g / SD}, {abbrev: games}), league-centred, from a MoneyPuck seasonSummary ('all')."""
    g, x, n = {}, {}, {}
    for ab, sits in by_sit.items():
        a = sits.get("all")
        if not a: continue
        try:
            gp = float(a["games_played"] or 0)
            if gp <= 0: continue
            g[ab] = (float(a["goalsFor"]) - float(a["goalsAgainst"])) / gp
            x[ab] = (float(a["flurryScoreVenueAdjustedxGoalsFor"]) - float(a["flurryScoreVenueAdjustedxGoalsAgainst"])) / gp; n[ab] = gp
        except Exception: continue
    if not g: return {}, {}
    mg, mx = sum(g.values()) / len(g), sum(x.values()) / len(x)
    return {ab: 0.5 * (g[ab] - mg) / NHL_SD_G + 0.5 * (x[ab] - mx) / NHL_SD_X for ab in g}, n
def nhl_rating(by_cur, year):
    import csv, io
    z, n = _nhl_z(by_cur); prev = {}
    try:
        req = urllib.request.Request(f"https://moneypuck.com/moneypuck/playerData/seasonSummary/{year - 1}/regular/teams.csv", headers={"User-Agent": "Mozilla/5.0 (blueprint-dashboard)"})
        pb = {}
        for r in csv.DictReader(io.StringIO(urllib.request.urlopen(req, timeout=50).read().decode("utf-8", "replace"))): pb.setdefault(r["team"], {})[r["situation"]] = r
        prev, _ = _nhl_z(pb)
    except Exception as e:
        print(f"  nhl prior season unavailable: {e}", file=sys.stderr)
    moved = {"UTA": "ARI"}
    return {ab: (n[ab] * z[ab] + NHL_PRIOR_GAMES * NHL_PRIOR_KEEP * prev.get(ab, prev.get(moved.get(ab, ""), 0.0))) / (n[ab] + NHL_PRIOR_GAMES) for ab in z}
def nhl_bracket_real(rows, series):
    """(2026-12-18 fix) Since about Dec 3 the NHL's playoff-bracket feed carries a PROJECTED bracket ("if the playoffs started today", 16 teams, 0-0)
    in mid-season. The board took it for the real one: Carolina went 27% -> 57% overnight and half the league to 0%. The bracket counts only once every team
    has played its full schedule, or a playoff game has been won (covers a regular-season game that is never made up)."""
    if any((sr.get("topSeedWins") or 0) + (sr.get("bottomSeedWins") or 0) > 0 for sr in series): return True
    return bool(rows) and min(t["gp"] for t in rows) >= SEASON_GAMES["nhl"]
def nhl_bracket(series, field):
    """Round-1 pairs by bracket letter (A-H) + points % for home ice, or None until the 16-team bracket is complete."""
    if len(field) < 16: return None
    r1 = {}
    for sr in series:
        if sr.get("playoffRound") == 1 and sr.get("seriesLetter") in tuple("ABCDEFGH"):
            t1, t2 = (sr.get("topSeedTeam") or {}).get("abbrev"), (sr.get("bottomSeedTeam") or {}).get("abbrev")
            if t1 and t2: r1[sr["seriesLetter"]] = ({"PHX": "ARI"}.get(t1, t1), {"PHX": "ARI"}.get(t2, t2))
    if len(r1) != 8: return None
    pts = {}
    try:
        for s_ in get("https://api-web.nhle.com/v1/standings/now").get("standings", []): pts[(s_.get("teamAbbrev") or {}).get("default")] = float(s_.get("pointPctg") or 0)
    except Exception: pass
    for L, (t1, t2) in r1.items():   # no standings: the bracket's own top seed has home ice
        if t1 not in pts or t2 not in pts: pts.setdefault(t1, 1.0 - 0.01 * "ABCDEFGH".index(L)); pts.setdefault(t2, 0.0)
    return {"r1": r1, "pts": pts}
def _nhl_series(p_home_top, p_away_top):
    home = [1, 1, 0, 0, 1, 0, 1]; memo = {}
    def go(a, b, i):
        if a == 4: return 1.0
        if b == 4: return 0.0
        if (a, b) not in memo:
            p = p_home_top if home[i] else p_away_top; memo[(a, b)] = p * go(a + 1, b, i + 1) + (1 - p) * go(a, b + 1, i + 1)
        return memo[(a, b)]
    return go(0, 0, 0)
def nhl_bracket_sim(bk, R, V=None):
    """Exact Cup odds over the standard tree: A+B -> I, C+D -> J, E+F -> K, G+H -> L, I+J -> M, K+L -> N, M+N -> the Cup final."""
    ex = lambda v: 1 / (1 + math.exp(-v))
    def meet(A, B):
        out = {}
        for a, pa in A.items():
            for b, pb in B.items():
                top, bot = (a, b) if bk["pts"].get(a, 0) >= bk["pts"].get(b, 0) else (b, a); d = R.get(top, 0.0) - R.get(bot, 0.0)
                x = min(max(_nhl_series(ex(NHL_SCALE * d + NHL_HOME), ex(NHL_SCALE * d - NHL_HOME)), 1e-6), 1 - 1e-6)
                if V: x = ex(math.log(x / (1 - x)) + NHL_SERIES_C * (NHL_VW.get(V.get(top), 1) - NHL_VW.get(V.get(bot), 1)))
                out[top] = out.get(top, 0) + pa * pb * x; out[bot] = out.get(bot, 0) + pa * pb * (1 - x)
        return out
    lf = {L: meet({bk["r1"][L][0]: 1.0}, {bk["r1"][L][1]: 1.0}) for L in "ABCDEFGH"}
    return meet(meet(meet(lf["A"], lf["B"]), meet(lf["C"], lf["D"])), meet(meet(lf["E"], lf["F"]), meet(lf["G"], lf["H"])))

def nhl_row(t):
    return {"name": t["name"], "conf": t["conf"], "rec": t.get("rec") or f"{t['gp']} GP", "score": t["score"], "index": t["index"],
        "q": [bool(x) for x in t["q"]],
        "vals": [f"{t['gdpg']:+.2f} #{t['rk_gd']}", f"{t['corsi']:.1f} #{t['rk_cf']}",
                 f"{t['xgpct']:.1f} #{t['rk_xg']}", f"{t['totalGA']:.0f} #{t['rk_ga']}"],
        # Possession-regressed rating: raw ES goal diff over a small sample is inflated by
        # save% variance (hot goaltending), which the blueprint Read flags as a pretender signal.
        # Corsi (shot share) is the sustainable part, so blend them — hot-goalie teams get pulled
        # toward their possession level, matching "that gap closes in a seven-game series."
        "rtg": round(0.4 * (t['esdiff'] / t['gp']) + 0.6 * ((t['corsi'] - 50) * 0.11), 2) if t.get('gp') else 0,
        "sv5": f"{t['essv']:.1f}% #{t['rk_sv']}",   # display only: 5v5 save% (goaltending) -- not a criterion, but the Read and the odds use it
        "fair_pct": round(t["p"]*100, 1) if t.get("p") else None, "fair_odds": t.get("fair_odds"),
        "market": t.get("market"), "books": t.get("books"), "ev": t.get("ev"), "verdict": t.get("verdict"), "read": t.get("read")}

# ----------------------------------------------------------------------------- NBA (ESPN; live once the season tips off ~late Oct)
NBA_EAST = {"Boston Celtics","Brooklyn Nets","New York Knicks","Philadelphia 76ers","Toronto Raptors",
    "Chicago Bulls","Cleveland Cavaliers","Detroit Pistons","Indiana Pacers","Milwaukee Bucks",
    "Atlanta Hawks","Charlotte Hornets","Miami Heat","Orlando Magic","Washington Wizards"}
MLB_AL = {"Orioles","Red Sox","Yankees","Rays","Blue Jays","Guardians","Royals","Tigers","Twins",
    "White Sox","Astros","Angels","Athletics","Mariners","Rangers"}   # statsapi short names; rest = NL
# WNBA has NO conferences since 2022 (single 1-8 seeding by record) — no conf tag.

def nba_depth(season):
    """Scoring depth = # of players on a team averaging >=10 PPG (balanced rosters win in the NBA).
       Defensive: returns {team_displayName: count} or {} if ESPN's athlete feed isn't available yet."""
    try:
        d = get(f"https://site.web.api.espn.com/apis/common/v3/sports/basketball/nba/statistics/byathlete?region=us&lang=en&contentorigin=espn&season={season}&seasontype=2&limit=600")
    except Exception:
        return {}
    # (2026-11-24 fix) ESPN empties each athlete's category `names` (same change as byteam -- see nba_scoring): the field order lives in the
    # top-level `categories` glossary, and the team is athlete.teamName (nickname, e.g. "Lakers"), not athlete.team. Before this the feed
    # returned {} on every build, so has_depth was False and net rating silently took depth's 15% of the index.
    glos = {c.get("name"): c.get("names") or [] for c in d.get("categories", [])}
    out = {}
    for a in d.get("athletes", []):
        try:
            ath = a.get("athlete", {})
            tm = ath.get("teamName") or (ath.get("team") or {}).get("displayName")
            ppg = None
            for c in a.get("categories", []):
                nm = c.get("names") or glos.get(c.get("name"), [])
                if "avgPoints" in nm: ppg = c["values"][nm.index("avgPoints")]; break
            if tm and ppg is not None and ppg >= 10: out[tm] = out.get(tm, 0) + 1
        except Exception:
            continue
    return out

def _nba_depth_of(depth, name):
    """depth is keyed by nickname ("Trail Blazers") or full name; match the board's full name."""
    if name in depth: return depth[name]
    return next((v for k, v in depth.items() if name.endswith(" " + k)), 0)

def nba_scoring(season):
    """Pull per-team PPG / Opp PPG from ESPN byteam. Returns {name:(ppg,oppppg)} or {} if the season hasn't started.
       ESPN empties the per-team `names` arrays — the field order lives in the top-level `categories` glossary
       and the per-team `values` align to it by index. The 'offensive' category's avgPoints (idx 0) = PPG;
       the 'Opponent Offensive' split's same index = Opp PPG."""
    try:
        bt = get(f"https://site.web.api.espn.com/apis/common/v3/sports/basketball/nba/statistics/byteam?region=us&lang=en&contentorigin=espn&season={season}&seasontype=2")
    except Exception:
        return {}
    # glossary: for each category, the entry that still carries names defines the value order
    gloss = {}
    for c in bt.get("categories", []):
        if c.get("names"):
            gloss[c["name"]] = {n: i for i, n in enumerate(c["names"])}
    oi = None
    for cat in ("offensive", "general"):
        for fld in ("avgPoints", "points"):
            if cat in gloss and fld in gloss[cat]:
                oi = (cat, gloss[cat][fld]); break
        if oi: break
    if not oi:
        return {}
    cat, idx = oi
    out = {}
    for t in bt.get("teams", []):
        nm = t.get("team", {}).get("displayName")
        own = opp = None
        for c in t.get("categories", []):
            if c.get("name") != cat: continue
            vals = c.get("values", []); dn = (c.get("displayName") or "").lower()
            if idx >= len(vals): continue
            if "opponent" in dn: opp = vals[idx]
            else: own = vals[idx]
        if nm and own is not None and opp is not None:
            out[nm] = (own, opp)
    return out

def forty_twenty(w, l, log=None):
    """Champion pedigree flag — reached 40 wins before 20 losses? 8/10 recent champions did,
       but NYK '26 (40th win @ game 62, 22 L) and MIL '21 (@ game 64, 24 L) won WITHOUT it,
       so it's a POSITIVE signal, not a disqualifier. Resolvable only ~game 50+; 'pending' until then.
       From current W-L alone it resolves every case except (w>=40 and l>=20), which needs the log."""
    if log:
        cw = cl = 0
        for win in log:
            if win: cw += 1
            else: cl += 1
            if cw == 40: return "pass" if cl < 20 else "fail"
            if cl == 20 and cw < 40: return "fail"
        return "pending"
    if w >= 40 and l < 20: return "pass"
    if l >= 20 and w < 40: return "fail"
    if w < 40 and l < 20: return "pending"
    return "ambiguous"   # w>=40 and l>=20 -> order matters, need the game log

def nba_team_ids():
    try:
        d = get("https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams?limit=40")
        return {t["team"]["displayName"]: t["team"]["id"] for t in d["sports"][0]["leagues"][0]["teams"]}
    except Exception:
        return {}

def nba_wl_log(tid, season):
    try:
        d = get(f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/{tid}/schedule?season={season}")
    except Exception:
        return None
    g = []
    for ev in d.get("events", []):
        if str(ev.get("seasonType", {}).get("type")) != "2": continue
        comp = ev.get("competitions", [{}])[0]
        if not comp.get("status", {}).get("type", {}).get("completed"): continue
        dt = None
        try: dt = datetime.datetime.fromisoformat(ev["date"].replace("Z", "+00:00")).date()
        except Exception: pass
        win = None
        for c in comp.get("competitors", []):
            if str(c.get("team", {}).get("id")) == str(tid): win = c.get("winner")
        if win is not None: g.append((dt, win))
    g.sort(key=lambda x: x[0] or datetime.date.min)
    return [x[1] for x in g]

VS500_MIN_GP = 25   # record vs .500+ teams is noise until every team has ~25 games

def nba_vs500(season, winpct):
    """{team displayName: (w, l)} vs opponents currently above .500, from ESPN team schedules.
       Backtested 2026-10-29 over 15 champions (2011-2025): this single stat put the champion top-3 in
       12/15 seasons (index 10/15), better in BOTH halves (6/7 & 6/8 vs 5/7 & 5/8) — the one stat out of
       53 tested (and 888k blends, all overfit) that held up out of sample."""
    ids = nba_team_ids()
    name_of = {str(v): k for k, v in ids.items()}
    out = {}
    for nm, tid in ids.items():
        try:
            d = get(f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/{tid}/schedule?season={season}")
        except Exception:
            continue
        w = l = 0
        for ev in d.get("events", []):
            if str(ev.get("seasonType", {}).get("type")) != "2": continue
            comp = ev.get("competitions", [{}])[0]
            if not comp.get("status", {}).get("type", {}).get("completed"): continue
            me = [c for c in comp.get("competitors", []) if str(c.get("team", {}).get("id")) == str(tid)]
            op = [c for c in comp.get("competitors", []) if str(c.get("team", {}).get("id")) != str(tid)]
            if not me or not op or winpct.get(name_of.get(str(op[0]["team"]["id"])), 0) <= .5: continue
            if me[0].get("winner"): w += 1
            else: l += 1
        out[nm] = (w, l)
    return out

# ----------------------------------------------------------------------------- beat-reporter reads
SPORT_PATH = {"nfl": "football/nfl", "cfb": "football/college-football", "nhl": "hockey/nhl", "nba": "basketball/nba", "wnba": "basketball/wnba", "mlb": "baseball/mlb",
              "cbb": "basketball/mens-college-basketball", "wcbb": "basketball/womens-college-basketball"}

def espn_news(path, tid, n=4):
    """Recent ESPN headlines+blurbs for one team — the storyline fuel for the beat-reporter read."""
    try:
        d = get(f"https://site.api.espn.com/apis/site/v2/sports/{path}/news?team={tid}&limit={n+4}")
    except Exception:
        return []
    out = []
    for a in d.get("articles", []):
        h = (a.get("headline") or "").strip()
        if not h or "Where to watch" in h or h.lower().startswith("fantasy"): continue
        desc = (a.get("description") or "").strip()
        out.append(h + (f" — {desc}" if desc else ""))
        if len(out) >= n: break
    return out

def espn_team_ids(path, limit=400):
    """{displayName: id} for a league, to fetch per-team news."""
    try:
        d = get(f"https://site.api.espn.com/apis/site/v2/sports/{path}/teams?limit={limit}")
        return {t["team"]["displayName"]: t["team"]["id"] for t in d["sports"][0]["leagues"][0]["teams"]}
    except Exception:
        return {}

def _pos(ath):
    p = ath.get("position")
    if isinstance(p, dict): return p.get("abbreviation") or p.get("name")
    return p if isinstance(p, str) else None

def roster_snapshot(path, tid, keep_pos):
    """Depth at the positions in keep_pos (name + age) + IR, so the read can judge roster construction —
       star dependence, aging players, thin/unproven groups. The model knows the named players' caliber.
       Returns a compact string or ''."""
    try:
        d = get(f"https://site.api.espn.com/apis/site/v2/sports/{path}/teams/{tid}/roster")
    except Exception:
        return ""
    groups = {}; ir = []
    for g in d.get("athletes", []):
        active = g.get("position") not in ("injuredReserveOrOut", "suspended", "practiceSquad")
        for p in g.get("items", []):
            pos = (p.get("position") or {}).get("abbreviation")
            if pos not in keep_pos: continue
            nm = p.get("displayName"); age = p.get("age")
            if not active: ir.append(f"{nm}({pos}, IR)")
            else: groups.setdefault(pos, []).append(f"{nm}{f' {age}' if age else ''}")
    if not groups and not ir: return ""
    order = [p for p in keep_pos if p in groups] or list(groups)
    s = "Roster (names listed ALPHABETICALLY, not by depth — the established starter is set) — " + "; ".join(f"{pos}: {', '.join(groups[pos][:5])}" for pos in order)
    if ir: s += " | out long-term (IR): " + ", ".join(ir[:6])
    return s

def nba_ppg_by_name(season):
    """{player displayName: PPG} for NBA injury weighting (feed has no athlete id → match by name).
       Current season for this year's role + prior season as fallback (early PPG is thin / rookies miss)."""
    ppg = {}
    def _load(seas, fill_only):
        try:
            d = get(f"https://site.web.api.espn.com/apis/common/v3/sports/basketball/nba/statistics/byathlete?region=us&lang=en&contentorigin=espn&season={seas}&seasontype=2&limit=600")
        except Exception:
            return
        gl = {}
        for c in d.get("categories", []):
            if c.get("names"): gl[c["name"]] = {nmx: i for i, nmx in enumerate(c["names"])}
        oi = gl.get("offensive", {}).get("avgPoints")
        if oi is None: return
        for a in d.get("athletes", []):
            nm = a.get("athlete", {}).get("displayName")
            if not nm or (fill_only and nm in ppg): continue
            for c in a.get("categories", []):
                if c.get("name") == "offensive":
                    v = c.get("values", [])
                    if oi < len(v): ppg[nm] = v[oi]
                    break
    _load(season, False)
    _load(season - 1, True)
    return ppg

_LONG_KW = ("season-ending", "out for the season", "season ending", "torn", " acl", "ruptur",
            "out indefinitely", "placed on injured reserve", "miss the remainder", "miss significant")

def _injury_timeline(it):
    """Classify an injury by FORWARD availability — title-relevant only if the player stays out a long
       time (season-ending, or multi-week recovery). The IR label alone is not enough: an IR player
       being activated this week (near returnDate) is effectively healthy going forward, so DROP it.
       Returns a short timeline label, or None to drop."""
    s = (it.get("status") or "")
    d = it.get("details") or {}
    comment = ((it.get("shortComment") or "") + " " + (it.get("longComment") or "")).lower()
    is_ir = "reserve" in s.lower()
    not_playing = is_ir or s == "Out"
    season_ending = any(k in comment for k in _LONG_KW)
    days = None
    rd = d.get("returnDate")
    if rd:
        try: days = (datetime.date.fromisoformat(rd[:10]) - datetime.date.today()).days
        except Exception: days = None
    if season_ending:
        return "out for the season"
    if days is not None:
        # a concrete return date: title-relevant only if it's still 4+ weeks away
        if days >= 28 and not_playing:
            return f"{'on IR, ' if is_ir else ''}out ~{round(days / 7)}+ wks"
        return None   # near-term return (incl. IR players activating soon) -> not a title factor
    # no return date + genuinely out -> indefinite / likely serious
    return "out indefinitely" if not_playing else None

def espn_injuries(path, ppg_by_name=None):
    """Only SEASON-ENDING or long-recovery injuries (what matters for a title run). Short-term game
       statuses (Questionable/Doubtful/Day-To-Day) are dropped. Each: (player, status, note) where
       note carries the recovery timeline + position/PPG. {team: [...]}"""
    try:
        inj = get(f"https://site.api.espn.com/apis/site/v2/sports/{path}/injuries").get("injuries", [])
    except Exception:
        return {}
    out = {}
    for t in inj:
        team = t.get("displayName"); lst = []
        for it in t.get("injuries", []):
            ath = it.get("athlete", {}); nm = ath.get("displayName")
            if not nm: continue
            tl = _injury_timeline(it)
            if not tl: continue
            if ppg_by_name is not None:   # NBA: only impactful players (starters / key rotation), not deep bench
                pv = ppg_by_name.get(nm)
                if pv is None or pv < 10: continue
            who = (f"{ppg_by_name[nm]:.0f} ppg" if (ppg_by_name is not None and nm in ppg_by_name) else _pos(ath))
            note = f"{who}, {tl}" if who else tl
            lst.append((nm, it.get("status"), note))
        if team and lst: out[team] = lst
    return out

def beat_sheet(t, labels, news, inj_list, roster=""):
    """Compact, blueprint-anchored fact sheet handed to the model. Facts only — no narrative."""
    vals = t.get("vals", [])
    cats = "; ".join(f"{labels[i]} {vals[i]}" for i in range(min(len(labels), len(vals))))
    lines = [
        f"Team: {t['name']}{f' ({t['conf']})' if t.get('conf') else ''}, {t.get('rec','')}",
        f"Blueprint: tier {t['score']}, index {t['index']}, box-score verdict '{t['read']['v']}' ({t['read']['why']})",
        f"Category ranks: {cats}",
        (f"Futures: fair {t.get('fair_odds')} vs FanDuel {t.get('market')}, EV {t.get('ev')}%" if t.get("market") else "Futures: n/a"),
    ]
    if t.get("ftt"): lines.append(f"40-before-20: {t['ftt']}")
    if roster: lines.append(roster)
    news_blob = " ".join(news).lower()
    def _val(x):   # NBA scoring value if the note carries it ("28 ppg, ...")
        try: return float(x[2].split()[0]) if (x[2] and "ppg" in x[2]) else 0
        except Exception: return 0
    def _innews(x): return 0 if (x[0] and x[0].lower() in news_blob) else 1   # a hurt player the beat is writing about = the one that matters
    # inj_list is already filtered to season-ending / long-recovery injuries only
    if inj_list:
        shown = sorted(inj_list, key=lambda x: (_innews(x), -_val(x)))[:5]
        lines.append("Season-ending / long-term injuries: " + "; ".join(f"{p} ({note or s})" for p, s, note in shown))
    if news:
        lines.append("Headlines: " + " | ".join(news))
    return "\n".join(lines)

_BANNED = re.compile(r"\b(but|however|though)\b|the catch is|the question is", re.I)   # crutch phrases that make reads read alike

# Beat-reporter reads: Sonnet writes them (far less likely to mislabel a position or invent an injury
# than Haiku), Haiku fact-checks them (a cheaper discriminative task). Override via env if desired.
GEN_MODEL = os.environ.get("READ_GEN_MODEL", "claude-sonnet-5-5")
VERIFY_MODEL = os.environ.get("READ_VERIFY_MODEL", "claude-haiku-5-5")

def _anthropic_json(system, user, max_tokens=120, model=VERIFY_MODEL):
    """One model call returning the parsed JSON object the model replies with (or None)."""
    if not os.environ.get("ANTHROPIC_API_KEY"): return None
    body = json.dumps({"model": model, "max_tokens": max_tokens,
                       "thinking": {"type": "disabled"},   # plain JSON task — no thinking (default effort = medium, so 'disabled' is accepted)
                       "system": system,
                       "messages": [{"role": "user", "content": user}]}).encode()
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body,
        headers={"x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01", "content-type": "application/json"})
    try:
        r = json.load(urllib.request.urlopen(req, timeout=45))
        txt = next((b.get("text", "") for b in r.get("content", []) if b.get("type") == "text"), "").strip()
        if not txt: return None
        if txt.startswith("```"): txt = txt.strip("`").split("\n", 1)[-1].rsplit("```", 1)[0]
        return json.loads(txt[txt.find("{"): txt.rfind("}") + 1])
    except Exception:
        return None

def _anthropic_read(system, sheet):
    o = _anthropic_json(system, sheet, model=GEN_MODEL)
    if o and o.get("why"): return {"beat": o["why"].strip(), "tier": o.get("tier")}
    return None

# Any wording that asserts an injury — only allowed when the fact sheet actually lists one.
_INJURY_RE = re.compile(
    r"\b(acl|mcl|ucl|pcl|torn|tear|ruptur\w*|achilles|hamstring|quad|groin|concussion|fractur\w*|"
    r"broke\w*|surger\w*|injur\w*|sidelined|out for the (?:season|year)|season[- ]ending|"
    r"placed on ir|\bir\b|disabled list|day[- ]to[- ]day|ligament|sprain\w*|strain\w*)\b", re.I)

_VERIFY_SYS = (
    "You are a STRICT fact-checker for a one-line sports 'read'. You get FACTS and a DRAFT read. "
    "Flag the draft if it makes ANY claim not directly supported by the facts: a named player not in the facts; "
    "a player's position, role, or team not stated in the facts; an injury (its existence, type, severity, or who) "
    "not in the facts; any stat, rank, record, price, quote, or event not in the facts; or any characterization "
    "that contradicts the facts. Plain blueprint-level description that matches the facts (elite / middling / leaky "
    "defense, complete vs one-dimensional, pretender / contender / champion, strong or soft record) is allowed. "
    'Reply JSON only: {"ok": true|false, "problems": ["short phrase", ...]}. ok must be false if ANY claim is unsupported.')

def validate_read(beat, sheet):
    """Fact-check a generated read against its OWN fact sheet. Returns (ok, problems).
       Two layers: a deterministic backstop for the worst class (a phantom injury — the exact failure
       that produced 'torn ACL to Allen'/'Chase and Higgins at tight end'), plus a strict Haiku
       fact-check pass for everything else (unsupported players, positions, roles, events)."""
    problems = []
    low = sheet.lower()
    if _INJURY_RE.search(beat) and "injur" not in low:
        problems.append("states an injury the facts do not list")
    chk = _anthropic_json(_VERIFY_SYS, f"FACTS:\n{sheet}\n\nDRAFT READ:\n{beat}")
    if chk is not None and chk.get("ok") is False:
        ps = [p.strip() for p in (chk.get("problems") or []) if isinstance(p, str) and p.strip()]
        problems.extend(ps[:3] or ["a claim in the read is not supported by the facts"])
    return (not problems, problems)

def llm_read(sheet, sport):
    """Claude writes a BRIEF, blueprint-accurate beat-reporter read from the fact sheet.
       Returns {beat, tier} or None (→ caller keeps the deterministic template read). Facts-only."""
    if not os.environ.get("ANTHROPIC_API_KEY"): return None
    ctx = READ_CTX.get(sport, "the playoffs punish a one-dimensional team")
    system = (
        f"You are a scout writing a VERY SHORT read for a {sport.upper()} championship-blueprint tool. "
        "Sort this team on the spectrum pretender -> contender -> champion. "
        f"Playoff reality for this sport: {ctx}. "
        "Write like a sharp beat reporter: ONE or TWO short sentences, 30 words HARD MAX. "
        "There is NO template. Write each read as its own thing, shaped by whatever is actually true and most telling about THIS team — "
        "some reads are a single clean point, some a contrast, some a warning, some a surprise. Never force a structure. "
        "BANNED words/phrases — do not use ANY of them: 'but', 'however', 'though', 'the catch is', 'the question is', 'what keeps them'. "
        "They are crutches that make every read sound alike. Many of the best reads are a SINGLE declarative statement with no pivot at all "
        "(e.g. 'A complete team built for a deep run — believe it' or 'All offense, no stops; this one gets exposed in May'). When a strength "
        "and a flaw both matter, show it with a semicolon or a second sentence, phrased fresh — never the same construction twice. "
        "Avoid stock scouting clichés too: no 'defense that travels', 'built for January', 'playoff series expose'. Say it in your own plain words. "
        "NEVER cite a number, rank, stat line, or betting price — translate them into plain words (elite / top-five / middling / leaky / "
        "bottom-tier). Write 'an elite defense', never 'a top-4 defense (18.3 PPG allowed)'. The card already shows the numbers. "
        "Do NOT manufacture a flaw for every team. When a real, material weakness exists (star-dependence, an aging key player, a thin / "
        "unproven group), name it; when a team is genuinely complete and elite, a short confident read is the right call — e.g. 'A complete "
        "team built for a deep run — believe it.' Not every team needs a caveat. "
        "The roster list is ALPHABETICAL, not a depth chart: NEVER infer a starting competition, an 'unsettled' spot, or a 'question at QB' "
        "from multiple players being listed. Assume each team's established starter is locked in — call a position a battle ONLY if the "
        "headlines explicitly say so. INJURIES ARE OPTIONAL — most reads should not mention one. Raise an injury ONLY if it genuinely threatens the title: "
        "an impactful starter or key contributor whose absence the team has NOT absorbed and cannot easily cover. If the team is winning and "
        "dominant despite the absence, they have absorbed it — stay silent on it. A deep team filling a short-term void is not a title factor; "
        "a thin team losing its one difference-maker is. Never mention minor or day-to-day injuries. "
        "GROUNDING — every concrete claim must trace to the FACTS you are given: if you name a player, that exact name "
        "must appear in the facts; NEVER state a player's position, role, or team unless the facts give it; NEVER describe "
        "an injury (its existence, type, severity, or who) unless the facts list it. Do not invent players, injuries, stats, "
        "prices, quotes, or events, and do not fill gaps from memory — when unsure, describe only the blueprint profile in "
        "plain words (a named player you cannot ground is never worth the risk; leave them out). "
        'Reply as JSON only: {"tier":"pretender|contender|champion","why":"..."}.'
    )
    out = _anthropic_read(system, sheet)
    if out and _BANNED.search(out["beat"]):   # it slipped a crutch word in — one rewrite pass
        strict = system + " Your previous draft used a forbidden word (but/however/though). Rewrite it with NONE of those words."
        retry = _anthropic_read(strict, sheet)
        if retry: out = retry
    if not out:
        return None
    # VALIDATION FILTER — fact-check the read against its own sheet; one targeted rewrite, else drop it
    # so the caller keeps the deterministic (always-accurate) template read instead of a hallucination.
    ok, problems = validate_read(out["beat"], sheet)
    if not ok:
        fix = (system + " Your previous draft made claims NOT supported by the facts: " + "; ".join(problems) +
               ". Rewrite using ONLY what the facts state. Name no player, position, role, or injury that is not in "
               "the facts; if that leaves nothing specific, describe only the blueprint profile in plain words.")
        retry = _anthropic_read(fix, sheet)
        if retry and validate_read(retry["beat"], sheet)[0]:
            return retry
        return None   # could not produce a fact-checked read → fall back to the template read
    return out

def attach_beat_reads(name, data):
    """Generate beat-reporter reads for the top contenders of one sport, in place on data['teams'].
       No-op unless ANTHROPIC_API_KEY is set. CI-safe curl + per team: one Sonnet write then a Haiku
       fact-check (+ one rewrite if it fails); an unverifiable read is dropped for the template read."""
    if not os.environ.get("ANTHROPIC_API_KEY"): return
    teams = data.get("teams", []); labels = data.get("labels", [])
    if not teams: return
    maxcat = len(data.get("cats", [])) or 4
    min_score = max(2, maxcat - 2)        # NBA/NHL(4)->2, NFL/CFB(5)->3
    path = SPORT_PATH[name]
    ppg = nba_ppg_by_name(YEAR + 1) if name == "nba" else None
    injuries = espn_injuries(path, ppg)
    ids = espn_team_ids(path)
    keep_pos = {"nfl": ["QB", "RB", "FB", "WR", "TE"]}.get(name)   # offense skill depth exposes roster weaknesses
    done = 0
    for t in sorted(teams, key=lambda x: -x.get("index", 0)):
        if t.get("score", 0) < min_score or done >= 15: continue
        tid = ids.get(t["name"])
        news = espn_news(path, tid) if tid else []
        roster = roster_snapshot(path, tid, keep_pos) if (keep_pos and tid) else ""
        br = llm_read(beat_sheet(t, labels, news, injuries.get(t["name"], []), roster), name)
        if br and t.get("read"):
            t["read"]["beat"] = br["beat"]
            if br.get("tier"): t["read"]["tier"] = br["tier"]
        done += 1
    # Reconcile the banner prediction with the read TIERS so it never contradicts the cards:
    # the pick is the team the reads actually crown (champion > contender > pretender), best index among them.
    tagged = [t for t in teams if (t.get("read") or {}).get("beat") and t["read"].get("tier")]
    if tagged and name != "cfb":   # CFB's pick is the backtested index x schedule #1 (build_cfb)
        tr = {"champion": 0, "contender": 1, "pretender": 2}
        best = sorted(tagged, key=lambda t: (tr.get(t["read"]["tier"], 3), -t.get("index", 0)))[0]
        data["prediction"] = {"pick": best["name"], "why": f"<b>{best['name']}</b> is the pick — {best['read']['beat']}"}

# NBA ROTATION AVAILABILITY (2026-11-27, user: "build and test" -> "top 9, 10" -> "add it"). Each team's top 10 = its ten best players
# by Game Score per game (this season's games + all of last season's incl. playoffs, >= 10 games) among players who have played for it
# this season (a traded player counts for his new team from his first game there). avail = games those 10 played / team games they could
# have played (since each one's first game for the team), season to date. Title odds are then x avail^2 inside each conference.
# Test (baseball-blueprint/study/nba-avail-test.py --top 10, weekly boards 2010-11..2025-26, halves 2011-18 / 2019-26): the only one of
# 18 versions (top 1-10, index blend or odds multiplier) that beat the live board on all three log-loss checks in BOTH halves -- weekly
# 1.991/1.962 vs 2.013/2.001, playoff start 1.801/1.743 vs 1.825/1.810, 75% of the season 1.720/1.745 vs 1.726/1.791. Champion's average
# chance 15.6% -> 16.1% (all season), 17.4% -> 18.2% (playoff start); last 10 seasons the #1 at the playoff start won 5 vs 4. Champions
# ranked #8 of 30 on average in availability (12/16 in the top 10). No extra jumpiness (study/nba-avail-jump.py: weekly move 2.54 pts
# both, #1 changes 7.6 vs 7.4 a season). Data: sportsdataverse's ESPN player box scores (daily parquet; pandas + pyarrow in the Action).
NBA_AVAIL_TOP, NBA_AVAIL_K = 10, 2
_SDV = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/espn_nba_player_boxscores"

def nba_availability(season):
    """{espn team id (str): {"avail": 0-1, "top": [(name, games, possible)]}} or {} on any failure (the board then runs without it)."""
    try:
        import io as _io
        import pandas as pd
        cols = ["game_id", "game_date_time", "season_type", "athlete_id", "athlete_display_name", "team_id", "minutes", "did_not_play", "points",
                "field_goals_made", "field_goals_attempted", "free_throws_made", "free_throws_attempted", "offensive_rebounds",
                "defensive_rebounds", "steals", "assists", "blocks", "fouls", "turnovers"]
        def load(y):
            req = urllib.request.Request(f"{_SDV}/player_box_{y}.parquet", headers={"User-Agent": "Mozilla/5.0 (blueprint-dashboard)"})
            b = pd.read_parquet(_io.BytesIO(urllib.request.urlopen(req, timeout=90).read()), columns=cols)
            b = b[(b.minutes.fillna(0) > 0) & ~b.did_not_play.fillna(False)].copy()
            f = lambda c: b[c].fillna(0).astype(float)
            b["gs"] = (f("points") + .4*f("field_goals_made") - .7*f("field_goals_attempted") - .4*(f("free_throws_attempted") - f("free_throws_made"))
                       + .7*f("offensive_rebounds") + .3*f("defensive_rebounds") + f("steals") + .7*f("assists") + .7*f("blocks") - .4*f("fouls") - f("turnovers"))
            b["team"] = b.team_id.astype(str)
            return b
        cur = load(season); cur = cur[cur.season_type == 2].sort_values(["game_date_time", "game_id"])
        if cur.empty: return {}
        try: pr = load(season - 1); pv = pr.groupby("athlete_id").gs.agg(["sum", "size"])
        except Exception: pv = None
        tgames = {t: list(dict.fromkeys(g.game_id)) for t, g in cur.groupby("team")}            # each team's games, in order
        g = cur.groupby("athlete_id")
        pl = pd.DataFrame({"team": g.team.last(), "name": g.athlete_display_name.last(), "gs": g.gs.sum(), "n": g.size()})
        if pv is not None:
            pl = pl.join(pv, how="left"); pl["gs"] += pl["sum"].fillna(0); pl["n"] += pl["size"].fillna(0)
        pl = pl[pl.n >= 10].copy(); pl["val"] = pl.gs / pl.n
        out = {}
        for team, sub in pl.groupby("team"):
            order = {gid: i for i, gid in enumerate(tgames.get(team, []))}
            played = possible = 0; top = []
            for aid, r in sub.sort_values("val", ascending=False).head(NBA_AVAIL_TOP).iterrows():
                mine = cur[(cur.athlete_id == aid) & (cur.team == team)].game_id.unique()
                first = min(order.get(x, 10**6) for x in mine) if len(mine) else 10**6
                poss = sum(1 for i in order.values() if i >= first)
                played += len(mine); possible += poss; top.append((r["name"], int(len(mine)), poss))
            if possible: out[team] = {"avail": played / possible, "top": top}
        return out
    except Exception as e:
        print(f"  nba availability skipped: {e}", file=sys.stderr)
        return {}

def build_nba():
    season = YEAR + 1  # ESPN tags the NBA season by its end year (2026-27 -> 2027)
    base = {"sport": "NBA", "season": f"{YEAR}-{str(YEAR+1)[2:]}", "generated": now_iso()}
    scoring = nba_scoring(season)
    if not scoring:
        base.update({"status": "preseason", "odds_remaining": None,
            "note": "NBA regular season tips off in late October — the blueprint goes live on the first real games.", "teams": []})
        return base
    # win% / games from standings
    sd = get(f"https://cdn.espn.com/core/nba/standings?xhr=1&season={season}")
    wl = {}
    def walk(o):
        if isinstance(o, dict):
            if isinstance(o.get("entries"), list):
                for e in o["entries"]:
                    nm = e.get("team", {}).get("displayName"); st = {s.get("name"): s.get("value") for s in e.get("stats", [])}
                    if nm:
                        try: wl[nm] = (int(float(st.get("wins", 0))), int(float(st.get("losses", 0))))
                        except Exception: pass
            for v in o.values(): walk(v)
        elif isinstance(o, list):
            for v in o: walk(v)
    walk(sd)
    depth = nba_depth(season)
    rows = []
    for nm, (ppg, opp) in scoring.items():
        w, l = wl.get(nm, (0, 0)); g = w + l
        if g == 0: continue
        rows.append({"name": nm, "conf": "E" if nm in NBA_EAST else "W", "rec": f"{w}-{l}", "gp": g,
            "w": w, "l": l, "winpct": w/g, "ppg": ppg, "oppppg": opp, "pdg": ppg - opp, "depth": _nba_depth_of(depth, nm)})
    if not rows:
        base.update({"status": "preseason", "odds_remaining": None,
            "note": "NBA regular season tips off in late October — the blueprint goes live on the first real games.", "teams": []})
        return base
    rk_pd = ranks(rows, "pdg", True); rk_ppg = ranks(rows, "ppg", True); rk_opp = ranks(rows, "oppppg", False)
    for t in rows:
        t["rk_pd"], t["rk_ppg"], t["rk_opp"] = rk_pd[t["name"]], rk_ppg[t["name"]], rk_opp[t["name"]]
        t["q"] = [t["winpct"] >= 0.600, t["rk_pd"] <= 5, t["rk_ppg"] <= 10, t["rk_opp"] <= 10]
        t["score"] = sum(t["q"])
    npd = norm(rows, "pdg", True); no = norm(rows, "oppppg", False); nf = norm(rows, "ppg", True)
    nw = norm(rows, "winpct", True)
    has_depth = any(t["depth"] for t in rows)
    # Index reweighted 2026-10-28 after a 15-season champion backtest (2011-2025, ESPN standings):
    # WIN% is the single BEST champion predictor (champ top-3 10/15) but was weighted only .13, while
    # raw offense (ppg, .20) is a weak standalone predictor and redundant with net rating. Bumping
    # win% .13->.23 and trimming offense .20->.12 lifts the champ to top-3 11/15 (was 9) and avg rank
    # #2.9 (was #3.2); it held or improved on BOTH split-halves (unlike the NFL reweight, which overfit).
    # Depth (scoring balance) is OUT of the index (2026-11-24, user: "fix it and test it first"): the depth feed had been empty since
    # ESPN's format change (has_depth False every build), so net rating carried its .15. Fixed feed, then tested 2010-11..2025-26
    # weekly (baseball-blueprint/study/nba-depth-test.py, depth as of each date from player box scores): depth on was worse or tied in
    # the first half and mixed-to-worse in the second (champ fair rank at the playoff start 2.88->3.12 / 3.50->3.75; the champion's depth
    # rank averaged ~#12 of 30, close to random). The .15 was hand-set and never live with data -> net rating keeps .45. `depth` is still
    # pulled and stored on each team for reference only.
    for t in rows:
        t["index"] = round(npd[t["name"]]*.45 + no[t["name"]]*.20 + nf[t["name"]]*.12 + nw[t["name"]]*.23, 1)
    # From game 25: index = 50% the above + 50% record vs .500+ teams (see nba_vs500 for the backtest;
    # this exact 0-100 blend reproduces it: champ top-3 12/15, top-5 14/15, avg rank 2.67 vs 3.00).
    vs500_on = min(t["gp"] for t in rows) >= VS500_MIN_GP
    vs = nba_vs500(season, {t["name"]: t["winpct"] for t in rows}) if vs500_on else {}
    vs500_on = vs500_on and bool(vs)
    if vs500_on:
        for t in rows:
            w_, l_ = vs.get(t["name"], (0, 0))
            t["vs500_rec"] = f"{w_}-{l_}"; t["vs500"] = w_/(w_+l_) if w_+l_ else None
        known = [t["vs500"] for t in rows if t["vs500"] is not None]
        for t in rows:
            if t["vs500"] is None: t["vs500"] = sum(known)/len(known)   # no games vs .500+ yet -> league average
        nv = norm(rows, "vs500", True)
        for t in rows: t["index"] = round(t["index"]*.5 + nv[t["name"]]*.5, 1)
    for t in rows: t["read"] = team_read(t, "nba", len(rows), 4)
    # 40-wins-before-20-losses pedigree flag (display-only positive signal, not a gate)
    _ids = None
    for t in rows:
        st = forty_twenty(t["w"], t["l"])
        if st == "ambiguous":
            if _ids is None: _ids = nba_team_ids()
            log = nba_wl_log(_ids.get(t["name"]), season) if _ids.get(t["name"]) else None
            st = forty_twenty(t["w"], t["l"], log) if log else "pending"
        t["ftt"] = st
    pool = [t for t in rows if t["score"] >= 1]   # 1/5 teams are on the board too -> price them at the bottom of the ladder
    tm = {4:1.7,3:1.2,2:0.8,1:0.25}
    for cf in ("E","W"):
        cs = [t for t in pool if t["conf"] == cf]; tot = sum((max(t["index"], 5)**3)/1e5*tm[t["score"]] for t in cs)
        for t in cs: t["_pc"] = ((max(t["index"], 5)**3)/1e5*tm[t["score"]]) / tot if tot else 0
    for t in pool: t["p"] = t.get("_pc", 0) * 0.5
    cap_odds(pool, 0.24)   # NBA is the chalkiest sport -> let the top team run
    # rotation availability (see nba_availability): odds x avail^2 inside each conference, then the same cap
    ids = nba_team_ids(); av = nba_availability(season) if ids else {}
    for t in rows:
        a = av.get(str(ids.get(t["name"], "")))
        t["avail"] = round(a["avail"], 3) if a else None
    avail_on = bool(av) and all(t["avail"] is not None for t in rows)
    if avail_on:
        for cf in ("E", "W"):
            cs = [t for t in pool if t["conf"] == cf]; w = {t["name"]: t["p"] * max(t["avail"], .05) ** NBA_AVAIL_K for t in cs}; tot = sum(w.values())
            for t in cs: t["p"] = 0.5 * w[t["name"]] / tot if tot else t["p"]
        cap_odds(pool, 0.24)
    fd, rem = fetch_futures("basketball_nba_championship_winner")
    fd = second_book("nba", fd, [t["name"] for t in rows])   # + the user's DraftKings screenshot, if one is fresh
    attach(rows, pool, fd)
    pred = make_prediction(rows, 4)
    rows.sort(key=lambda t: (-t["score"], -t["index"]))
    base.update({"odds_remaining": rem, "prediction": pred, "season_pct": season_pct(rows, "nba"),
        "gp_min": min(t["gp"] for t in rows), "gp_max": max(t["gp"] for t in rows), "has_depth": has_depth, "vs500_on": vs500_on, "avail_on": avail_on,
        "cats": ["Win% ≥.600", "Net/g top-5", "PPG top-10", "Opp PPG top-10"],
        "labels": ["Win%", "Net/g", "PPG", "Opp PPG"],
        "teams": [{"name": t["name"], "conf": t["conf"], "rec": t["rec"], "score": t["score"], "index": t["index"],
            "q": [bool(x) for x in t["q"]],
            "vals": [f"{t['winpct']:.3f}", f"{t['pdg']:+.1f} #{t['rk_pd']}", f"{t['ppg']:.1f} #{t['rk_ppg']}", f"{t['oppppg']:.1f} #{t['rk_opp']}"],
            "rtg": round(t['pdg'], 1),
            "fair_pct": round(t["p"]*100,1) if t.get("p") else None, "fair_odds": t.get("fair_odds"),
            "market": t.get("market"), "books": t.get("books"), "ev": t.get("ev"), "verdict": t.get("verdict"), "read": t.get("read"), "ftt": t.get("ftt"), "vs500": t.get("vs500_rec"), "avail": t.get("avail")} for t in rows if t["score"] >= 1],
        "rtgs": {t["name"]: round(t["pdg"], 1) for t in rows}})   # every team, for the matchup sim
    return base

# ----------------------------------------------------------------------------- shared
def cap_odds(pool, cap):
    for _ in range(10):
        over = [t for t in pool if t["p"] > cap]
        if not over: break
        ex = sum(t["p"]-cap for t in over)
        for t in over: t["p"] = cap
        under = [t for t in pool if t["p"] < cap]; sub = sum(t["p"] for t in under)
        for t in under: t["p"] += ex*t["p"]/sub if sub else 0
    for t in pool: t["fair_odds"] = american(t["p"])

def attach(allteams, pool, fd, srs_rank=None):
    pmap = {t["name"]: t["p"] for t in pool}; books = getattr(fd, "books", {})
    for t in allteams:
        mk = fd.get(t["name"])
        t["mk"] = mk
        if books.get(t["name"]): t["books"] = books[t["name"]]   # {"FanDuel": 850, "DraftKings": 1100}; mk = the better one
        t["market"] = (f"+{mk}" if mk > 0 else str(mk)) if mk is not None else None
        p = pmap.get(t["name"], 0)
        if mk is not None and p > 0:
            dec = 1 + mk/100 if mk > 0 else 1 + 100/abs(mk)
            t["ev"] = round((p*dec - 1)*100)
        else:
            t["ev"] = None
    assign_verdicts(allteams)

def assign_verdicts(teams):
    """Market EV verdict per team — the value/fade spectrum from the chat runs. ONE price cap is
       used everywhere: <= +2500 is a 'believable' price (the same cap value_plays uses), so a
       positive-EV team priced LONGER than that is 'longshot value', never 'value'/'BEST VALUE'.
       'trap' = positive EV on a team the playoff-translation read distrusts (fool's gold /
       pretender / SRS mirage) — a mirage price, not a bet. BROUGHT BACK 2026-11-16 at the user's request after a few hours as
       a plain 'price gap' number: the labels are a read on the price, NOT a tested bet rule (value_plays is CFB only, and on CFB
       'value' teams other than the held #1 went 1 for 17). The single BEST VALUE crown is NOT set
       here: crown_best_value() awards it to the top QUALIFIED value play (value_plays[0]) so the
       card crown and the header 'Value play' are always the same team."""
    for t in teams:
        ev = t.get("ev"); mk = t.get("mk"); rd = t.get("read") or {}
        if ev is None or mk is None:
            t["verdict"] = None; continue
        unsustain = (rd.get("v") == "fools_gold" or rd.get("tier") == "pretender"
                     or (t.get("srsrank") is not None and t["srsrank"] > 15))
        if ev >= 10 and unsustain:
            v = {"kind": "trap", "label": "trap"}
        elif ev >= 10 and mk > 2500:
            v = {"kind": "longshot", "label": "longshot value"}
        elif ev >= 10:
            v = {"kind": "value", "label": "value"}
        elif ev >= 3:
            v = {"kind": "small", "label": "small value"}
        elif ev > -10:
            v = {"kind": "fair", "label": "≈ fair"}
        elif ev > -40:
            v = {"kind": "fade", "label": "fade"}
        else:
            v = {"kind": "bigfade", "label": "big fade"}
        v["ev"] = ev
        t["verdict"] = v


def crown_best_value(teams, vp):
    """Award the single BEST VALUE to the top qualified value play (vp[0]) — the exact team the
       header shows as 'Value play'. Guarantees the card crown and the header can never name
       different teams. No qualified value play => (2026-11-22, user: "always give best value ... same for all blueprints") the
       best-priced 'value' card (EV >= +10%, <= +2500, not a trap) still gets the crown, marked norule: a price read only, not a bet
       by this board's rule -- the header keeps showing the rule's Value play ('none')."""
    if not vp:
        top3 = top3_names(teams)   # (2026-11-22) the price-only crown also needs a top-3 team (see value_plays)
        vals = [t for t in teams if (t.get("verdict") or {}).get("kind") == "value" and t["name"] in top3]
        if vals:
            top = max(vals, key=lambda t: t["verdict"].get("ev") or 0)
            top["verdict"] = {"kind": "best", "label": "BEST VALUE · price only", "ev": top["verdict"].get("ev"), "norule": True}
        return
    top = vp[0]
    for t in teams:
        if t.get("name") == top["name"]:
            t["verdict"] = {"kind": "best", "label": "BEST VALUE", "ev": top["ev"]}
            break

# ----------------------------------------------------------------------------- who is still alive in the playoffs (ESPN)
# (2026-12-12, user: "why not do all") the US boards keep their fair odds frozen at the start of the playoffs, but never said who was
# knocked out, so a slip on a beaten team stayed "live" on the site and the survivors were never scaled up in "Something cashes".
# From ESPN's postseason games (one scoreboard call per day of the playoff window, up to today): single elimination (NFL, College Football
# Playoff, NCAA tournaments) = the loser of any finished game is out; series (NHL, NBA, MLB, WNBA) = the side that lost a finished series is
# out; a board team that never shows up in the playoffs is out once every playoff team has (all play round 1 in a series league; byes have
# played by the time anyone has played twice). One team left after the last game = champion. Odds are not touched.
ESPN_PO = {   # board -> (ESPN path, extra query, window(start year) -> (first day, last day), series?, note filter)
    "nfl":  ("football/nfl", "", lambda y: (datetime.date(y + 1, 1, 1), datetime.date(y + 1, 2, 28)), False, None),
    "cfb":  ("football/college-football", "&groups=80", lambda y: (datetime.date(y, 12, 1), datetime.date(y + 1, 1, 31)), False, "College Football Playoff"),
    "nhl":  ("hockey/nhl", "", lambda y: (datetime.date(y + 1, 4, 1), datetime.date(y + 1, 6, 30)), True, None),
    "nba":  ("basketball/nba", "", lambda y: (datetime.date(y + 1, 4, 1), datetime.date(y + 1, 6, 30)), True, None),
    "cbb":  ("basketball/mens-college-basketball", "&groups=50", lambda y: (datetime.date(y + 1, 3, 1), datetime.date(y + 1, 4, 15)), False, "Basketball Championship"),
    "wcbb": ("basketball/womens-college-basketball", "&groups=50", lambda y: (datetime.date(y + 1, 3, 1), datetime.date(y + 1, 4, 15)), False, "Basketball Championship"),
    "mlb":  ("baseball/mlb", "", lambda y: (datetime.date(y, 9, 15), datetime.date(y, 11, 15)), True, None),
    "wnba": ("basketball/wnba", "", lambda y: (datetime.date(y, 9, 1), datetime.date(y, 10, 31)), True, None)}

def _nkey(x): return re.sub(r"[^a-z0-9]", "", (x or "").lower())

def playoff_alive(name, data, today=None):
    """Sets row['alive'] (True/False) on every board team once this season's playoffs have a finished game, plus data['first_playoff']
    and, when one team is left, data['champion'] (kept if the board already named one). Returns a short note for the log."""
    if name not in ESPN_PO or not data.get("teams"): return None
    path, extra, win, series, note_need = ESPN_PO[name]
    y = int(str(data.get("season", YEAR))[:4]); d0, d1 = win(y); today = today or datetime.date.today()
    if today < d0: return None
    if today > d1 + datetime.timedelta(days=7) and data.get("champion"): return None   # a finished season that already names its champion: the site settles every leg from that
    rows = data["teams"]; names = {_nkey(t["name"]): t["name"] for t in rows}
    def board_name(team):
        for v in (team.get("displayName"), team.get("shortDisplayName"), team.get("name"), f"{team.get('location', '')} {team.get('name', '')}", team.get("location")):
            k = _nkey(v)
            if k in names: return names[k]
        return None
    games, played = [], {}
    day = d0
    while day <= min(d1, today + datetime.timedelta(days=2)):
        try: j = get(f"https://site.api.espn.com/apis/site/v2/sports/{path}/scoreboard?dates={day:%Y%m%d}&limit=300{extra}")
        except Exception as e: print(f"  {name}: playoff scoreboard {day} failed: {e}", file=sys.stderr); j = {}
        for e in (j or {}).get("events", []):
            if (e.get("season") or {}).get("type") != 3: continue
            c = (e.get("competitions") or [{}])[0]
            if note_need and note_need not in " ".join(n.get("headline", "") for n in (c.get("notes") or [])): continue
            if name in ("cbb", "wcbb") and "NCAA" not in " ".join(n.get("headline", "") for n in (c.get("notes") or [])): continue
            side = [(x.get("id"), x.get("team") or {}, bool(x.get("winner"))) for x in c.get("competitors", [])]
            games.append({"date": e.get("date", "")[:10], "done": day <= today and bool(((c.get("status") or {}).get("type") or {}).get("completed")),
                          "side": side, "series": c.get("series") or {}})
        day += datetime.timedelta(days=1)
    done = [g for g in games if g["done"]]
    if not done: return None
    part, out = set(), set()
    for g in games:
        for _, tm, _w in g["side"]:
            n = board_name(tm)
            if n: part.add(n)
    for g in done:
        for _, tm, _w in g["side"]:
            n = board_name(tm)
            if n: played[n] = played.get(n, 0) + 1
        if not series:
            for _, tm, w in g["side"]:
                n = board_name(tm)
                if n and not w: out.add(n)
        elif g["series"].get("completed"):
            wins = {str(x.get("id")): x.get("wins", 0) for x in g["series"].get("competitors", [])}
            if len(wins) == 2:
                lo = min(wins, key=wins.get)
                for cid, tm, _w in g["side"]:
                    n = board_name(tm)
                    if n and str(cid) == lo and wins[lo] < max(wins.values()): out.add(n)
    if series or (played and max(played.values()) >= 2):
        out |= {t["name"] for t in rows if t["name"] not in part}
    left = part - out
    last = max(g["date"] for g in done)   # an unplayed "if necessary" game sits before the last result; a scheduled one after it means more to play
    if len(left) == 1 and not any(not g["done"] and g["date"] >= last for g in games) and not data.get("champion"): data["champion"] = next(iter(left))
    if data.get("champion") and data.get("stage") == "playoffs": data["stage"] = "done"   # (2026-12-27) the champion found here (the feed named none) also ends the season: the WNBA board fell back to "playoffs under way" in December
    for t in rows: t["alive"] = t["name"] not in out
    data.setdefault("first_playoff", min(g["date"] for g in games))
    return f"{len(left)} alive of {len(part)} playoff teams" + (f", champion {data['champion']}" if data.get("champion") else "")

def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

READ_CTX = {
    "nfl": "single-elimination January football punishes a leaky defense",
    "cfb": "a 12-team playoff gauntlet runs a one-sided team off the field",
    "nhl": "goaltending decides best-of-seven series",
    "nba": "offense goes cold in a seven-game series — defense travels",
    "wnba": "offense goes cold in a playoff series — defense travels",
    "mlb": "October is decided by pitching and timely hitting — bats go cold in a short series",
}

def _pick(opts, seed):
    return opts[sum(ord(c) for c in seed) % len(opts)]

def team_read(t, sport, n, maxcat):
    """Playoff-translation read: judges each team by what ACTUALLY wins in the playoffs —
       NFL margin+defense (and close-game luck), NHL possession vs goaltending variance,
       NBA half-court defense vs pace-padded scoring, CFB dominance-vs-schedule."""
    nm = t["name"]; top = t["score"] >= maxcat - 1
    el = max(5, int(n * 0.15)); good = max(10, int(n * 0.40)); half = n * 0.5

    if sport == "nfl":
        pd, off, dfn, win = t["rk_pd"], t["rk_ppg"], t["rk_opp"], t.get("rk_win", t["rk_pd"])
        if win <= el and pd - win >= max(6, int(n * 0.22)):          # record outrunning margin
            return {"v": "caution", "why": _pick([
                f"A record that outruns the margin — #{win} by win%, only #{pd} in point differential. Close-game records don't persist, and single-elimination January is where they come due.",
                f"Winning the games it shouldn't — #{win} record on a #{pd} scoring margin. The blueprint buys margin of victory, not one-score luck; regression is the base case."], nm)}
        if off <= el and dfn > half:                                  # shootout offense, no defense
            return {"v": "fools_gold", "why": _pick([
                f"All gas, no brakes — #{off} offense but a #{dfn} defense. Playoff football tightens and defense travels; the first time they're held near their floor, they're done.",
                f"Shootout-or-bust: a #{off} offense papering over a #{dfn} defense. You can't out-score a real team in January when you can't get a stop. Fade."], nm)}
        if top and pd <= 6 and dfn <= good:                           # the complete, cold-weather profile
            return {"v": "trust", "why": _pick([
                f"Built for January — a real #{pd} point margin AND a #{dfn} defense that travels. No shootout required, no luck baked in; this is the shape that wins when games slow down.",
                f"The two traits that survive single-elimination: dominant margin (#{pd}) and a top-{dfn} defense. Complete and earned — trust it."], nm)}
        if dfn <= el and off > good:                                  # defense-led grinder
            return {"v": "caution", "why": _pick([
                f"Defense-first — a #{dfn} unit keeps every game winnable, which is exactly what holds up in January. The only question is whether a #{off} offense scratches out enough.",
                f"Wins ugly, and that plays in the playoffs — elite #{dfn} defense, but a #{off} offense that can't go cold at the wrong time."], nm)}
        return {"v": "caution", "why": f"A middling profile — leads with its #{min(pd,off,dfn)} unit, but the #{max(pd,off,dfn)} area is where a good playoff team picks it apart."}

    if sport == "nhl":
        ed, sv, cf, ga = t["rk_ed"], t["rk_sv"], t["rk_cf"], t["rk_ga"]
        if sv <= el and cf > half:                                    # hot goalie / PDO
            return {"v": "caution", "why": _pick([
                f"That #{sv} save% is riding variance — they're #{cf} in possession (Corsi), so the goalie is masking thin even-strength play. Playoff save%s regress to the underlying game.",
                f"Goalie-carried: #{sv} in net, only #{cf} driving play. A hot crease wins you a round and loses you the next — the numbers underneath don't back it yet."], nm)}
        if cf <= el and sv > n * 0.45:                                # possession monster, shaky net
            return {"v": "caution", "why": _pick([
                f"Drives play like a champion (#{cf} Corsi) but the goaltending (#{sv}) has to show up. Elite underlying game held hostage to the crease — one hot goalie from a deep run, one cold week from a first-round exit.",
                f"Controls the puck (#{cf}) but can't fully trust the net (#{sv}). The dangerous kind of team: the process says contender, the goaltending says coin flip."], nm)}
        if top and ga > half and ed <= good:                          # run-and-gun, leaky
            return {"v": "fools_gold", "why": _pick([
                f"Outscores its problems in the regular season, but playoff hockey tightens and a #{ga} goals-against is exactly what gets punished when goals dry up in May.",
                f"A run-and-gun look that doesn't translate — #{ed} goal differential built on offense, but #{ga} goal-prevention. Low-event playoff series expose it. Fade."], nm)}
        if top and cf <= good and sv <= good:                         # the real Cup shape
            return {"v": "trust", "why": _pick([
                f"Drives play AND gets saves — underlying numbers (#{cf} Corsi) and goaltending (#{sv}) both hold up, which is the rare combination that survives four rounds. The genuine Cup shape.",
                f"No goaltending asterisk, no possession hole — #{cf} driving play and #{sv} in net. The team you want when the games get low-scoring and tight. Trust it."], nm)}
        # (2026-11-10 fix, user: "theres no #14 spot") name the weak stat -- 5v5 save% isn't one of the card's four chips
        wk_lab, wk_rk = max((("5v5 save %", sv), ("Corsi", cf), ("goals against", ga)), key=lambda x: x[1])
        wk = f"#{wk_rk} in {wk_lab}{' (goaltending, not shown on the card)' if wk_lab == '5v5 save %' else ''}"
        if ed <= 10:
            return {"v": "caution", "why": f"Carried by its #{ed} even-strength goal differential, but its weakest link — {wk} — is the one a seven-game series finds."}
        return {"v": "caution", "why": f"No standout strength (#{ed} even-strength goal differential), and its weakest link — {wk} — is what a seven-game series exposes."}

    if sport in ("nba", "wnba"):
        net, off, dfn = t["rk_pd"], t["rk_ppg"], t["rk_opp"]
        if off <= el and dfn > half:                                  # pace-padded scoring
            return {"v": "fools_gold", "why": _pick([
                f"Scoreboard-stuffing against regular-season pace — but playoff games crawl into the half-court, and a #{dfn} defense can't get the stop when it matters. Points don't travel; defense does.",
                f"All offense (#{off}), no stops (#{dfn} defense). In a half-court playoff series the easy buckets vanish and this profile can't grind one out. Fade."], nm)}
        if dfn <= el:                                                 # defense travels
            return {"v": "trust", "why": _pick([
                f"Elite defense (#{dfn}) — the one trait that shows up every single playoff night. Offense slumps in a series; defense doesn't. The playoff-proof profile.",
                f"Defense wins in May — a #{dfn} unit that travels, forces the half-court, and keeps every game winnable when shots stop falling. Trust it."], nm)}
        if top and net <= el:
            return {"v": "trust", "why": f"A #{net} net rating — the single best predictor of a title run — with no obvious end to attack. Balanced and battle-ready."}
        return {"v": "caution", "why": f"Net-rating-driven (#{net}) but leans one way; the #{max(off,dfn)} end is where a playoff defense makes it uncomfortable."}

    if sport == "mlb":
        rd, off, pit = t["rk_rd"], t["rk_runs"], t["rk_era"]
        if pit > good and (off <= good or rd <= el):                  # offense-carried, pitching lags (the Cubs shape)
            return {"v": "fools_gold", "why": _pick([
                f"A #{off} offense papering over #{pit} pitching. October is started by aces and decided in the bullpen — bats go cold and the staff can't cover. Fade.",
                f"All bats (#{off}), no arms (#{pit} ERA). Playoff runs are built on run prevention; this one gets out-pitched in a short series. The classic trap."], nm)}
        if pit <= el and off <= good:                                 # complete, October-proof
            return {"v": "trust", "why": _pick([
                f"Elite run prevention (#{pit}) with a real lineup — the complete, October-proof shape. Pitching wins in the playoffs and this team has it.",
                f"A #{pit} staff that travels into October, plus enough offense. Built for a short series, not just 162 games. Trust it."], nm)}
        if top and rd <= el:
            return {"v": "trust", "why": f"A #{rd} run differential — the master signal of a title team. Balanced and built for a deep run."}
        return {"v": "caution", "why": f"Run-diff-driven (#{rd}) but tilts one way; the #{max(off, pit)} side is where a playoff series exposes it."}

    # CFB — dominance vs schedule
    cats = [("offense", t["rk_ppg"]), ("scoring defense", t["rk_oppppg"]), ("total defense", t["rk_oppypg"]), ("margin", t["rk_margin"])]
    worst = max(cats, key=lambda c: c[1]); best = min(cats, key=lambda c: c[1]); b, br, w, wr = best[0], best[1], worst[0], worst[1]
    sr = t.get("srsrank", 999)
    off = t["rk_ppg"]   # (2026-11-07) was never set in this branch: a 4/5+ team with SRS #7-15 raised UnboundLocalError and the whole CFB build failed
    if sr > 15 and top:
        return {"v": "fools_gold", "why": _pick([
            f"A schedule mirage — #{br} {b} on paper, but opponent-adjusted they're SRS #{sr}. The record's real; the dominance is inflated against a soft slate. A 12-team gauntlet eats this profile.",
            f"Padded against cupcakes — the #{br} {b} evaporates once you adjust for who they've played (SRS #{sr}). Not a longshot, a warning. Fade."], nm)}
    if top and sr <= 6 and wr <= good:
        return {"v": "trust", "why": _pick([
            f"The genuine article — complete (worst spot: {w} #{wr}) and SRS #{sr} proves it's earned against real teams, not padded. Exactly what wins a 12-team playoff.",
            f"Dominant AND tested — #{br} {b}, no soft category, and a top-{sr} schedule-adjusted rating. This is the one to trust all the way."], nm)}
    if top and off <= el and (t["rk_oppppg"] > half or t["rk_oppypg"] > half):
        return {"v": "fools_gold", "why": f"One-sided — #{off} offense but a defense outside the top half. In a bracket of elite teams, the shootout eventually goes the other way. Fade."}
    if sr <= 6:                                                   # one soft spot, but proven against real teams
        return {"v": "caution", "why": f"Leads with its #{br} {b}; the #{wr} {w} is the one soft spot — but SRS #{sr} says it's done this against a real schedule, not cupcakes."}
    return {"v": "caution", "why": f"Leads with its #{br} {b}; the #{wr} {w} is the crack a playoff-caliber opponent widens — and SRS #{sr} says the schedule hasn't fully tested it yet."}

def make_prediction(scored, maxcat):
    """The banner pick = the team with the best fair title odds (2026-11-16, over-engineering audit). Until then the pick went to
       the team the Read 'trusted', then tier, then index, and never looked at the odds, so the banner could name a different team
       from the board's own favourite (NHL: the Wild at 12% over Carolina at 25%, because Carolina's 5v5 save % ranked 13th and the
       Read's cutoff is 12th). That override was never tested for NBA / WNBA / MLB, was in-sample only for the NHL, and for the NFL
       the simulation's #1 won 6 of 24 against 3 of 24 for the index order. The Read stays on the card as context."""
    priced = [t for t in scored if t.get("p") and t.get("read")]
    cand = priced or [t for t in scored if t.get("read")]
    if not cand: return None
    top = max(cand, key=lambda t: (t.get("p") or 0, t["score"], t["index"])); odds = top.get("fair_odds")
    lead = "the best title odds on the board" if priced else "the best profile on the board (no odds yet)"
    return {"pick": top["name"], "why": f"<b>{top['name']}</b> is the pick — {lead}{f' (fair {odds})' if odds and priced else ''}. The Read: {top['read']['why']}"}

def log_history(name, data):
    """Append a compact dated snapshot of the contenders to data/history/<name>.json (keep last 400 runs — a full season of daily runs, so streaks aren't truncated).
       This is the week-over-week tracker — it's what surfaces season-long consistency + market drift."""
    if data.get("status") == "preseason" or not data.get("teams") or data.get("hist_off"): return
    hp = os.path.join(DATA, "history", f"{name}.json")
    os.makedirs(os.path.dirname(hp), exist_ok=True)
    try: hist = json.load(open(hp, encoding="utf-8"))
    except Exception: hist = []
    # (2026-11-25) mx = how many checks "sc" is out of on this snapshot: NBL went 5 -> 3 and Super Rugby 5 -> 2 that day, so the site's
    # consistency() reads each snapshot on its own scale (a snapshot without mx = 5 for those two, today's MAXCAT for every other board)
    snap = {"date": data["generated"][:10], "gp": data.get("gp_max"), **({"mx": len(data["cats"])} if data.get("cats") else {}),
            "teams": {t["name"]: {"sc": t["score"], "idx": t["index"], "fp": t.get("fair_pct"),
                                  "mkt": t.get("market"), "ev": t.get("ev"), **({"mw": t["mw"]} if t.get("mw") is not None else {})} for t in data["teams"]}}   # mw: CFB's pick order
    # (2026-12-21, user: "board refresh should save picks and odds") the day's picks, as the board showed them: top pick (best title odds),
    # best value (the card crowned "best"), every value play, and the date of the prices they were judged on
    fp_teams = [t for t in data["teams"] if t.get("fair_pct")]
    if fp_teams: snap["top"] = max(fp_teams, key=lambda t: t["fair_pct"])["name"]
    best = next((t["name"] for t in data["teams"] if (t.get("verdict") or {}).get("kind") == "best"), None)
    if best: snap["best"] = best
    if data.get("value_plays"): snap["vp"] = [v["name"] for v in data["value_plays"]]
    if data.get("market_asof"): snap["asof"] = data["market_asof"]
    if data.get("book_dates"): snap["book_dates"] = data["book_dates"]
    if hist and hist[-1]["date"] == snap["date"]: hist[-1] = snap   # same-day re-run replaces
    else: hist.append(snap)
    json.dump(hist[-400:], open(hp, "w", encoding="utf-8"), indent=1)

def _am_int(px):
    """'+450' / 450 / '-120' / 'EVEN' -> American odds as an int (None if it is not a price)."""
    if px is None or isinstance(px, bool): return None
    if isinstance(px, (int, float)): return int(px)
    x = str(px).strip().replace("\u2212", "-").replace("\u2013", "-").replace("+", "")
    if x.lower() in ("even", "ev", "evs"): return 100
    try: return int(float(x))
    except Exception: return None

def archive_entry(data):
    """One refresh as the board showed it: every team's rank, fair %, price, each book's price, EV and tag, plus the day's picks."""
    teams = [t for t in data.get("teams") or [] if t.get("fair_pct") or t.get("market")]
    order = sorted(teams, key=lambda t: -(t.get("fair_pct") or 0))
    best = next((t["name"] for t in teams if (t.get("verdict") or {}).get("kind") == "best"), None)
    return {"at": data.get("generated"), "pct": data.get("season_pct"), "stage": data.get("stage"),
            "asof": data.get("market_asof"), **({"book_dates": data["book_dates"]} if data.get("book_dates") else {}),
            "top": order[0]["name"] if order and order[0].get("fair_pct") else None, "best": best,
            "vp": [v["name"] for v in data.get("value_plays") or []],
            # team -> [rank by fair %, fair %, best price, EV %, tag, {book: price}]
            "teams": {t["name"]: [i + 1, t.get("fair_pct"), t.get("market"), t.get("ev"), (t.get("verdict") or {}).get("kind"),
                                  t.get("books") or {}] for i, t in enumerate(order)}}

def log_archive(name, data):
    """(2026-12-21, user: "when i refresh the boards with fresh odds, the old odds and tags should be saved in the background to reference
       for future use") data/archive/<name>.json: every refresh's prices and tags, never trimmed. The board itself shows only the fresh
       odds; the history file keeps one snapshot a day (a same-day refresh replaces it), so this is where every earlier refresh lives.
       A refresh that changes nothing (same prices, ranks, tags) only moves the last entry's "to"."""
    if data.get("status") == "preseason" or not data.get("teams"): return
    e = archive_entry(data)
    ap = os.path.join(DATA, "archive", f"{name}.json")
    os.makedirs(os.path.dirname(ap), exist_ok=True)
    try: arc = json.load(open(ap, encoding="utf-8"))
    except Exception: arc = {"about": "Every board refresh: at, season %, stage, price date(s), top pick, best value, value plays, and teams = "
                                      "{team: [rank, fair %, best price, EV %, tag, {book: price}]}. 'to' = the last refresh that showed the same.",
                             "log": []}
    same = lambda a, b: {k: v for k, v in a.items() if k not in ("at", "to", "pct")} == {k: v for k, v in b.items() if k not in ("at", "to", "pct")}
    if arc["log"] and same(arc["log"][-1], e): arc["log"][-1]["to"] = e["at"]
    else: arc["log"].append(e)
    with open(ap, "w", encoding="utf-8", newline="\n") as fh: json.dump(arc, fh, separators=(",", ":"), ensure_ascii=False)

def log_prices(name, data):
    """(2026-11-25, user: "save every price the boards see") The permanent price log, data/prices/<name>.json.
       Every build writes down each book's title prices exactly as the board saw them -- the odds feed (FanDuel / DraftKings) and
       pasted screenshots alike -- so a price is never lost when a newer screenshot replaces it, or when a later run the same
       day replaces the history snapshot (which keeps only the best price, not each book's).
       One entry per book per CHANGE: {"book", "from", "to", "odds": {team: American odds}} plus "asof" for a screenshot (the date
       the user read it). A build that sees the same prices only moves "to" (the last time the board showed them). Never trimmed."""
    if data.get("status") == "preseason" or not data.get("teams"): return
    per = {}
    for t in data["teams"]:
        if t.get("books"):
            for b, px in t["books"].items():
                a = _am_int(px)
                if a is not None: per.setdefault(b, {})[t["name"]] = a
        elif t.get("market"):
            a = _am_int(t["market"])
            if a is not None: per.setdefault(data.get("market_name") or "book", {})[t["name"]] = a
    if not per: return
    pp = os.path.join(DATA, "prices", f"{name}.json")
    os.makedirs(os.path.dirname(pp), exist_ok=True)
    try: log = json.load(open(pp, encoding="utf-8")).get("log") or []
    except Exception: log = []
    at = data.get("generated") or now_iso()
    for b, odds in per.items():
        last = next((e for e in reversed(log) if e.get("book") == b), None)
        if last and last.get("odds") == odds and last.get("asof") == data.get("market_asof"):
            last["to"] = at
            continue
        e = {"book": b, "from": at, "to": at}
        if data.get("market_asof"): e["asof"] = data["market_asof"]
        e["odds"] = odds
        log.append(e)
    write_price_log(pp, name, log)

def write_price_log(pp, name, log):
    about = (f"Every title price the {name} board has seen, per book. One entry per change: from/to = the first and last build that "
             "showed these prices (UTC); asof = the date on a pasted screenshot; odds = American. Entries with src 'history' were "
             "rebuilt from the board's saved snapshots (best price only). Written by scripts/build.py log_prices; never trimmed.")
    with open(pp, "w", encoding="utf-8", newline="\n") as f:
        f.write('{\n "about": ' + json.dumps(about) + ',\n "log": [\n')
        f.write(",\n".join("  " + json.dumps(e, ensure_ascii=False, separators=(",", ":")) for e in log))
        f.write("\n ]\n}\n")

def wnba_scoring(season):
    """Per-team scoring from ESPN WNBA byteam (same glossary-index trick as NBA): {team: {ppg, opp, poss, ortg, drtg, nrtg}}.
       Per-100 ratings (2026-11-07): possessions/g = FGA - OREB + TOV + 0.44*FTA, averaged over the team and its opponents.
       Checked against Basketball-Reference for 2026: same team order, net rating within ~0.3 (B-Ref's possession formula runs
       ~3 lower, so its ratings are ~3 points higher on both ends; the gaps between teams match)."""
    try:
        bt = get(f"https://site.web.api.espn.com/apis/common/v3/sports/basketball/wnba/statistics/byteam?region=us&lang=en&contentorigin=espn&season={season}&seasontype=2")
    except Exception:
        return {}
    gloss = {c["name"]: {n: i for i, n in enumerate(c["names"])} for c in bt.get("categories", []) if c.get("names")}
    o = gloss.get("offensive", {})
    need = ("avgPoints", "avgFieldGoalsAttempted", "avgOffensiveRebounds", "avgTurnovers", "avgFreeThrowsAttempted")
    if not all(k in o for k in need): return {}
    out = {}
    for t in bt.get("teams", []):
        nm = t.get("team", {}).get("displayName"); own = opp = None
        for c in t.get("categories", []):
            if c.get("name") != "offensive": continue
            vals = c.get("values", [])
            if max(o[k] for k in need) >= len(vals): continue
            if "opponent" in (c.get("displayName") or "").lower(): opp = vals
            else: own = vals
        if not (nm and own and opp): continue
        pos = lambda v: v[o["avgFieldGoalsAttempted"]] - v[o["avgOffensiveRebounds"]] + v[o["avgTurnovers"]] + 0.44*v[o["avgFreeThrowsAttempted"]]
        poss = (pos(own) + pos(opp)) / 2
        if poss <= 0: continue
        ppg, opg = own[o["avgPoints"]], opp[o["avgPoints"]]
        out[nm] = {"ppg": ppg, "opp": opg, "poss": poss, "ortg": 100*ppg/poss, "drtg": 100*opg/poss, "nrtg": 100*(ppg - opg)/poss}
    return out

# ----------------------------------------------------------------------------- pre-playoff prices (WNBA + MLB, 2026-11-08)
# User 2026-11-08: "for wnba and mlb bp can you add their betting odds before playoffs? i want to see their value" (+ "you can pull
# latest odds from online too"). EV is only ever against PRE-playoff prices -- the user never bets within the playoffs -- and those
# prices stay on the frozen board once the playoffs start, so it shows what the value was going in.
def _ts(s):
    """ISO date or date-time ('2026-09-29T17:08:00Z', '2026-09-27T19:00Z', '2026-09-25') -> aware UTC datetime."""
    s = str(s).strip().replace("Z", "+00:00")
    d = datetime.datetime.fromisoformat(s if "T" in s else s[:10] + "T00:00:00+00:00")
    return d if d.tzinfo else d.replace(tzinfo=datetime.timezone.utc)

def preplayoff_book(fname, season, first_po):
    """data/<fname> = {date, [time], book, source, odds}: a screenshot, a dated sportsbook list found online, or (MLB) the bot's own
       last pre-playoff FanDuel pull. Used only if it is from this season and, once the playoffs have started (first_po = first
       game, ISO UTC), from BEFORE the first game (a timed snapshot may be from that morning; a date-only one must be from an
       earlier day); before the playoffs, only while <= 14 days old. -> (odds by the file's team names, snapshot, its date or None)"""
    try: snap = json.load(open(os.path.join(DATA, fname), encoding="utf-8"))
    except Exception: return {}, {}, None
    try: d0 = datetime.date.fromisoformat(str(snap.get("date"))[:10])
    except Exception: return {}, snap, None
    if not snap.get("odds") or d0.year != int(season): return {}, snap, None
    if first_po:
        ok = _ts(snap["time"]) < _ts(first_po) if snap.get("time") else d0 < _ts(first_po).date()
    else:
        ok = (datetime.date.today() - d0).days <= 14
    return (dict(snap["odds"]) if ok else {}), snap, (d0 if ok else None)

def match_book(names, odds):
    """{book team name: price} -> {board team name: price}: exact, else the board name ends the book name ("Brewers" in "Milwaukee
       Brewers" -- the MLB board uses statsapi's short names, so FanDuel's full names never matched it before 2026-11-08)."""
    canon = lambda x: str(x).lower().replace("d-backs", "diamondbacks")
    out = {}
    for bk, px in odds.items():
        b = canon(bk)
        hit = (next((n for n in names if canon(n) == b), None) or next((n for n in names if b.endswith(" " + canon(n))), None)
               or next((n for n in names if canon(n).endswith(" " + b)), None))
        if hit is not None and hit not in out:
            try: out[hit] = int(px)
            except Exception: pass
    return out

def closed_prediction(pred, rows, champ, what, snap, asof):
    """Pick text once the playoffs have started: the result, then the board's pre-playoff pick with its price and EV."""
    pk = next((t for t in rows if t["name"] == pred["pick"]), {})
    px = (f"; {(snap or {}).get('book', 'the book')} had {pk['market']} on {asof:%b} {asof.day}, EV {pk['ev']:+d}%"
          if pk.get("market") and pk.get("ev") is not None and asof else "")
    going = f"fair {pk.get('fair_odds') or '—'}{px}"
    if champ and champ == pred["pick"]:
        head = f"🏆 <b>{champ}</b> won the {what} — the board's pick going in ({going})."
    elif champ:
        head = f"🏆 <b>{champ}</b> won the {what}. Going in, the board's pick was <b>{pred['pick']}</b> ({going})."
    else:
        head = f"The playoffs are under way. Going in, the board's pick was <b>{pred['pick']}</b> ({going})."
    return {"pick": pred["pick"], "why": head + " Fair odds and EV are frozen at the start of the playoffs — you never bet within them."}

def wnba_postseason(season):
    """(first playoff game as ISO UTC -- None until it has tipped off, champion -- None until the Finals are decided), from ESPN."""
    try:
        st = get(f"https://sports.core.api.espn.com/v2/sports/basketball/leagues/wnba/seasons/{season}/types/3")
        d0 = datetime.date.fromisoformat(st["startDate"][:10])
    except Exception:
        return None, None
    now, first = datetime.datetime.now(datetime.timezone.utc), None
    for k in range(21):   # ESPN's postseason window opens a day or two before the first game
        d = d0 + datetime.timedelta(days=k)
        if d > now.date(): break
        try: sb = get(f"https://site.api.espn.com/apis/site/v2/sports/basketball/wnba/scoreboard?dates={d:%Y%m%d}")
        except Exception: continue
        ts = sorted(e.get("date", "") for e in sb.get("events", []) if (e.get("season") or {}).get("type") == 3)
        if ts: first = ts[0]; break
    if not first or _ts(first) > now: return None, None
    champ = None
    try:
        for e in get("https://site.api.espn.com/apis/site/v2/sports/basketball/wnba/scoreboard?seasontype=3").get("events", []):
            c = (e.get("competitions") or [{}])[0]; ser = c.get("series") or {}
            h = " ".join(n.get("headline", "") for n in c.get("notes", [])).lower()
            if (e.get("season") or {}).get("year") == int(season) and ser.get("completed") and "finals" in h and "semi" not in h:
                w = [x for x in c.get("competitors", []) if x.get("winner")]
                if w: champ = w[0]["team"]["displayName"]
    except Exception:
        pass
    if not champ:   # (2026-12-27) the default scoreboard drops the Finals weeks after they end (Dec: 3 offseason events) -> walk the playoff days
        d = datetime.date.fromisoformat(first[:10])
        while d <= min(now.date(), d0 + datetime.timedelta(days=70)) and not champ:
            try: evs = get(f"https://site.api.espn.com/apis/site/v2/sports/basketball/wnba/scoreboard?dates={d:%Y%m%d}").get("events", [])
            except Exception: evs = []
            for e in evs:
                c = (e.get("competitions") or [{}])[0]; ser = c.get("series") or {}
                h = " ".join(n.get("headline", "") for n in c.get("notes", [])).lower()
                if ser.get("completed") and "finals" in h and "semi" not in h:
                    w = [x for x in c.get("competitors", []) if x.get("winner")]
                    if w: champ = w[0]["team"]["displayName"]
            d += datetime.timedelta(days=1)
    return first, champ

def mlb_postseason(season):
    """statsapi postseason schedule -> (first pitch as ISO UTC -- None until thrown, the field's team names, World Series winner)."""
    try: d = get(f"https://statsapi.mlb.com/api/v1/schedule?sportId=1&season={season}&gameType=F,D,L,W")
    except Exception: return None, [], None
    teams, starts, wins = set(), [], {}
    for dt in d.get("dates", []):
        for g in dt.get("games", []):
            if g.get("gameDate"): starts.append(g["gameDate"])
            for sd in ("away", "home"):
                side = (g.get("teams") or {}).get(sd) or {}; nm = (side.get("team") or {}).get("name")
                if not nm: continue
                teams.add(nm)
                if g.get("gameType") == "W" and (g.get("status") or {}).get("abstractGameState") == "Final" and side.get("isWinner"):
                    wins[nm] = wins.get(nm, 0) + 1
    first = min(starts) if starts else None
    if first and _ts(first) > datetime.datetime.now(datetime.timezone.utc): first = None
    return first, sorted(teams), next((n for n, w in wins.items() if w >= 4), None)

def cal_season(fetch):
    """(2026-11-08) MLB and the WNBA play inside one calendar year, but YEAR flips on Jul 1 (right for the fall leagues). For these two
       that meant May-June would still show LAST season (the WNBA tips off in May, MLB in late March) -- and, built daily, the board
       would be stuck on the old year until July. Season = this calendar year once it has a regular-season game, else last year's: the
       finished board (with its pre-playoff prices) stays up through the offseason, until opening day. SEASON_YEAR still overrides.
       -> (season, fetch(season))"""
    if os.environ.get("SEASON_YEAR"):
        y = int(os.environ["SEASON_YEAR"]); return y, fetch(y)
    y = datetime.datetime.now().year
    d = fetch(y)
    return (y, d) if d else (y - 1, fetch(y - 1))

def build_wnba():
    season, scoring = cal_season(wnba_scoring)   # ESPN tags the WNBA season by its own year (calendar-year league, see cal_season)
    base = {"sport": "WNBA", "season": str(season), "generated": now_iso()}
    if not scoring:
        base.update({"status": "preseason", "odds_remaining": None,
            "note": "The WNBA tips off in May — the blueprint goes live on the first games.", "teams": []})
        return base
    sd = get(f"https://cdn.espn.com/core/wnba/standings?xhr=1&season={season}")
    wl = {}
    def walk(o):
        if isinstance(o, dict):
            if isinstance(o.get("entries"), list):
                for e in o["entries"]:
                    nm = e.get("team", {}).get("displayName"); st = {s.get("name"): s.get("value") for s in e.get("stats", [])}
                    if nm:
                        try: wl[nm] = (int(float(st.get("wins", 0))), int(float(st.get("losses", 0))))
                        except Exception: pass
            for v in o.values(): walk(v)
        elif isinstance(o, list):
            for v in o: walk(v)
    walk(sd)
    rows = []
    for nm, s in scoring.items():
        w, l = wl.get(nm, (0, 0)); g = w + l
        if g == 0: continue
        rows.append({"name": nm, "rec": f"{w}-{l}", "gp": g, "winpct": w/g, "ppg": s["ppg"], "oppppg": s["opp"], "pdg": s["ppg"] - s["opp"],
                     "ortg": s["ortg"], "drtg": s["drtg"], "nrtg": s["nrtg"]})
    if not rows:
        base.update({"status": "preseason", "odds_remaining": None, "note": "The WNBA tips off in May.", "teams": []}); return base
    # Backtest 2026-11-07 (30 champions, 1997-2026, Basketball-Reference season tables; scratchpad wnba_*.py):
    # - per-100 ratings replace per-game ones: the champion was top-6 in Def RATING 27/30 vs top-6 in Opp PPG only 21/30 (pace distorts).
    # - index = net rating alone: champion #1 22/30, avg #1.5, vs #1 17/30, avg #2.0 for the old Net 45 / Def 30 / Win% 25 blend.
    #   Net-only was the ONLY weighting that never lost a half (1997-2011, 2012-26) at season end or at the 75% mark; net rating
    #   already contains defense, so the separate defense/win% weights only diluted it.
    # - fair odds = softmax(0.32 x net rating): the old index^3 x tier with a 24% cap priced the favourite ~24% while the
    #   model's #1 won 20/30. Log-loss on the champion: 1.06 vs 1.82 old vs 2.02 equal odds; at the 75% mark 1.22 vs 2.08;
    #   better in both halves; b fit on 2012-26 only (0.32; the 1997-2011 era was chalkier). 2012-26: favourite priced ~57%, won 9/15.
    rk_pd = ranks(rows, "nrtg", True); rk_opp = ranks(rows, "drtg", False); rk_ppg = ranks(rows, "ortg", True)
    for t in rows:
        t["rk_pd"], t["rk_opp"], t["rk_ppg"] = rk_pd[t["name"]], rk_opp[t["name"]], rk_ppg[t["name"]]
        t["q"] = [t["winpct"] >= 0.680, t["rk_pd"] <= 4, t["rk_opp"] <= 6]   # Win% / Net rating top-4 / Def rating top-6
        t["score"] = sum(t["q"])
    nn = norm(rows, "nrtg", True)
    for t in rows: t["index"] = round(nn[t["name"]], 1)
    for t in rows: t["read"] = team_read(t, "wnba", len(rows), 3)
    # field: every team in-season; once every team has played its full schedule, the top 8 by record (the playoff field)
    done = min(t["gp"] for t in rows) >= SEASON_GAMES["wnba"]
    field = sorted(rows, key=lambda t: (-t["winpct"], -t["nrtg"]))[:8] if done else rows
    z = {t["name"]: math.exp(0.32 * t["nrtg"]) for t in field}; zs = sum(z.values())
    for t in rows:
        t["p"] = z.get(t["name"], 0) / zs if zs else 0
        t["fair_odds"] = american(t["p"]) if t["p"] else None
    # Prices: no odds feed carries WNBA futures (the Odds API never has), so EV is against data/wnba_book.json -- the user's
    # screenshot or a dated sportsbook list found online -- pre-playoff only, and kept once the playoffs start (see preplayoff_book).
    first_po, champ = wnba_postseason(season)
    odds, snap, asof = preplayoff_book("wnba_book.json", season, first_po)
    attach(rows, [t for t in rows if t["p"] > 0], match_book([t["name"] for t in rows], odds))
    pred = make_prediction(rows, 3)
    if first_po and pred: pred = closed_prediction(pred, rows, champ, f"{season} WNBA title", snap, asof)
    rows.sort(key=lambda t: (-t["score"], -t["index"]))
    base.update({"odds_remaining": None, "prediction": pred, "season_pct": season_pct(rows, "wnba"),
        "market_name": snap.get("book", "your book"), "market_asof": f"{asof:%b} {asof.day}" if asof else None,
        "stage": ("done" if champ else "playoffs") if first_po else "regular", "window_closed": bool(first_po),
        "first_playoff": first_po, "champion": champ,
        "hist_off": done,   # (2026-11-07) the regular season is over -> the board can't change; daily snapshots only padded the streak badges all offseason
        "gp_min": min(t["gp"] for t in rows), "gp_max": max(t["gp"] for t in rows),
        "cats": ["Win% ≥.680", "Net rtg top-4", "Def rtg top-6"], "labels": ["Win%", "Net rtg", "Def rtg"],
        "teams": [{"name": t["name"], "rec": t["rec"], "score": t["score"], "index": t["index"],
            "q": [bool(x) for x in t["q"]],
            "vals": [f"{t['winpct']:.3f}", f"{t['nrtg']:+.1f} #{t['rk_pd']}", f"{t['drtg']:.1f} #{t['rk_opp']}"],
            "rtg": round(t["pdg"], 1),
            "fair_pct": round(t["p"]*100, 1) if t.get("p") else None, "fair_odds": t.get("fair_odds"),
            "market": t.get("market"), "books": t.get("books"), "ev": t.get("ev"), "verdict": t.get("verdict"), "read": t.get("read")} for t in rows if t["score"] >= 1 or t["p"] >= 0.01],
        "rtgs": {t["name"]: round(t["pdg"], 1) for t in rows}})   # every team, for the matchup sim
    return base

def mlb_data(season):
    """Blueprint stats via CI-safe curl: statsapi (Win%/RunDiff/RBI/ERA, + pBABIP and DEF computed) joined
       by id with Baseball Savant OAA (the DRS metric). WAR is the one blueprint category with no curl-able
       source (FanGraphs is Cloudflare-blocked) — ERA stands in for it. /blueprint has the true 7 via Chrome."""
    try:
        st = get(f"https://statsapi.mlb.com/api/v1/standings?leagueId=103,104&season={season}&standingsTypes=regularSeason")
    except Exception:
        return {}
    by = {}
    for rec in st.get("records", []):
        for t in rec.get("teamRecords", []):
            tid = t["team"]["id"]; w = t.get("wins", 0); l = t.get("losses", 0); g = w + l
            if g == 0: continue
            by[tid] = {"name": t["team"]["name"], "w": w, "l": l, "gp": g, "winpct": w/g, "rd": t.get("runDifferential", 0), "oaa": None}
    if not by:
        return {}   # no regular-season game yet (offseason / spring training): cal_season falls back to last season
    for grp in ("hitting", "pitching", "fielding"):
        try:
            d = get(f"https://statsapi.mlb.com/api/v1/teams/stats?season={season}&group={grp}&stats=season&sportId=1")
            for s in d.get("stats", [{}])[0].get("splits", []):
                tid = s["team"]["id"]
                if tid not in by: continue
                stt = s["stat"]
                if grp == "hitting":
                    by[tid]["rbi"] = float(stt.get("rbi", 0) or 0)
                elif grp == "pitching":
                    by[tid]["era"] = float(stt.get("era", 9) or 9)
                    H, HR, SO, AB, SF = [float(stt.get(k, 0) or 0) for k in ("hits", "homeRuns", "strikeOuts", "atBats", "sacFlies")]
                    den = AB - SO - HR + SF; by[tid]["pbabip"] = round((H - HR)/den, 3) if den else 0.300
                elif grp == "fielding":
                    by[tid]["deff"] = float(stt.get("fielding", 0) or 0)
        except Exception:
            pass
    try:   # Baseball Savant Outs Above Average = DRS (the one external source; graceful if it fails)
        txt = get_text(f"https://baseballsavant.mlb.com/leaderboard/outs_above_average?type=Fielding_Team&year={season}&csv=true")
        lines = txt.strip().split("\n"); hdr = [h.strip('"') for h in lines[0].replace("﻿", "").split(",")]
        oi, ti = hdr.index("outs_above_average"), hdr.index("team_id")
        for ln in lines[1:]:
            c = ln.split(",")
            try: tid = int(c[ti].strip('"'))
            except Exception: continue
            if tid in by: by[tid]["oaa"] = float(c[oi])
    except Exception:
        pass
    return {v["name"]: v for v in by.values() if "era" in v and "rbi" in v}

def build_mlb():
    season, data = cal_season(mlb_data)   # calendar-year league (see cal_season)
    base = {"sport": "MLB", "season": str(season), "generated": now_iso()}
    if not data:
        base.update({"status": "preseason", "odds_remaining": None,
            "note": "MLB opens in late March — the blueprint goes live on the first games.", "teams": []})
        return base
    rows = [{"name": nm, "conf": "AL" if nm in MLB_AL else "NL", "rec": f"{d['w']}-{d['l']}", "gp": d["gp"],
             "winpct": d["winpct"], "rd": d["rd"], "rdg": d["rd"]/d["gp"], "rbi": d.get("rbi", 0), "era": d.get("era", 9),
             "pbabip": d.get("pbabip", 0.300), "deff": d.get("deff", 0), "oaa": d.get("oaa")} for nm, d in data.items()]
    oaa_rows = [t for t in rows if t["oaa"] is not None]; has_oaa = len(oaa_rows) >= 10
    rk_rd = ranks(rows, "rd", True); rk_rbi = ranks(rows, "rbi", True); rk_era = ranks(rows, "era", False)
    rk_pb = ranks(rows, "pbabip", False); rk_def = ranks(rows, "deff", True)
    rk_drs = ranks(oaa_rows, "oaa", True) if has_oaa else {}
    for t in rows:
        t["rk_rd"], t["rk_rbi"], t["rk_era"] = rk_rd[t["name"]], rk_rbi[t["name"]], rk_era[t["name"]]
        t["rk_pb"], t["rk_def"], t["rk_drs"] = rk_pb[t["name"]], rk_def[t["name"]], rk_drs.get(t["name"], 99)
        # Win% / RBI / RunDiff / ERA(≈WAR) / pBABIP / DEF / DRS(OAA)
        t["q"] = [t["winpct"] > 0.543, t["rk_rbi"] <= 11, t["rk_rd"] <= 10, t["rk_era"] <= 10,
                  t["rk_pb"] <= 17, t["rk_def"] <= 15, t["rk_drs"] <= 15]
        t["rk_runs"] = t["rk_rbi"]   # alias for team_read
        t["score"] = sum(t["q"])
    nrd = norm(rows, "rd", True); nrb = norm(rows, "rbi", True); ner = norm(rows, "era", False)
    npb = norm(rows, "pbabip", False); ndf = norm(rows, "deff", True); nw = norm(rows, "winpct", True)
    ndr = norm(oaa_rows, "oaa", True) if has_oaa else {}
    for t in rows:
        t["index"] = round(nrd[t["name"]]*.22 + ner[t["name"]]*.16 + ndr.get(t["name"], 50)*.14 + nrb[t["name"]]*.13
                           + nw[t["name"]]*.12 + npb[t["name"]]*.12 + ndf[t["name"]]*.11, 1)
    for t in rows: t["read"] = team_read(t, "mlb", len(rows), 7)
    pool = [t for t in rows if t["score"] >= 1]; tm = {7: 1.9, 6: 1.6, 5: 1.3, 4: 1.0, 3: 0.7, 2: 0.5, 1: 0.35}   # 1-2/7 board teams priced at the bottom of the ladder
    tot = sum((max(t["index"], 5)**3)/1e5*tm.get(t["score"], 0.5) for t in pool)
    for t in pool: t["p"] = ((max(t["index"], 5)**3)/1e5*tm.get(t["score"], 0.5))/tot if tot else 0
    cap_odds(pool, 0.18)   # MLB is low-chalk (huge playoff variance) -> let the field stay wide
    # (2026-11-08) once the 12-team playoff field is set only those teams can win: zero the rest and renormalise the field -- what the
    # 2026-11-07 price backtest did before the playoffs (model renormalised over the teams the book listed). Until now the board left
    # ~14% on teams that missed the playoffs, understating every playoff team's fair odds and EV.
    first_po, po_teams, champ_full = mlb_postseason(season)
    names = [t["name"] for t in rows]
    field = set(match_book(names, {n: 0 for n in po_teams}))
    if len(field) >= 12:
        fs = sum(t["p"] for t in pool if t["name"] in field)
        for t in pool:
            t["p"] = t["p"] / fs if fs and t["name"] in field else 0
            t["fair_odds"] = american(t["p"]) if t["p"] else None
    champ = next(iter(match_book(names, {champ_full: 0})), None) if champ_full else None
    # Prices: live FanDuel until the first pitch of the playoffs, never in-playoff prices (the user never bets within them). Once the
    # field is set, each pre-playoff pull is also saved to data/mlb_book.json, so the frozen board keeps EV against FanDuel's last
    # pre-playoff prices (a screenshot or online list saved there works the same way).
    fd, rem, snap, asof = {}, None, {}, None
    if not first_po:
        live, rem = fetch_futures("baseball_mlb_world_series_winner")
        fd = with_books(match_book(names, live), live, lambda o: match_book(names, o))
        if live and len(field) >= 12:
            try:
                with open(os.path.join(DATA, "mlb_book.json"), "w", encoding="utf-8") as f:
                    json.dump({"date": datetime.date.today().isoformat(), "time": now_iso(), "book": "FanDuel / DraftKings",
                               "source": "auto-saved by the bot: the better of FanDuel and DraftKings via the Odds API, the last pull before the first playoff game",
                               "odds": live}, f, indent=1)
            except Exception:
                pass
    if not fd:
        odds, snap, asof = preplayoff_book("mlb_book.json", season, first_po)
        fd = match_book(names, odds)
    attach(rows, pool, fd)
    pred = make_prediction([t for t in rows if t["name"] in field] if len(field) >= 12 else rows, 7)
    if first_po and pred: pred = closed_prediction(pred, rows, champ, f"{season} World Series", snap, asof)
    rows.sort(key=lambda t: (-t["score"], -t["index"]))
    base.update({"odds_remaining": rem, "prediction": pred, "season_pct": season_pct(rows, "mlb"), "mlb_waronly": True,
        "hist_off": bool(first_po),   # (2026-11-08, MLB now built daily) frozen once the playoffs start -> no daily history all offseason
        "market_name": snap.get("book", "FanDuel") if snap else "FanDuel", "market_asof": f"{asof:%b} {asof.day}" if (fd and asof) else None,
        "stage": ("done" if champ else "playoffs") if first_po else "regular", "window_closed": bool(first_po),
        "first_playoff": first_po, "champion": champ,
        "gp_min": min(t["gp"] for t in rows), "gp_max": max(t["gp"] for t in rows),
        "cats": ["Win% >.543", "RBI top-11", "Run diff top-10", "ERA top-10 (≈WAR)", "pBABIP top-17", "DEF top-15", "DRS top-15"],
        "labels": ["Win%", "RBI", "Run diff", "ERA", "pBABIP", "DEF", "DRS"],
        "teams": [{"name": t["name"], "conf": t["conf"], "rec": t["rec"], "score": t["score"], "index": t["index"],
            "q": [bool(x) for x in t["q"]],
            "vals": [f"{t['winpct']:.3f}", f"{t['rbi']:.0f} #{t['rk_rbi']}", f"{t['rd']:+.0f} #{t['rk_rd']}", f"{t['era']:.2f} #{t['rk_era']}",
                     f"{t['pbabip']:.3f} #{t['rk_pb']}", f"{t['deff']:.3f} #{t['rk_def']}", (f"{t['oaa']:+.0f} #{t['rk_drs']}" if t['oaa'] is not None else "n/a")],
            "rtg": round(t["rdg"], 2),
            "fair_pct": round(t["p"]*100, 1) if t.get("p") else None, "fair_odds": t.get("fair_odds"),
            "market": t.get("market"), "books": t.get("books"), "ev": t.get("ev"), "verdict": t.get("verdict"), "read": t.get("read")} for t in rows if t["score"] >= 1],
        "rtgs": {t["name"]: round(t["rdg"], 2) for t in rows}})   # every team, for the matchup sim
    return base

# ----------------------------------------------------------------------------- College basketball (men + women)
CBB_BET_URL = {"wcbb": [["DraftKings", "https://sportsbook.draftkings.com/leagues/basketball/wncaab?category=futures&subcategory=champion"],
                         ["FanDuel", "https://sportsbook.fanduel.com/navigation/ncaaw?tab=national-champion"]]}   # links from the user, 2026-12-15
def build_college_bb(key):
    """Scoring lives in scripts/cbb.py (pandas). Men's market = FanDuel via the Odds API. The Odds API has no women's
       futures and the user doesn't use Kalshi (2026-11-06), so the women's market is the user's sportsbook screenshot in
       data/wcbb_fd.json (saved from the site's 📷 Update prices box, or by hand), shown while it's <= 14 days old."""
    import cbb as C
    fd_raw, rem, asof, alt_raw, mname, alt_name, xb_raw = {}, None, None, None, "FanDuel", None, {}
    if key == "cbb":
        both, rem = fetch_futures("basketball_ncaab_championship_winner"); bk = getattr(both, "books", {})
        fd_raw = {n: v["FanDuel"] for n, v in bk.items() if "FanDuel" in v}; alt_raw = {n: v["DraftKings"] for n, v in bk.items() if "DraftKings" in v}
        # (2026-12-09) the other feed books (BetMGM, theScore Bet) ride along per book; cbb.py matches each to the board's names
        xb_raw = {b: {n: v[b] for n, v in bk.items() if b in v} for b in BOOKS.values() if b not in ("FanDuel", "DraftKings")}
        xb_raw = {b: m for b, m in xb_raw.items() if m}
        if not fd_raw: fd_raw, alt_raw = alt_raw, None   # DraftKings only
    else:
        snap = {}
        try: snap = load_pasted("wcbb_fd.json")
        except Exception: pass
        d0 = snap.get("date")
        if snap.get("odds") and d0 and (datetime.date.today() - datetime.date.fromisoformat(d0)).days <= 14:
            dd = datetime.date.fromisoformat(d0)
            fd_raw, asof, mname = snap["odds"], f"{dd:%b} {dd.day}", snap.get("book", "FanDuel")
    base = C.build(key, DATA, fd_raw, YEAR, alt_raw, xb_raw)
    base["generated"] = now_iso(); base["odds_remaining"] = rem; base["market_asof"] = asof
    base["market_name"] = mname; base["alt_name"] = alt_name
    if key in CBB_BET_URL: base["bet_url"] = CBB_BET_URL[key]   # (2026-12-15) "Bet at" links on the board header
    if base.get("status") == "preseason": return base
    rows = base["teams"]; two = {}; bk_has_fd = alt_raw is not None   # fd_raw holds DraftKings when the feed had no FanDuel (alt_raw None then)
    for t in rows:
        t["fair_pct"] = round(t["p"] * 100, 1) if t["p"] else None; t["fair_odds"] = american(t["p"]) if t["p"] else None; t["read"] = None
        xb = t.pop("xb", None) or {}
        if key == "cbb" and (t.get("alt") is not None or xb):   # several books: show each on the card, price the EV off the best one
            fdn = "DraftKings" if not bk_has_fd else "FanDuel"
            two[t["name"]] = {**({fdn: t["mk"]} if t.get("mk") is not None else {}), **({"DraftKings": _price_num(t["alt"])} if t.get("alt") is not None else {}), **xb}
            t["mk"] = max(two[t["name"]].values(), key=_dec); t["alt"] = None
        elif key == "cbb" and t.get("mk") is not None and (alt_raw is not None or xb_raw): two[t["name"]] = {"FanDuel" if bk_has_fd else "DraftKings": t["mk"]}
    px = Prices({t["name"]: t["mk"] for t in rows if t.get("mk") is not None}); px.books = two
    if key == "cbb": px = second_book("cbb", px, [t["name"] for t in rows])   # + the user's DraftKings screenshot, if one is fresh
    attach(rows, [t for t in rows if t["p"] > 0], px)
    top = max(rows, key=lambda t: t["p"]) if rows else None
    if top:
        src = "preseason roster projection" if base.get("use_pre") else "blueprint (index × fair odds)"
        conf = "" if not base.get("use_pre") else (" — lineup confirmed in real games" if top.get("confirmed") else " — lineup NOT yet confirmed in real games")
        base["prediction"] = {"pick": top["name"], "why": f"<b>{top['name']}</b> is the model's #1 by the {src} (fair {top['fair_odds']}){conf}."}
    base.update({"season_pct": season_pct(rows, key) if any(t["gp"] for t in rows) else 0,
                 "gp_min": min(t["gp"] for t in rows) if rows else 0, "gp_max": max(t["gp"] for t in rows) if rows else 0})
    for t in rows: t.pop("p", None)
    return base

def _mls_key(s):
    s = re.sub(r"[^a-z ]", " ", str(s).lower().replace("saint", "st"))
    return re.sub(r"\s+", " ", re.sub(r"\b(fc|sc|cf|the|united|city)\b", " ", s)).strip()

def build_mls():
    """MLS Cup board (added 2026-11-06, user: "Add MLS to the site blueprint"). The engine is Node: scripts/mls/soccer.mjs,
       copied from baseball-blueprint/pro. It fits Poisson team ratings (attack x defence x home edge, 240-day half-life)
       and runs 20,000 simulations of the remaining regular season plus the whole playoff bracket.
       Tiers = the every-champion profile: all 15 champions 2010-25 had all 5 at the start of the playoffs, and a hidden
       season's champion still did 11/15.
       Market: no odds feed has MLS Cup futures and the user doesn't use Kalshi, so it is the user's hand-entered DraftKings
       screenshot in data/mls_dk.json, shown while it is <= 14 days old."""
    import subprocess, tempfile
    out = os.path.join(tempfile.gettempdir(), "mls_export.json")
    run_engine(["node", os.path.join(HERE, "scripts", "mls", "soccer.mjs"), "mls", "--export", out])
    E = json.load(open(out, encoding="utf-8"))
    # betting window (2026-11-07 fix): the engine now FREEZES the odds at the start of the playoffs (before, its sim ignored playoff results and
    # eliminated clubs kept their odds). Once a playoff match is played: EV only against a screenshot saved BEFORE the first playoff match of
    # this season, and no value play (the user never bets within the playoffs).
    stage = E.get("stage") or "regular"; closed = stage in ("playoffs", "done"); first = E.get("first_playoff")
    snap = {}
    try: snap = load_pasted("mls_dk.json")
    except Exception: pass
    asof = snap.get("date")
    d0 = datetime.date.fromisoformat(asof) if asof else None
    pre_px = bool(snap.get("odds")) and d0 is not None and bool(first) and d0.isoformat() < first and d0.year == int(E["season"])
    fresh = (not closed and bool(snap.get("odds")) and d0 is not None and (datetime.date.today() - d0).days <= 14) or (closed and pre_px)
    # index (2026-11-06): the engine's champion-weighted index -- Win% 25 · Overall 25 · Attack 20 · Form8 15 · Form5 15, each 0-100
    # across all teams (hidden-season test: champion's avg rank in the playoff field 2.7 vs 3.5 for the old overall-rating-only
    # index). Falls back to the overall rating scaled 0-100 if the export has no idx.
    smin, smax = min(t["str"] for t in E["teams"]), max(t["str"] for t in E["teams"])
    old_idx = lambda t: round(100 * (t["str"] - smin) / (smax - smin), 1) if smax > smin else 50.0
    rows = [{"name": t["name"], "conf": "East" if t["conf"] == "E" else "West", "rec": f"{t['w']}-{t['l']}-{t['d']} · {t['pts']} pts",
             "gp": t["gp"], "score": t["score"], "q": t["q"], "vals": t["vals"], "rtg": t["rtg"], "p": t["p"], "conf_pct": round(100 * t["pconf"], 1),
             "index": t["idx"] if t.get("idx") is not None else old_idx(t),
             "alive": t.get("alive"), "next": t.get("next"), "champion": bool(E.get("champion")) and t["name"] == E.get("champion"), "bet_ok": not closed} for t in E["teams"]]
    for t in rows:
        t["fair_pct"] = round(t["p"] * 100, 1) if t["p"] else None
        t["fair_odds"] = american(t["p"]) if t["p"] else None
        t["read"] = None
    fd = {}
    if fresh:
        keys = {_mls_key(t["name"]): t["name"] for t in rows}
        for nm, price in snap["odds"].items():
            k = _mls_key(nm)
            hit = keys.get(k) or next((v for kk, v in keys.items() if kk.startswith(k) or k.startswith(kk)), None)
            if hit: fd[hit] = int(price)
    attach(rows, [t for t in rows if t["p"] > 0], fd)
    for t in rows:   # a +EV price on a team that misses the every-champion profile is not a bet on this board
        v = t.get("verdict") or {}
        if t["score"] < 5 and v.get("kind") in ("value", "small", "longshot"):
            t["verdict"] = {"kind": "trap", "label": "fails profile", "ev": v.get("ev")}
    rows.sort(key=lambda t: (-t["score"], -t["p"]))   # tier first, then title odds (the order the cards show)
    top = max(rows, key=lambda t: t["p"])
    if closed:
        alive = [t["name"] for t in sorted(rows, key=lambda t: -t["p"]) if t.get("alive")]
        status = (f"<b>{E['champion']}</b> won MLS Cup {E['season']}." if stage == "done" and E.get("champion")
                  else f"Still alive: {', '.join(alive)}." if alive else "The playoffs are underway.")
        why = (f"{status} Going into the playoffs the model's #1 was <b>{top['name']}</b>: {top['fair_pct']}% to win MLS Cup (fair {top['fair_odds']}). "
               f"The betting window is closed: these fair odds are frozen at the start of the playoffs (you don't bet within the playoffs)"
               + (f"; EV is against the prices you saved before them ({d0:%b} {d0.day})." if fresh else ", so no EV is shown against in-playoff prices."))
    else:
        why = (f"<b>{top['name']}</b> is the model's #1: {top['fair_pct']}% to win MLS Cup (fair {top['fair_odds']}) and {top['conf_pct']}% to win the {top['conf']}. "
               + (f"{E['games_left']} regular-season games left are simulated, then the full bracket ({E['sims']:,} runs)." if E["games_left"]
                  else f"Seeding is final; the full bracket is simulated ({E['sims']:,} runs). Betting window open until the first playoff match."))
    base = {"sport": "MLS", "season": str(E["season"]), "generated": now_iso(), "cats": E["cats"], "labels": E["labels"], "teams": rows,
            "odds_remaining": None, "market_name": snap.get("book", "DraftKings"), "market_asof": f"{d0:%b} {d0.day}" if fresh else None,
            "games_left": E["games_left"], "sims": E["sims"], "stage": stage, "window_closed": closed, "first_playoff": first, "champion": E.get("champion"),
            "prediction": {"pick": top["name"], "why": why},
            "season_pct": 100 if closed else season_pct(rows, "mls"), "gp_min": min(t["gp"] for t in rows), "gp_max": max(t["gp"] for t in rows),
            "hist_off": stage == "done"}   # a finished board doesn't change -> no daily history (streaks would keep growing in the offseason)
    for t in rows: t.pop("p", None)
    return base

def _college_key(s):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z ]", " ", str(s).lower().replace("&", "and"))).strip()

CBOARD = {"fcs": {"sport": "FCS", "conf": "FCS", "title": "FCS title", "alt": "the plain power rating alone",
                   "field": "The 24-team field is announced the Sunday before Thanksgiving."},
          "chk": {"sport": "College hockey", "conf": "D1", "title": "national title", "alt": "the every-champion profile model",
                   "field": "The 16-team field is set on selection Sunday in late March."},
          "wcvb": {"sport": "Women's college volleyball", "conf": "D1", "title": "national title", "alt": "the plain power rating alone",
                   "field": "The 64-team field is announced on selection Sunday (the Sunday after Thanksgiving)."}}

def build_fcs(): return _build_college("fcs")
def build_wcvb(): return _build_college("wcvb")   # women's college volleyball (2026-12-20, user: "add women's volleyball to site"): same engine, wcvb.mjs adapter
def build_chk(): return _build_college("chk")   # men's college hockey (2026-11-10, user: "add college hockey to site"): same engine, chk.mjs adapter

def _build_college(sk):
    """FCS national-title board (added 2026-11-06, user: "add fcs to site"). The engine is Node: scripts/college/run.mjs fcs, copied
       from baseball-blueprint/college (run.mjs + lib.mjs + fcs.mjs, keep in sync). ESPN FCS scoreboards (groups=81); every team's
       numbers come from game results (SRS, two-way adjusted offense/defense, RPI, win% vs the top teams).
       Tiers = the every-champion profile (all 15 champions 2010-25 cleared all 5 before the bracket). Index = SRS 30 · adj defense 20
       · RPI 20 · adj offense 15 · win% 15. Fair odds = tier x index^k, tuned on past seasons' boards as of the same date (the bracket
       model once the 24-team field is set); the plain-rating ("rating-only") odds ride along as a check.
       Verdict: PAPER -- at the bracket the #1 pick won 10/15, but 9 of those 10 were North Dakota State (now FBS).
       Market: no odds feed and no Kalshi -> the user's screenshot in data/fcs_book.json, if any, shown while <= 14 days old."""
    import subprocess, tempfile
    C = CBOARD[sk]
    out = os.path.join(tempfile.gettempdir(), f"{sk}_export.json")
    run_engine(["node", os.path.join(HERE, "scripts", "college", "run.mjs"), sk, "--export", out])
    E = json.load(open(out, encoding="utf-8"))
    snap = {}
    try: snap = load_pasted(f"{sk}_book.json")
    except Exception: pass
    asof = snap.get("date")
    d0 = datetime.date.fromisoformat(asof) if asof else None
    # betting window (2026-11-07 fix): once a bracket game is played the engine FREEZES the board at the start of the bracket; EV then only vs a
    # screenshot dated before the first bracket game of this season, and no value play (the user never bets within the playoffs)
    stg = E.get("stage") or ("field" if E["field_known"] else "regular"); closed = stg in ("playoffs", "done"); first = E.get("first_playoff")
    pre_px = bool(snap.get("odds")) and d0 is not None and bool(first) and d0.isoformat() < first and d0.year == int(E["season"])
    fresh = (not closed and bool(snap.get("odds")) and d0 is not None and (datetime.date.today() - d0).days <= 14) or (closed and pre_px)
    if not E.get("teams"): raise RuntimeError(f"{C['sport']} engine returned no teams for {E.get('season')}")
    chk_open = datetime.date.today() >= datetime.date(int(E["season"]), 3, 1)   # college hockey: bets only from March 1 (see value_plays)
    rows = [{"name": t["name"], "conf": C["conf"], "rec": t["rec"], "gp": t["gp"], "score": t["score"], "q": t["q"], "vals": t["vals"],
             "index": t["idx"], "rtg": t["srs"], "p": t["p"], "alt_p": t["alt"], "alt_pct": round(100 * t["alt"], 1),
             "srsrank": t["r_srs"], "sosrank": t["r_sos"], "in_field": t["in_field"],
             "alive": t.get("alive"), "champion": bool(t.get("champion")), "bet_ok": not closed and (sk != "chk" or chk_open)} for t in E["teams"]]
    for t in rows:
        t["fair_pct"] = round(t["p"] * 100, 1) if t["p"] else None
        t["fair_odds"] = american(t["p"]) if t["p"] else None
        t["read"] = None
    fd = {}
    if fresh:
        keys = {_college_key(t["name"]): t["name"] for t in rows}
        for nm, price in snap["odds"].items():
            k = _college_key(nm)
            hit = keys.get(k) or next((v for kk, v in keys.items() if kk.startswith(k) or k.startswith(kk)), None)
            if hit: fd[hit] = int(price)
    attach(rows, [t for t in rows if t["p"] > 0], fd)
    for t in rows:
        mk = t.get("mk")
        t["alt_ev"] = round((t["alt_p"] * ((1 + mk / 100) if mk > 0 else (1 + 100 / abs(mk))) - 1) * 100) if mk is not None and t["alt_p"] > 0 else None
        v = t.get("verdict") or {}
        if sk == "chk" and v.get("kind") in ("value", "small", "longshot") and not chk_open:   # shortlist only before March 1
            t["verdict"] = {"kind": "trap", "label": "too early", "ev": v.get("ev")}
        elif sk == "chk" and v.get("kind") in ("value", "small", "longshot") and t["p"] < sorted((x["p"] for x in rows), reverse=True)[min(4, len(rows) - 1)]:
            t["verdict"] = {"kind": "trap", "label": "outside top 5", "ev": v.get("ev")}
        elif sk == "fcs" and v.get("kind") in ("value", "small", "longshot") and t["score"] < 5:   # FCS-only checks (the hockey profile isn't trusted)
            t["verdict"] = {"kind": "trap", "label": "fails profile", "ev": v.get("ev")}
        elif sk == "fcs" and v.get("kind") in ("value", "small") and (t["alt_ev"] or -1) < 0:
            t["verdict"] = {"kind": "trap", "label": "rating disagrees", "ev": v.get("ev")}
    rows.sort(key=lambda t: (-t["score"], -t["p"]))   # tier first, then fair title odds
    top = max(rows, key=lambda t: t["p"])
    if closed:
        alive = [t["name"] for t in sorted(rows, key=lambda t: -t["p"]) if t.get("alive")]
        status = (f"<b>{E['champion']}</b> won the {E['season']} {C['title']}." if stg == "done" and E.get("champion")
                  else f"{len(alive)} teams still alive: {', '.join(alive[:6])}{' …' if len(alive) > 6 else ''}.")
        why = (f"{status} Going into the playoffs the model's #1 was <b>{top['name']}</b>: {top['fair_pct']}% to win the {C['title']} (fair {top['fair_odds']}). "
               f"The betting window is closed: these fair odds are frozen at the start of the bracket (you don't bet within the playoffs)"
               + (f"; EV is against the prices you saved before it ({d0:%b} {d0.day})." if fresh else ", so no EV is shown against in-playoff prices."))
    else:
        stage = (f"Field set ({E['field_size']} teams) — odds over the bracket only; betting window open until the first bracket game." if E["field_known"]
                 else f"Pre-bracket: odds over every {C['conf']} team, tuned on past seasons' boards as of this date. {C['field']}")
        why = (f"<b>{top['name']}</b> is the model's #1: {top['fair_pct']}% to win the {C['title']} (fair {top['fair_odds']}); "
               f"{C['alt']} gives {top['alt_pct']}%. {stage}")
    base = {"sport": C["sport"], "season": str(E["season"]), "alt_name": E.get("alt_name"), "generated": now_iso(), "cats": E["cats"], "labels": E["labels"], "teams": rows,
            "odds_remaining": None, "market_name": snap.get("book", "DraftKings"), "market_asof": f"{d0:%b} {d0.day}" if fresh else None,
            "field_known": E["field_known"], "stage": stg, "window_closed": closed, "first_playoff": first, "champion": E.get("champion"),
            "prediction": {"pick": top["name"], "why": why},
            "season_pct": 100 if closed else season_pct(rows, sk), "gp_min": E["gp_min"], "gp_max": E["gp_max"],
            "hist_off": stg == "done"}   # a finished board doesn't change -> no daily history
    if sk == "chk": base["bet_from"] = f"{E['season']}-03-01"
    for t in rows:
        for k in ("p", "alt_p"): t.pop(k, None)
    return base

def build_cfl():
    """CFL Grey Cup board (added 2026-11-06, user: "add grey cup to site ... or cfl"). The engine is Node: scripts/college/cfl.mjs,
       copied from baseball-blueprint/college (keep in sync). It reads Wikipedia's raw standings templates and playoff bracket.
       Title odds = bracket simulation on points-per-game margin (home edge ~10.5, spread 16, fit on 17 seasons of playoff games) that
       respects every result already in (division finals, Grey Cup). Tiers = the every-champion profile (all 17 Grey Cup winners
       2008-25 had all 5).
       Market: the user's sportsbook screenshot in data/cfl_book.json (from the site's 📷 box or chat), shown while <= 14 days old.
       BETTING WINDOW (user 2026-11-07: "i want fair odds to be before playoffs. i never want to bet within the playoffs"):
       until a playoff result is in, this is the live pre-playoff board (fair odds + EV vs the screenshot). Once the playoffs are
       underway the fair odds are FROZEN at the start of the playoffs (the engine's --preplayoff run: the six-team field, results
       ignored) and no EV / value plays are computed. Cards still show who is alive and the next game.
       Backtest at the start of the playoffs (17 seasons, leave-one-out): bracket sim log-loss 1.51 vs coin flip 1.79, better in
       both halves (2008-16 1.33, 2017-25 1.71); 12 of 17 Grey Cup winners had a first-round bye. With four teams left it is a coin
       flip (2017-25 worse than one) -- the stage the user never bets."""
    import subprocess, tempfile
    eng = os.path.join(HERE, "scripts", "college", "cfl.mjs")
    out = os.path.join(tempfile.gettempdir(), "cfl_export.json")
    run_engine(["node", eng, "--export", out])
    E = json.load(open(out, encoding="utf-8"))
    stage = E.get("stage")
    if not E.get("teams"): raise RuntimeError(f"CFL engine returned no teams for {E.get('season')} (stage {stage})")
    # stages: regular (no playoff field yet: tiers + index only, added 2026-11-07) | field (window open) | final4 / final / done (closed)
    closed = stage not in ("field", "regular")   # a playoff result is in -> the user's betting window is closed
    pre = {}
    if closed:
        outp = os.path.join(tempfile.gettempdir(), "cfl_export_pre.json")
        run_engine(["node", eng, "--preplayoff", "--export", outp])
        pre = {t["name"]: t["p"] for t in json.load(open(outp, encoding="utf-8"))["teams"]}
    snap = {}
    try: snap = load_pasted("cfl_book.json")
    except Exception: pass
    asof = snap.get("date")
    d0 = datetime.date.fromisoformat(asof) if asof else None
    fresh = bool(snap.get("odds")) and d0 is not None and (datetime.date.today() - d0).days <= 14 and not closed
    rows = [{"name": t["name"], "conf": t["div"], "rec": f"{t['rec']} · {t['div']} #{t['place']}", "gp": t["gp"], "score": t["score"], "q": t["q"],
             "vals": t["vals"], "index": t["idx"], "rtg": t["mgn"], "p": pre.get(t["name"], 0) if closed else (t["p"] if t["alive"] else 0),
             "alive": t["alive"], "next": t["next"]} for t in E["teams"]]
    for t in rows:
        t["fair_pct"] = round(t["p"] * 100, 1) if t["p"] else None
        t["fair_odds"] = american(t["p"]) if t["p"] else None
        t["read"] = None
    fd = {}
    if fresh:
        keys = {_college_key(t["name"]): t["name"] for t in rows}
        for nm, price in snap["odds"].items():
            k = _college_key(nm)
            hit = keys.get(k) or next((v for kk, v in keys.items() if kk.startswith(k) or k.startswith(kk) or kk.split()[-1] == k.split()[-1]), None)
            if hit: fd[hit] = int(price)
    attach(rows, [t for t in rows if t["p"] > 0], fd)
    for t in rows:
        v = t.get("verdict") or {}
        if v.get("kind") in ("value", "small", "longshot") and t["score"] < 4:
            t["verdict"] = {"kind": "trap", "label": "fails profile", "ev": v.get("ev")}
    rows.sort(key=lambda t: (-t["p"], -t["score"], -t["index"]))   # by Grey Cup chance (frozen pre-playoff order once the playoffs start)
    top = max(rows, key=lambda t: (t["p"], t["index"]))
    nx = top.get("next") or {}
    if stage == "regular":
        why = (f"<b>{top['name']}</b> leads the index ({top['index']}). Grey Cup odds appear once the six-team playoff field is set — the model "
               f"simulates the bracket, not the rest of the regular season.")
    elif closed:
        alive = [t["name"] for t in rows if t["alive"]]
        status = (f"<b>{alive[0]}</b> won the {E['season']} Grey Cup." if stage == "done" and len(alive) == 1
                  else f"Still alive: {', '.join(alive)}.")
        why = (f"{status} Going into the playoffs the model's #1 was <b>{top['name']}</b>: {top['fair_pct']}% to win the Grey Cup "
               f"(fair {top['fair_odds']}). The betting window is closed: these fair odds are frozen at the start of the playoffs "
               f"(you don't bet within the playoffs), so no EV is shown against in-playoff prices.")
    elif stage == "done":
        why = f"<b>{top['name']}</b> won the {E['season']} Grey Cup."
    else:
        where = {"home": "hosts", "away": "at", "neutral": "vs"}.get(nx.get("site"), "vs")
        nxt = f" Next: {nx.get('round')} — {where} {nx.get('opp')}." if nx else ""
        why = (f"<b>{top['name']}</b> is the model's #1: {top['fair_pct']}% to win the Grey Cup (fair {top['fair_odds']}).{nxt} "
               f"Odds come from simulating the rest of the bracket on each team's scoring margin; results already played are locked in.")
    base = {"sport": "CFL", "season": str(E["season"]), "generated": now_iso(), "cats": E["cats"], "labels": E["labels"], "teams": rows,
            "odds_remaining": None, "market_name": snap.get("book", "FanDuel"), "market_asof": f"{d0:%b} {d0.day}" if fresh else None,
            "stage": stage, "window_closed": closed, "prediction": {"pick": top["name"], "why": why},
            "season_pct": season_pct(rows, "cfl"), "gp_min": min(t["gp"] for t in rows), "gp_max": max(t["gp"] for t in rows)}
    for t in rows: t.pop("p", None)
    return base

def build_nwsl():
    """NWSL board (added 2026-11-07, user: "add nwsl to the site"). Engine: scripts/mls/soccer.mjs (the same file as MLS, copied from
       baseball-blueprint/pro -- keep in sync), run with `nwsl --export`. Title odds = the playoff bracket simulated with Poisson attack x
       defence ratings (goals only: xG did not help NWSL knockouts, 2026-11-07 test). The engine has no rest-of-regular-season sim, so odds
       exist only once the bracket is set; they are FROZEN at the start of the playoffs (ratings fit on games before the first playoff
       match, results ignored) because the user never bets within the playoffs. Tiers = every-champion profile (all 8 clean champions
       2017-25 had all 5). Verdict: NOT bet-able. Market: data/nwsl_book.json (the user's screenshot via the 📷 box), used only while the
       betting window is open (bracket set, no playoff game played) and <= 14 days old."""
    import subprocess, tempfile
    out = os.path.join(tempfile.gettempdir(), "nwsl_export.json")
    run_engine(["node", os.path.join(HERE, "scripts", "mls", "soccer.mjs"), "nwsl", "--export", out])
    E = json.load(open(out, encoding="utf-8"))
    stage = E.get("stage")
    closed = stage in ("playoffs", "done")
    snap = {}
    try: snap = load_pasted("nwsl_book.json")
    except Exception: pass
    asof = snap.get("date")
    d0 = datetime.date.fromisoformat(asof) if asof else None
    first = E.get("first_playoff")   # UTC date of the first playoff match
    pre_px = bool(snap.get("odds")) and d0 is not None and bool(first) and d0.isoformat() < first and d0.year == int(E["season"])   # prices taken BEFORE this season's playoffs (the year check, added 2026-11-07, keeps last year's screenshot off next year's frozen board)
    # EV only against pre-playoff prices: live while the window is open (<= 14 days old), and kept once the playoffs start so the
    # frozen board still shows what the value was going in (user 2026-11-07: "pull the nwsl odds i sent yesterday").
    fresh = (stage == "bracket" and bool(snap.get("odds")) and d0 is not None and (datetime.date.today() - d0).days <= 14) or (closed and pre_px)
    rows = [{"name": t["name"], "conf": f"seed {t['seed']}", "rec": f"{t['w']}-{t['l']}-{t['d']} · {t['pts']} pts", "gp": t["gp"], "score": t["score"],
             "q": t["q"], "vals": t["vals"], "index": t["idx"] if t["idx"] is not None else 0, "rtg": t["rtg"], "p": t["p"],
             "alive": t["alive"] if stage != "regular" else None, "next": t["next"], "seed": t["seed"],
             "bet_ok": stage == "bracket"} for t in E["teams"]]   # value play only while the window is open (bracket set, no playoff game yet)
    for t in rows:
        t["fair_pct"] = round(t["p"] * 100, 1) if t["p"] else None
        t["fair_odds"] = american(t["p"]) if t["p"] else None
        t["read"] = None
    fd = {}
    if fresh:
        keys = {_mls_key(t["name"]): t["name"] for t in rows}
        for nm, price in snap["odds"].items():
            k = _mls_key(nm)
            hit = keys.get(k) or next((v for kk, v in keys.items() if kk.startswith(k) or k.startswith(kk) or kk.split()[-1] == k.split()[-1]), None)
            if hit: fd[hit] = int(price)
    attach(rows, [t for t in rows if t["p"] > 0], fd)
    for t in rows:   # a +EV price on a team that misses the every-champion profile is not a bet on this board
        v = t.get("verdict") or {}
        if v.get("kind") in ("value", "small", "longshot") and t["score"] < 5:
            t["verdict"] = {"kind": "trap", "label": "fails profile", "ev": v.get("ev")}
    rows.sort(key=lambda t: (-t["p"], -t["score"], -t["index"]))
    top = max(rows, key=lambda t: (t["p"], t["index"]))
    if stage == "regular":
        why = (f"<b>{top['name']}</b> leads the index ({top['index']}). Title odds appear once the playoff bracket is set — this model "
               f"can't simulate the rest of the regular season yet.")
    elif not closed:
        nx = top.get("next") or {}
        where = {"home": "hosts", "away": "at", "neutral": "vs"}.get(nx.get("site"), "vs")
        nxt = f" First game: {nx.get('round')} — {where} {nx.get('opp')}." if nx else ""
        why = (f"<b>{top['name']}</b> is the model's #1: {top['fair_pct']}% to win the title (fair {top['fair_odds']}).{nxt} "
               f"Betting window open until the first playoff game.")
    else:
        alive = [t["name"] for t in rows if t.get("alive")]
        status = (f"<b>{alive[0]}</b> won the {E['season']} NWSL Championship." if stage == "done" and len(alive) == 1
                  else f"Still alive: {', '.join(alive)}.")
        why = (f"{status} Going into the playoffs the model's #1 was <b>{top['name']}</b>: {top['fair_pct']}% to win the title "
               f"(fair {top['fair_odds']}). The betting window is closed: these fair odds are frozen at the start of the playoffs "
               f"(you don't bet within the playoffs)" + (f"; EV is against the pre-playoff prices you saved ({d0:%b} {d0.day})." if fresh else ", so no EV is shown against in-playoff prices."))
    base = {"sport": "NWSL", "season": str(E["season"]), "generated": now_iso(), "cats": E["cats"], "labels": E["labels"], "teams": rows,
            "odds_remaining": None, "market_name": snap.get("book", "DraftKings"), "market_asof": f"{d0:%b} {d0.day}" if fresh else None,
            "stage": stage, "window_closed": closed, "prediction": {"pick": top["name"], "why": why},
            "season_pct": season_pct(rows, "nwsl"), "gp_min": min(t["gp"] for t in rows), "gp_max": max(t["gp"] for t in rows)}
    for t in rows: t.pop("p", None)
    return base

# ----------------------------------------------------------------------------- AFL / NRL / Super League (added 2026-11-07)
# User 2026-11-07: "Add NRL, AFL, super league to site." Engines are Node, copied from baseball-blueprint/pro (keep in sync):
# scripts/pro/afl.mjs (Squiggle API) and scripts/pro/rugby.mjs nrl|superleague (Rugby League Project results pages), + tiers.mjs.
# Same model in all three: team ratings from game margins (recency-weighted ridge regression, home edge split by travel),
# P(win) = Phi(margin / sigma); the rest of the regular season and the whole finals series are simulated (20,000 runs).
# Tiers = every-champion profile at the end of the regular season (study/criteria.mjs). The user never bets within the finals, so
# once a final is played the fair odds are FROZEN at the start of the finals and EV is only shown against prices saved before them.
# Preseason (no game played yet): odds = next season's whole fixture simulated from ratings that fade toward average (an untested
# stage -> no value play), tiers/index = last season's end-of-regular-season profile, ladder shown = last season's.
FOOTY = {
    "afl": {"sport": "AFL", "eng": ["afl.mjs"], "title": "premiership", "finals": "finals", "book": "afl_book.json",
            "alias": {"gws": "greater western sydney", "gws giants": "greater western sydney", "giants": "greater western sydney",
                      "sydney swans": "sydney", "swans": "sydney", "brisbane": "brisbane lions", "lions": "brisbane lions"}},
    "nrl": {"sport": "NRL", "eng": ["rugby.mjs", "nrl"], "title": "premiership", "finals": "finals", "book": "nrl_book.json",
            "alias": {"souths": "south sydney rabbitohs", "rabbitohs": "south sydney rabbitohs", "nz warriors": "new zealand warriors",
                      "warriors": "new zealand warriors", "st george": "st george illawarra dragons", "dragons": "st george illawarra dragons",
                      "manly": "manly warringah sea eagles", "sea eagles": "manly warringah sea eagles", "cronulla": "cronulla sutherland sharks",
                      "sharks": "cronulla sutherland sharks", "canterbury": "canterbury bankstown bulldogs", "bulldogs": "canterbury bankstown bulldogs",
                      "north queensland": "north queensland cowboys", "cowboys": "north queensland cowboys", "roosters": "sydney roosters",
                      "storm": "melbourne storm", "melbourne": "melbourne storm", "redcliffe dolphins": "dolphins"}},
    "superleague": {"sport": "Super League", "eng": ["rugby.mjs", "superleague"], "title": "Super League title", "finals": "play-offs",
                    "book": "superleague_book.json",
                    "alias": {"hull kr": "hull kingston rovers", "hkr": "hull kingston rovers", "saints": "st helens", "wigan": "wigan warriors",
                              "leeds": "leeds rhinos", "warrington": "warrington wolves", "catalans": "catalans dragons", "leigh": "leigh leopards",
                              "wakefield": "wakefield trinity", "salford red devils": "salford", "salford rlfc": "salford", "york": "york knights",
                              "huddersfield": "huddersfield giants", "castleford": "castleford tigers", "toulouse": "toulouse olympique",
                              "bradford": "bradford bulls"}},
    # basketball boards on the same pipeline (2026-11-24): engines baseball-blueprint/pro/{euroleague,nbl}.mjs (copies here, keep in sync);
    # their exports are normalised to the footy shape in _norm_bb
    "euroleague": {"sport": "EuroLeague", "eng": ["euroleague.mjs", "live"], "title": "EuroLeague title", "finals": "post-season", "book": "euroleague_book.json",
                   "alias": {"oly": "olympiacos", "olympiacos piraeus": "olympiacos", "pao": "panathinaikos", "panathinaikos aktor": "panathinaikos",
                             "real": "real madrid", "fenerbahce beko": "fenerbahce", "zalgiris kaunas": "zalgiris", "barca": "barcelona", "fc barcelona": "barcelona",
                             "red star": "crvena zvezda", "crvena zvezda meridianbet": "crvena zvezda", "efes": "anadolu efes", "maccabi": "maccabi tel aviv",
                             "hapoel": "hapoel tel aviv", "valencia basket": "valencia", "armani milan": "olimpia milano", "milan": "olimpia milano",
                             "virtus": "virtus bologna", "bayern": "bayern munich", "paris basketball": "paris", "monaco": "as monaco"}},
    "nbl": {"sport": "NBL", "eng": ["nbl.mjs", "live"], "title": "NBL championship", "finals": "finals", "book": "nbl_book.json",
            "alias": {"sydney": "sydney kings", "kings": "sydney kings", "melbourne": "melbourne united", "united": "melbourne united",
                      "tasmania": "tasmania jackjumpers", "jackjumpers": "tasmania jackjumpers", "jjs": "tasmania jackjumpers",
                      "adelaide": "adelaide 36ers", "36ers": "adelaide 36ers", "sem": "south east melbourne phoenix", "phoenix": "south east melbourne phoenix",
                      "se melbourne phoenix": "south east melbourne phoenix", "perth": "perth wildcats", "wildcats": "perth wildcats",
                      "cairns": "cairns taipans", "taipans": "cairns taipans", "brisbane": "brisbane bullets", "bullets": "brisbane bullets",
                      "illawarra": "illawarra hawks", "hawks": "illawarra hawks", "nz breakers": "new zealand breakers", "breakers": "new zealand breakers"}},
}
FOOTY["aleague"] = {"sport": "A-League Men", "eng": ["aleague.mjs", "live"], "title": "A-League Grand Final", "finals": "finals",
    "book": "aleague_book.json", "bet_url": ["FanDuel", "https://sportsbook.fanduel.com/soccer/australian-a-league-men's?tab=futures"],
    "alias": {"sydney": "sydney fc", "city": "melbourne city", "melbourne c": "melbourne city", "victory": "melbourne victory", "melbourne v": "melbourne victory",
              "wanderers": "western sydney wanderers", "wsw": "western sydney wanderers", "western sydney": "western sydney wanderers",
              "phoenix": "wellington phoenix", "wellington": "wellington phoenix", "mariners": "central coast mariners", "central coast": "central coast mariners",
              "jets": "newcastle jets", "newcastle": "newcastle jets", "roar": "brisbane roar", "brisbane": "brisbane roar", "glory": "perth glory", "perth": "perth glory",
              "bulls": "macarthur", "macarthur fc": "macarthur", "adelaide": "adelaide united", "auckland": "auckland fc"}}
FOOTY["liiga"] = {"sport": "Liiga", "eng": ["euhockey.mjs", "liiga", "live"], "title": "Liiga championship", "finals": "playoffs",
    "book": "liiga_book.json", "bet_url": ["DraftKings", "https://sportsbook.draftkings.com/leagues/hockey/finnish-sm-liiga?category=team-futures&subcategory=champion"],
    "alias": {"tps turku": "tps", "hifk helsinki": "hifk", "jyp jyvaskyla": "jyp", "kalpa kuopio": "kalpa", "lukko rauma": "lukko", "ilves tampere": "ilves",
              "tappara tampere": "tappara", "pelicans lahti": "pelicans", "saipa lappeenranta": "saipa", "hpk hameenlinna": "hpk", "assat pori": "assat",
              "karpat oulu": "karpat", "sport vaasa": "sport", "kookoo kouvola": "kookoo", "jukurit mikkeli": "jukurit", "kiekko espoo": "k espoo", "jokerit helsinki": "jokerit"}}
FOOTY["ligamx"] = {"sport": "Liga MX", "eng": ["ligamx.mjs", "live"], "title": "Liga MX title", "finals": "liguilla",
    "book": "ligamx_book.json", "bet_url": ["DraftKings", "https://sportsbook.draftkings.com/leagues/soccer/mexico---liga-mx?category=futures&subcategory=team-futures&nav_1=winner"],
    "alias": {"chivas": "guadalajara", "club america": "america", "américa": "america", "cruz azul": "cruz azul", "pumas": "pumas unam", "unam": "pumas unam",
              "tigres": "tigres uanl", "rayados": "monterrey", "toluca": "toluca", "santos": "santos laguna", "leon": "león", "atlas": "atlas", "pachuca": "pachuca",
              "xolos": "tijuana", "necaxa": "necaxa", "puebla": "puebla", "queretaro": "querétaro", "mazatlan": "mazatlán", "juarez": "fc juarez", "san luis": "atlético de san luis"}}
_UNION_ALIAS = {}
FOOTY["superrugby"] = {"sport": "Super Rugby Pacific", "eng": ["union.mjs", "superrugby", "live"], "title": "Super Rugby title", "finals": "play-offs",
    "book": "superrugby_book.json", "bet_url": ["DraftKings", "https://sportsbook.draftkings.com/leagues/rugbyunion/super-rugby-pacific"],
    "alias": {"canes": "hurricanes", "saders": "crusaders", "drua": "fijian drua", "moana": "moana pasifika", "force": "western force", "reds": "queensland reds", "tahs": "nsw waratahs", "waratahs": "nsw waratahs"}}
FOOTY["urc"] = {"sport": "URC", "eng": ["union.mjs", "urc", "live"], "title": "URC title", "finals": "play-offs",
    "book": "urc_book.json", "bet_url": ["DraftKings", "https://sportsbook.draftkings.com/leagues/rugbyunion/united-rugby-championship"],
    "alias": {"glasgow": "glasgow warriors", "bulls": "vodacom bulls", "stormers": "dhl stormers", "sharks": "hollywoodbets sharks", "lions": "emirates lions",
              "ospreys": "ospreys", "scarlets": "scarlets", "cardiff": "cardiff rugby", "dragons": "dragons rfc", "edinburgh": "edinburgh rugby", "benetton": "benetton rugby", "zebre": "zebre parma"}}
FOOTY["ahl"] = {"sport": "AHL", "eng": ["hockeytech.mjs", "ahl", "live"], "title": "Calder Cup", "finals": "playoffs",
    "book": "ahl_book.json", "bet_url": ["DraftKings", "https://sportsbook.draftkings.com/leagues/hockey/ahl?category=team-futures&subcategory=champion"], "alias": {}}
FOOTY["swissnl"] = {"sport": "Swiss National League", "eng": ["euhockey.mjs", "swissnl", "live"], "title": "Swiss championship", "finals": "playoffs",
    "book": "swissnl_book.json", "bet_url": ["DraftKings", "https://sportsbook.draftkings.com/leagues/hockey/swiss-nla?category=team-futures&subcategory=champion"],
    "alias": {"zurich lions": "ZSC Lions", "zurich": "ZSC Lions", "zsc": "ZSC Lions", "zug": "EV Zug", "fribourg": "Fribourg-Gotteron", "bern": "SC Bern",
              "scl tigers langnau": "SCL Tigers", "langnau": "SCL Tigers", "tigers": "SCL Tigers", "davos": "HC Davos", "lausanne": "Lausanne HC",
              "servette": "Geneve-Servette HC", "geneve servette": "Geneve-Servette HC", "geneve": "Geneve-Servette HC", "geneva": "Geneve-Servette HC",
              "lugano": "HC Lugano", "ambri": "HC Ambri-Piotta", "ambri piotta": "HC Ambri-Piotta", "biel": "EHC Biel-Bienne", "biel bienne": "EHC Biel-Bienne",
              "rapperswil": "SC Rapperswil-Jona Lakers", "rapperswil jona": "SC Rapperswil-Jona Lakers", "lakers": "SC Rapperswil-Jona Lakers",
              "kloten": "EHC Kloten", "ajoie": "HC Ajoie"}}
FOOTY["czech"] = {"sport": "Czech Extraliga", "eng": ["euhockey.mjs", "czech", "live"], "title": "Czech title", "finals": "playoffs", "book": "czech_book.json", "bet_url": ["DraftKings", "https://sportsbook.draftkings.com/leagues/hockey/czech-extraliga?category=team-futures&subcategory=champion"],   # link from the user, 2026-12-20
    "alias": {"sparta prague": "sparta praha", "sparta": "sparta praha", "mountfield": "hradec kralove", "mountfield hk": "hradec kralove", "hradec": "hradec kralove",
              "hc vitkovice ridera": "vitkovice", "vitkovice ridera": "vitkovice", "brno": "kometa brno", "kometa": "kometa brno", "budejovice": "ceske budejovice",
              "motor ceske budejovice": "ceske budejovice", "boleslav": "mlada boleslav", "dynamo pardubice": "pardubice", "ocelari trinec": "trinec",
              "rytiri kladno": "kladno", "bili tygri liberec": "liberec", "energie karlovy vary": "karlovy vary", "skoda plzen": "plzen", "verva litvinov": "litvinov"}}
FOOTY["del"] = {"sport": "German DEL", "eng": ["euhockey.mjs", "del", "live"], "title": "DEL title", "finals": "playoffs", "book": "del_book.json", "bet_url": ["DraftKings", "https://sportsbook.draftkings.com/leagues/hockey/german-del?category=team-futures&subcategory=champion"],   # link from the user, 2026-12-20
    "alias": {"berlin": "eisbaren berlin", "eisbaren": "eisbaren berlin", "munich": "ehc munich", "red bull munich": "ehc munich", "ehc red bull munchen": "ehc munich", "ehc munchen": "ehc munich",
              "mannheim": "adler mannheim", "cologne": "kolner haie", "koln": "kolner haie", "cologne sharks": "kolner haie", "straubing": "straubing tigers", "bremerhaven": "pinguins bremerhaven",
              "fischtown pinguins": "pinguins bremerhaven", "ingolstadt": "erc ingolstadt", "nuremberg ice tigers": "nurnberg ice tigers", "nuremberg": "nurnberg ice tigers", "nurnberg": "nurnberg ice tigers",
              "augsburg": "augsburger panther", "augsburg panther": "augsburger panther", "schwenningen": "schwenninger wild wings", "schwenningen wild wings": "schwenninger wild wings",
              "wolfsburg": "grizzlys wolfsburg", "grizzly wolfsburg": "grizzlys wolfsburg", "krefeld": "krefeld pinguine", "krefeld penguins": "krefeld pinguine", "iserlohn": "iserlohn roosters",
              "frankfurt lions": "lowen frankfurt", "frankfurt": "lowen frankfurt", "lowen": "lowen frankfurt"}}
FOOTY["euroleague"]["bet_url"] = [["DraftKings", "https://sportsbook.draftkings.com/leagues/basketball/euroleague?category=futures&subcategory=champion"], ["FanDuel", "https://sportsbook.fanduel.com/basketball/euroleague-men's?tab=futures"]]   # links from the user, FD 2026-12-14, DK 2026-12-29
FOOTY["nbl"]["bet_url"] = ["FanDuel", "https://sportsbook.fanduel.com/basketball/australian-nbl"]   # link from the user, 2026-11-24
FOOTY["wjc"] = {"sport": "World Juniors", "eng": ["wjc.mjs", "live"], "title": "World Junior title", "finals": "knockout round", "book": "wjc_book.json",
               "bet_url": [["DraftKings", "https://sportsbook.draftkings.com/leagues/hockey/world-junior-championship"],
                           ["FanDuel", "https://sportsbook.fanduel.com/hockey/u20-world-championship"]],   # links from the user, 2026-12-14 (a list of [book, url] pairs = one link each)
               "alias": {"czech republic": "czechia", "czech": "czechia", "united states": "usa", "us": "usa", "canada u": "canada", "usa u": "usa",
                         "sweden u": "sweden", "czech republic u": "czechia", "czechia u": "czechia", "finland u": "finland", "slovakia u": "slovakia",
                         "switzerland u": "switzerland", "germany u": "germany", "norway u": "norway", "latvia u": "latvia"}}
FOOTY["ecc"] = {"sport": "Champions Cup", "eng": ["rugbycups.mjs", "ecc", "live"], "title": "Champions Cup", "finals": "knockouts", "book": "ecc_book.json",
               "bet_url": [["DraftKings", "https://sportsbook.draftkings.com/leagues/rugbyunion/european-champions-cup"], ["FanDuel", "https://sportsbook.fanduel.com/rugby-union/europe---champions-cup"]],   # links from the user, DK 2026-12-14, FD 2026-12-27
               "alias": {"toulouse": "stade toulousain", "bordeaux": "bordeaux begles", "bordeaux begles": "bordeaux begles", "northampton": "northampton saints",
                         "montpellier": "montpellier herault", "leicester": "leicester tigers", "gloucester": "gloucester rugby", "bristol": "bristol rugby",
                         "bristol bears": "bristol rugby", "stade francais": "stade francais paris", "clermont": "clermont auvergne", "cardiff": "cardiff blues",
                         "cardiff rugby": "cardiff blues", "bath": "bath rugby", "sale": "sale sharks", "glasgow": "glasgow warriors", "exeter": "exeter chiefs",
                         "racing": "racing 92", "la rochelle": "la rochelle", "pau": "pau", "lions": "lions", "bulls": "bulls", "stormers": "stormers"}}
FOOTY["ehfcl"] = {"sport": "Handball Champions League", "eng": ["ehfcl.mjs", "live"], "title": "Champions League", "finals": "quarter-finals", "book": "ehfcl_book.json", "bet_url": ["DraftKings", "https://sportsbook.draftkings.com/leagues/handball/champions-league"],   # link from the user, 2026-12-20
               "alias": {"fc barcelona": "barcelona", "barca": "barcelona", "veszprem hc": "veszprem", "one veszprem": "veszprem", "one veszprem hc": "veszprem", "telekom veszprem": "veszprem", "sc magdeburg": "magdeburg", "psg handball": "paris saint germain", "psg": "paris saint germain",
                         "paris": "paris saint germain", "aalborg handbold": "aalborg", "sporting portugal": "sporting cp", "sporting": "sporting cp", "sporting lisbon": "sporting cp", "wisla plock": "wisla plock", "orlen wisla plock": "wisla plock", "plock": "wisla plock", "melsungen": "mt melsungen",
                         "melsungen boddiger": "mt melsungen", "ks kielce": "kielce", "industria kielce": "kielce", "vive kielce": "kielce", "gog handbold": "gog", "dinamo": "dinamo bucuresti", "dinamo bucharest": "dinamo bucuresti", "berlin": "fuchse berlin"}}
FOOTY["uel"] = {"sport": "Europa League", "eng": ["uefa.mjs", "live", "--only", "uel", "--light"], "title": "Europa League", "finals": "knockouts", "book": "uel_book.json", "bet_url": [["DraftKings", "https://sportsbook.draftkings.com/leagues/soccer/europa-league?category=futures&subcategory=team-futures&nav_1=winner"], ["FanDuel", "https://sportsbook.fanduel.com/soccer/uefa-europa-league?tab=futures"]],   # links from the user, DK 2026-12-20, FD 2026-12-27
               "alias": {"bournemouth": "afc bournemouth", "leverkusen": "bayer leverkusen", "milan": "ac milan", "saint gilloise": "union st gilloise", "union saint gilloise": "union st gilloise", "union sg": "union st gilloise", "royale union sg": "union st gilloise",
                         "olympiakos": "olympiacos", "olympiakos piraeus": "olympiacos", "alkmaar": "az alkmaar", "az": "az alkmaar", "sociedad": "real sociedad", "hoffenheim": "tsg hoffenheim", "rennes": "stade rennais", "stade rennes": "stade rennais", "nijmegen": "nec nijmegen", "nec": "nec nijmegen",
                         "celta": "celta vigo", "plzen": "viktoria plzen", "salzburg": "rb salzburg", "fc salzburg": "rb salzburg", "red bull salzburg": "rb salzburg", "celje": "nk celje", "sparta praha": "sparta prague", "sturm graz": "sk sturm graz", "om": "marseille", "olympique marseille": "marseille",
                         "olympique lyonnais": "lyon", "gnk dinamo": "dinamo zagreb", "jagiellonia": "jagiellonia bialystok", "hapoel beer sheva": "hapoel beer"}}
BB_FOOTY = ("euroleague", "nbl", "aleague", "liiga", "ligamx", "ahl", "swissnl", "czech", "del")

def _norm_bb(key, E):
    """EuroLeague/NBL exports -> the footy export shape build_footy reads (stage finals/done, first_final, premier, gp_now, games_left)."""
    if key == "euroleague":
        E["stage"] = {"post-season": "finals"}.get(E["stage"], E["stage"])
        E["first_final"] = E.get("first_post"); E["premier"] = E.get("champion")
        E["games_left"] = E["games"] - E["played"]
        for t in E["teams"]: t["gp"] = t["w"] + t["l"]
        E["frac"] = E["played"] / E["games"] if E["games"] else 0
    if key == "aleague":   # (2026-11-24) soccer engine: draws, goals, 'bracket' = regular season done, finals not started (window still open)
        E["stage"] = {"bracket": "regular"}.get(E["stage"], E["stage"])
        E["premier"] = E.get("champion"); E["profile_season"] = E.get("season")
        E["games_left"] = E["games_total"] - E["games_played"]
        E["frac"] = E["games_played"] / E["games_total"] if E["games_total"] else 0
        E["pct"] = 100 * E["frac"]; E["sig"] = None
        for t in E["teams"]: t["pf"], t["pa"], t["rtg"] = t["gf"], t["ga"], t.get("str")
    if key == "ligamx":   # (2026-11-24) one Apertura / Clausura = one title; 'bracket' = regular phase done, liguilla not started (window open)
        E["stage"] = {"bracket": "regular", "liguilla": "finals"}.get(E["stage"], E["stage"])
        E["season_label"] = E.get("tournament"); E["season"] = int(str(E.get("key", "A0"))[1:] or 0); E["profile_season"] = E["season"]
        E["premier"] = E.get("champion"); E["first_final"] = E.get("first_liguilla"); E["sig"] = None
        played = sum(t["gp"] for t in E["teams"]) / 2; tot = played + (E.get("games_left") or 0)
        E["frac"] = played / tot if tot else 0; E["pct"] = 100 * E["frac"]
        for t in E["teams"]: t["pf"], t["pa"], t["rtg"] = t.get("gd", 0), 0, None; t.setdefault("minor", None)
    if key == "ahl":   # (2026-11-24) HockeyTech engine: season = END year, W-L-OTL record, no ladder position in the export
        E["stage"] = {"playoffs": "finals"}.get(E["stage"], E["stage"])
        E["season"] -= 1; E["profile_season"] = (E.get("profile_season") or E["season"] + 1) - 1
        E["season_label"] = f"{E['season']}-{str(E['season'] + 1)[2:]}"
        E["first_final"] = E.get("first_playoff"); E["premier"] = E.get("champion")
        rk = sorted(E["teams"], key=lambda t: (-(t.get("ptp") or 0), -(t.get("pts") or 0)))
        for i, t in enumerate(rk): t["pos"] = i + 1
        for t in E["teams"]: t["pf"], t["pa"], t["d"] = t["gf"], t["ga"], t.get("otl", 0)
    # (2026-12-27, user: "create checklist based on past champs ... whether 1 champ or 500") DEL's every-champion list comes from the engine again
    # (euhockey.mjs TUNE.del FEATS; context only) -- the one-line "Rating top 4" stand-in that used to be set here is gone
    if key in ("liiga", "swissnl", "czech", "del"):   # hockey engine: season = END year (2027 = 2026-27) -> start year like the other cross-year boards
        E["stage"] = {"playoffs": "finals"}.get(E["stage"], E["stage"])
        E["season"] -= 1; E["profile_season"] = (E.get("profile_season") or E["season"] + 1) - 1
        E["pct"] = E.get("pct_played")
        for t in E["teams"]: t["pf"], t["pa"] = t["gf"], t["ga"]
    gp = [t["gp"] for t in E["teams"]] or [0]
    E.setdefault("gp_now", [min(gp), max(gp)])
    E["hfa"] = None   # one home edge, not by travel (the site's matchup tool reads MU_HFA)
    for t in E["teams"]:
        t.setdefault("pts", None); t.setdefault("reg", None); t.setdefault("minor", None)
    return E

def _footy_key(s):
    import unicodedata   # (2026-11-24) strip accents first: "Genève-Servette" was keyed "gen ve servette", so "Servette" never matched
    s = "".join(c for c in unicodedata.normalize("NFKD", str(s)) if not unicodedata.combining(c))
    s = re.sub(r"[^a-z ]", " ", s.lower().replace("&", " and ").replace("-", " ").replace(".", ""))
    return re.sub(r"\s+", " ", re.sub(r"\b(fc|rlfc|club|the)\b", " ", s)).strip()

def _footy_match(raw, keys, alias):
    """Board name for a sportsbook name: exact, alias, prefix either way, then a nickname only one club has."""
    # (2026-11-24) the board's own name wins over an alias (a wrong alias used to hide an exact match: "SCL Tigers" -> "langnau"),
    # and alias targets are keyed the same way as board names (accents stripped), so a target with an accent still matches
    k0 = _footy_key(raw)
    if k0 in keys: return keys[k0]
    k = _footy_key(alias.get(k0, k0))
    if k in keys: return keys[k]
    for kq in dict.fromkeys([k, k0]):
        hits = [v for kk, v in keys.items() if len(kq) >= 5 and (kk.startswith(kq) or kq.startswith(kk))]
        if len(hits) == 1: return hits[0]
        nick = kq.split()[-1] if kq else ""
        hits = [v for kk, v in keys.items() if len(nick) >= 4 and kk.split()[-1] == nick]
        if len(hits) == 1: return hits[0]
    return None

def _ordinal(n):
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"

def build_footy(key):
    import subprocess, tempfile
    C = FOOTY[key]
    out = os.path.join(tempfile.gettempdir(), f"{key}_export.json")
    run_engine(["node", os.path.join(HERE, "scripts", "pro", C["eng"][0]), *C["eng"][1:], "--export", out])
    E = json.load(open(out, encoding="utf-8"))
    if key in BB_FOOTY: E = _norm_bb(key, E)
    stage, Y, PY = E["stage"], E["season"], E["profile_season"]
    base_season = E.get("season_label") or f"{Y}-{str(Y + 1)[2:]}"
    closed, pre = stage in ("finals", "done"), stage == "preseason"
    snap = {}
    try: snap = load_pasted(C["book"])
    except Exception: pass
    d0 = datetime.date.fromisoformat(snap["date"]) if snap.get("date") else None
    first = E.get("first_final")
    # EV only against prices saved BEFORE the finals: live while the window is open (<= 14 days old); once the finals start, the frozen
    # board keeps the EV vs the last pre-finals screenshot of that season (the value going in), never vs in-finals prices
    pre_px = bool(snap.get("odds")) and d0 is not None and bool(first) and d0.isoformat() < first and d0.year == int(Y)
    fresh = (not closed and bool(snap.get("odds")) and d0 is not None and (datetime.date.today() - d0).days <= 14) or (closed and pre_px)
    rows = []
    for t in E["teams"]:
        rec = f"{t['w']}-{t['l']}" + (f"-{t['d']}" if t.get("d") else "") + (f" · {t['pts']} pts" if t.get("pts") is not None else "")
        if key == "afl" and t.get("pct"): rec += f" · {t['pct']:.1f}%"
        elif t.get("gp"): rec += f" · {t['pf'] - t['pa']:+d}"
        if pre: rec = (rec + f" ({PY})") if t.get("gp") else ("no games yet" if t.get("idx") is not None else f"new in {Y}")   # (2026-12-27) Liga MX's engine carries no last-tournament record: every club read "new in 2027"
        if key == "wjc" and not t.get("gp"): rec = f"Group {t['grp']}"
        if key == "ecc" and t.get("pool"): rec = f"Pool {t['pool']} · " + rec
        if key == "ehfcl" and t.get("pool"): rec = f"Gr {t['pool']} · " + rec
        rows.append({"name": t["name"], "conf": (f"{PY}: " if pre else "") + _ordinal(t["pos"]) if t.get("pos") else None, "rec": rec,
                     "gp": t["gp"], "score": t["score"], "q": t["q"], "vals": t["vals"], "index": t["idx"] if t["idx"] is not None else 0,
                     "rtg": t["rtg"], "reg": t["reg"], "p": t["p"], "pos": t.get("pos"),
                     "minor_pct": round(100 * t["minor"], 1) if not closed and t.get("minor") else None,
                     "premier": bool(E.get("premier")) and t["name"] == E["premier"],
                     # (2026-12-12, user: "why not do all") knocked out in the finals -> false; the site marks those legs lost and leaves them out of
                     # "Something cashes". The engines export it once a finals game is played (null before); the odds stay frozen either way.
                     "alive": (False if E.get("premier") and t["name"] != E["premier"] else t.get("alive")) if closed else None,
                     "bet_ok": stage == "regular" and (key not in ("euroleague", "aleague") or E.get("frac", 0) >= 0.75) and (key not in ("ecc", "ehfcl", "uel") or bool(E.get("pools_done")))})   # EuroLeague: value window opens at 75% of the season
    for t in rows:
        t["fair_pct"] = round(t["p"] * 100, 1) if t["p"] else None
        t["fair_odds"] = american(t["p"]) if t["p"] else None
        t["read"] = None
    fd = {}
    if fresh:
        keys = {_footy_key(t["name"]): t["name"] for t in rows}
        for nm, price in snap["odds"].items():
            hit = _footy_match(nm, keys, C["alias"])
            if hit: fd[hit] = int(price)
    attach(rows, [t for t in rows if t["p"] > 0], fd)
    for t in rows:   # +EV on a team the board's rule rules out is not a bet here (AFL/NRL: the 5/5 profile; Super League: a top-2 ladder spot)
        v = t.get("verdict") or {}
        if v.get("kind") in ("value", "small", "longshot"):
            if key in ("afl", "nrl") and t["score"] < 5: t["verdict"] = {"kind": "trap", "label": "fails profile", "ev": v.get("ev")}
            elif key == "superleague" and not (t.get("pos") or 99) <= 2: t["verdict"] = {"kind": "trap", "label": "outside top 2", "ev": v.get("ev")}
    rows.sort(key=lambda t: (-t["p"], -t["score"], -t["index"]))
    top = max(rows, key=lambda t: (t["p"], t["index"]))
    rank = {t["name"]: i + 1 for i, t in enumerate(rows)}
    title, fin = C["title"], C["finals"]
    if pre:
        why = (f"<b>{top['name']}</b> is the model's #1 for {Y}: {top['fair_pct']}% to win the {title} (fair {top['fair_odds']}). "
               f"Preseason projection — the whole {Y} fixture simulated from last season's ratings fading toward average (an untested stage, so no value play yet). "
               f"Tiers and index are {PY}'s end-of-season profile.")
    elif stage == "regular":
        why = (f"<b>{top['name']}</b> is the model's #1: {top['fair_pct']}% to win the {title} (fair {top['fair_odds']}). "
               f"{E['games_left']} {'group' if key in ('wjc', 'ehfcl') else 'pool' if key == 'ecc' else 'league-phase' if key == 'uel' else 'regular-season'} games left are simulated, then the {fin} ({E['sims']:,} runs). "
               + ("Value plays open at 75% of the regular season (about mid-March) and close at the play-in." if key == "euroleague" and E.get("frac", 0) < 0.75
                  else "Value plays open at 75% of the regular season (about March) and close at the first final." if key == "aleague" and E.get("frac", 0) < 0.75
                  else "Regular phase done; bet window open until the first liguilla match." if key == "ligamx"
                  else "Bet window open until the first quarterfinal (Jan 2). Ratings see game results only, not rosters." if key == "wjc"
                  else ("League phase done: bet window open until the first knockout tie." if E.get("pools_done") else "Shortlist only until the league phase ends (Jan 28). Value plays from then until the knockouts start (Feb 18).") if key == "uel"
                  else ("Main round done: bet window open until the first quarter-final." if E.get("pools_done") else "Shortlist only until the main round ends (Mar 4): the format is new this season, and the ratings see only Champions League results — not transfers, injuries or league form. Value plays from then until the first quarter-final (Mar 24).") if key == "ehfcl"
                  else ("Pools done: bet window open until the round of 16." if E.get("pools_done") else "Shortlist only until the pools finish (Jan 17): before then the model lost to last season's finish in recent years. Value plays from then until the round of 16.") if key == "ecc"
                  else "Bet window open until the first final."))
    else:
        pm = next((t for t in rows if t.get("premier")), None)
        lead = (f"<b>{pm['name']}</b> won the {base_season if key in BB_FOOTY else Y} {dict(superleague='Super League Grand Final', euroleague='EuroLeague title', nbl='NBL championship').get(key, 'Grand Final')} — "
                f"{pm['fair_pct'] or 0}% (#{rank[pm['name']]}) on the model going into the {fin}. " if pm else f"The {fin} are underway. ")
        why = (lead + f"Going into the {fin} the model's #1 was <b>{top['name']}</b>: {top['fair_pct']}% (fair {top['fair_odds']}). "
               f"The betting window is closed: these fair odds are frozen at the start of the {fin} (you don't bet within the {fin})"
               + (f"; EV is against the prices you saved before them ({d0:%b} {d0.day})." if fresh else "."))
    gmin, gmax = E["gp_now"]
    base = {"sport": C["sport"], "season": E.get("season_label") or (f"{Y}-{str(Y + 1)[2:]}" if key in BB_FOOTY else str(Y)), "generated": now_iso(), "cats": E["cats"], "labels": E["labels"], "teams": rows,
            "odds_remaining": None, "market_name": snap.get("book", "DraftKings"), "market_asof": f"{d0:%b} {d0.day}" if fresh else None,
            "stage": stage, "window_closed": closed, "profile_season": PY, "premier": E.get("premier"), "games_left": E["games_left"], "sims": E["sims"],
            "hfa2": E["hfa"], "sig": E["sig"], "prediction": {"pick": top["name"], "why": why},
            "season_pct": 100 if closed else round(E["pct"]) if E.get("pct") is not None else round(100 * (gmin + gmax) / 2 / SEASON_GAMES[key]) if gmax else 0,
            "gp_min": gmin, "gp_max": gmax,
            "bet_url": C.get("bet_url"),   # (2026-11-24) where a US book sells this league's futures
            "pools_end": E.get("pools_end"),   # (2026-12-14) Champions Cup: the trust checkpoint = the last pool game
            "hist_off": pre or stage == "done"}   # a preseason / finished board doesn't change -> no daily history (streaks would grow in the offseason)
    for t in rows: t.pop("p", None)
    return base

def build_afl(): return build_footy("afl")
def build_nrl(): return build_footy("nrl")
def build_superleague(): return build_footy("superleague")
def build_euroleague(): return build_footy("euroleague")
def build_nbl(): return build_footy("nbl")
def build_aleague(): return build_footy("aleague")
def build_liiga(): return build_footy("liiga")
def build_ligamx(): return build_footy("ligamx")
def build_superrugby(): return build_footy("superrugby")
def build_urc(): return build_footy("urc")
def build_ahl(): return build_footy("ahl")
def build_swissnl(): return build_footy("swissnl")
def build_czech(): return build_footy("czech")
def build_del(): return build_footy("del")
def build_wjc(): return build_footy("wjc")
def build_ecc(): return build_footy("ecc")
def build_ehfcl(): return build_footy("ehfcl")
def build_uel(): return build_footy("uel")

def build_cbb(): return build_college_bb("cbb")
def build_wcbb(): return build_college_bb("wcbb")

def board_aliases(name):
    """(2026-11-26, user: "for some teams it doesn't match completely ... fixing that bug") The sportsbook nicknames the site's price box
       matches with, put on the board as data["alias"] = {book name: board team}: this board's FOOTY alias list (the one the builder
       matches with -- the box used to have only its own shorter list, so "Canes", "Saders", "Zurich", "Geneva" never matched) plus every
       name the user tied to a team by hand in the box. Those come in the saved price file's "alias" and are kept for good in
       data/aliases.json, so a name stays tied even after a newer paste replaces the price file."""
    pp = os.path.join(DATA, "aliases.json")
    try: learned = json.load(open(pp, encoding="utf-8"))
    except Exception: learned = {}
    mine, changed = dict(learned.get(name) or {}), False
    for f in {PASTED_FILE.get(name), f"{name}_dk.json"} - {None}:
        try: raw = json.load(open(os.path.join(DATA, f), encoding="utf-8"))
        except Exception: continue
        for k, v in (raw.get("alias") or {}).items():
            if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip() and mine.get(k) != v: mine[k] = v; changed = True
    if changed:
        NL = chr(10)
        learned[name] = dict(sorted(mine.items()))
        with open(pp, "w", encoding="utf-8", newline=NL) as fh: json.dump(dict(sorted(learned.items())), fh, indent=1, ensure_ascii=False); fh.write(NL)
    return {**((FOOTY.get(name) or {}).get("alias") or {}), **mine}

def main():
    os.makedirs(DATA, exist_ok=True)
    built = {}
    # per-board build status, kept across runs in index.json (2026-11-07: the NFL build crashed silently for a day and a half -- a failed league
    # just kept its old file). The site flags a board whose last refresh failed; the Action log gets a ::warning:: annotation.
    try: builds = json.load(open(os.path.join(DATA, "index.json"), encoding="utf-8")).get("builds") or {}
    except Exception: builds = {}
    for name, fn in [("nfl", build_nfl), ("cfb", build_cfb), ("nhl", build_nhl), ("nba", build_nba), ("wnba", build_wnba), ("mlb", build_mlb), ("cbb", build_cbb), ("wcbb", build_wcbb), ("mls", build_mls), ("fcs", build_fcs), ("wcvb", build_wcvb), ("cfl", build_cfl), ("nwsl", build_nwsl), ("afl", build_afl), ("nrl", build_nrl), ("superleague", build_superleague), ("euroleague", build_euroleague), ("nbl", build_nbl), ("aleague", build_aleague), ("liiga", build_liiga), ("ligamx", build_ligamx), ("superrugby", build_superrugby), ("urc", build_urc), ("ahl", build_ahl), ("swissnl", build_swissnl), ("czech", build_czech), ("del", build_del), ("wjc", build_wjc), ("ecc", build_ecc), ("ehfcl", build_ehfcl), ("uel", build_uel)]:
        if name not in LEAGUES:
            continue
        try:
            print(f"building {name}...")
            data = fn()
            site_tiers(name, data)
            if data.get("status") != "preseason" and data.get("gp_max") is not None:
                data["signal"] = signal_status(name, data["gp_max"])
                data["sig_th"] = {"firm": SIGNAL_THRESH[name][1], "trust": SIGNAL_THRESH[name][0], "games": SEASON_GAMES[name]}   # (2026-12-07) checkpoints drawn on the season bar
                if name == "cfb" and data["signal"]["status"] == "trust" and len(data.get("rel_tops") or {}) < 2:   # (2026-11-16) cfb-trust-by-week: the #1 won 3 of 12 at week 6, 8 of 12 from the 2nd committee ranking
                    data["signal"] = {"status": "firming", "emoji": "🟡", "label": "Firming up",
                                      "note": "The stats have stabilized, but the board's #1 has only been reliable from the second committee ranking (it won 8 of 12 from there, 3 of 12 at week 6). A shortlist until then."}
                if data.get("stage") == "preseason":   # AFL / NRL / Super League before their first game
                    data["signal"] = {"status": "early", "emoji": "🔴", "label": "Preseason",
                                      "note": f"No {data['season']} games yet — the odds are a preseason projection (an untested stage) and the tiers are last season's profile. Don't bet the board until the season is underway."}
                elif data.get("window_closed"):   # (2026-11-07) playoffs under way / season over: "Trust the board — the read is actionable" contradicted the never-bet-in-the-playoffs rule
                    done = data.get("stage") == "done"
                    data["signal"] = {"status": "closed", "emoji": "🔒", "label": "Season over" if done else "Window closed",
                                      "note": ("The season is decided — the board shows the fair odds frozen at the start of the playoffs, for the record." if done else
                                               "The playoffs are under way — you never bet within them. The fair odds are frozen at the start of the playoffs; nothing here is a bet now.")}
                if name == "chk" and not data.get("window_closed") and datetime.date.today().isoformat() < data.get("bet_from", "9999"):   # (2026-11-10) shortlist only before March 1
                    data["signal"] = {"status": "firming", "emoji": "🟡", "label": "Shortlist only",
                                      "note": f"Fair as a top-5 shortlist (17-season backtest), but no bets before March 1: a value play needs a top-5 team at EV >= +25%, from March 1 until the first NCAA-tournament game. The #1 still wins only about 1 title in 6."}
                if DK_ASOF.get(name): data["dk_asof"] = DK_ASOF[name]
                pb = PASTED_BOOKS.get(PASTED_FILE.get(name, ""))
                if pb and len(pb["dates"]) > 1 and data.get("market_asof"):   # both books pasted: each priced card shows both, EV used the better
                    names = [t["name"] for t in data.get("teams", [])]
                    for b in pb["dates"]:
                        for n, px in match_book(names, {k: v[b] for k, v in pb["per"].items() if b in v}).items():
                            t = next(x for x in data["teams"] if x["name"] == n)
                            if t.get("market"): t.setdefault("books", {})[b] = px
                    data["book_dates"] = pb["dates"]
                seen = {b for t in data.get("teams", []) for b in (t.get("books") or {})}
                if seen: data["market_name"] = " / ".join(b for b in BOOKS.values() if b in seen)   # (2026-11-16) the books this board's prices came from (the feed has no DraftKings for NHL / NBA / college hoops titles); with two, each card shows both and the EV uses the better price
                data["value_plays"] = value_plays(data.get("teams", []), len(data.get("cats", [])) or 4, name)
                crown_best_value(data.get("teams", []), data["value_plays"])
                if name not in ("cbb", "wcbb", "mls", "fcs", "wcvb", "chk", "cfl", "nwsl", "afl", "nrl", "superleague", "euroleague", "nbl", "aleague", "liiga", "ligamx", "superrugby", "urc", "ahl", "swissnl", "czech", "del", "wjc", "ecc", "ehfcl", "uel") and not data.get("window_closed"): attach_beat_reads(name, data)   # (2026-11-08) never on a frozen board (WNBA/MLB after their playoffs start, now built daily): the reads would cost LLM calls all offseason and overwrite the result banner   # LLM beat-reporter reads (no-op without ANTHROPIC_API_KEY); CBB has no reads
            try:
                note = playoff_alive(name, data)
                if note: print(f"  {name}: playoffs: {note}")
            except Exception as e: print(f"  {name}: playoff alive check skipped: {e}", file=sys.stderr)
            # (2026-12-12) the site leaves a slip placed after this date open (it's for next season) while a finished board still shows last
            # season's results. Boards whose engine gives no date keep the first build that saw the playoffs (carried from the last data file).
            if data.get("window_closed") and not data.get("first_playoff"):
                try: data["first_playoff"] = json.load(open(os.path.join(DATA, f"{name}.json"), encoding="utf-8")).get("first_playoff") or datetime.date.today().isoformat()
                except Exception: data["first_playoff"] = datetime.date.today().isoformat()
            try: data["alias"] = board_aliases(name)
            except Exception as e: print(f"  {name}: aliases skipped: {e}", file=sys.stderr)
            with open(os.path.join(DATA, f"{name}.json"), "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            log_history(name, data)
            log_prices(name, data)
            try: log_archive(name, data)
            except Exception as e: print(f"  {name}: archive skipped: {e}", file=sys.stderr)
            if data.get("status") == "preseason":
                built[name] = "preseason (no games yet)"
            else:
                built[name] = f"{len(data['teams'])} teams, GP {data['gp_min']}-{data['gp_max']}, odds_remaining={data.get('odds_remaining')}"
            builds[name] = {"ok": True, "at": now_iso()}
        except Exception as e:
            msg = f"{type(e).__name__}: {e}"
            print(f"  FAILED {name}: {msg}", file=sys.stderr)
            print(f"::warning title={name} build failed::{msg[:300]}")   # GitHub Actions annotation (shows on the run's summary page)
            built[name] = f"FAILED: {msg}"
            builds[name] = {"ok": False, "at": now_iso(), "error": msg[:300]}
    with open(os.path.join(DATA, "index.json"), "w", encoding="utf-8") as f:
        json.dump({"sports": ["nfl", "cfb", "nhl", "nba", "wnba", "mlb", "cbb", "wcbb", "mls", "fcs", "wcvb", "cfl", "nwsl", "afl", "nrl", "superleague", "euroleague", "nbl", "aleague", "liiga", "ligamx", "superrugby", "urc", "ahl", "swissnl", "czech", "del", "wjc", "ecc", "ehfcl", "uel"], "generated": now_iso(),
                   "builds": builds}, f, indent=2)
    print("done:", json.dumps(built, indent=2))

if __name__ == "__main__":
    main()
