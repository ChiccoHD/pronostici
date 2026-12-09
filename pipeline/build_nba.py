"""NBA: calendario e risultati di due stagioni, tabellini dei giocatori, infortuni, quote ESPN."""
import logging
from datetime import date, datetime, timedelta, timezone

from . import config, store, trends
from .config import CACHE, PUBLIC_DATA
from .sources import espn
from .models import nba as N
from .models.common import r

log = logging.getLogger("nba")


def _games(season_year: int, today: date, status: dict, final: bool) -> list[dict]:
    """final=True: stagione conclusa, si scarica una volta sola."""
    path = CACHE / "nba" / f"games_{season_year}.json"
    cached = {g["id"]: g for g in store.load(path, [])}
    if final and cached:
        return list(cached.values())
    start = date(season_year, 10, 1)
    end = date(season_year + 1, 6, 30) if final else today + timedelta(days=config.DAYS_AHEAD["nba"])
    done = [g for g in cached.values() if g.get("hs") is not None]
    if done and not final:
        start = max(start, date.fromisoformat(max(g["date"][:10] for g in done)) - timedelta(days=3))
    events = espn.scoreboard_range("basketball", "nba", start, end, chunk_days=10)
    for ev in events:
        p = espn.parse_event(ev)
        if not p or p.get("season_type") not in (2, 3, None):
            continue
        g = {"id": p["id"], "date": p["date"], "state": p["state"], "home": p["home"]["id"],
             "away": p["away"]["id"], "home_name": p["home"]["name"], "away_name": p["away"]["name"],
             "home_abbr": p["home"]["abbr"], "away_abbr": p["away"]["abbr"],
             "home_color": p["home"].get("color"), "away_color": p["away"].get("color"),
             "home_alt": p["home"].get("alt"), "away_alt": p["away"].get("alt"),
             "home_logo": p["home"].get("logo"), "away_logo": p["away"].get("logo"),
             "hs": p["home"]["score"] if p["completed"] else None,
             "as": p["away"]["score"] if p["completed"] else None}
        if p.get("odds"):
            g["odds"] = p["odds"]
        elif cached.get(p["id"], {}).get("odds"):
            g["odds"] = cached[p["id"]]["odds"]
        cached[p["id"]] = g
    if events:
        status["espn"] = "ok"
    out = sorted(cached.values(), key=lambda g: g["date"])
    store.save(path, out)
    return out


def _box(season_year: int, games: list[dict], status: dict, max_new: int = 200) -> list[dict]:
    path = CACHE / "nba" / f"box_{season_year}.json"
    box = store.load(path, {})
    todo = [g for g in games if g.get("hs") is not None and (g["id"] not in box or "pred" not in box[g["id"]])][:max_new]
    for g in todo:
        summ = espn.summary("basketball", "nba", g["id"])
        if summ:
            box[g["id"]] = {"date": g["date"][:10], "lines": espn.nba_player_lines(summ), "pred": espn.predictor(summ)}
    if todo:
        store.save(path, box)
    status["tabellini"] = f"{len(box)} partite"
    lines = []
    for gid, b in box.items():
        for x in b["lines"]:
            lines.append({**x, "event": gid, "date": b["date"]})
    return lines, {gid: b.get("pred") for gid, b in box.items() if b.get("pred") is not None}


PROPS_CAL_DAYS = 40      # giorni di partite su cui si prova la correzione delle giocate sui giocatori


def props_cal(lines: list[dict], games: list[dict], today: date, status: dict) -> dict:
    """Taratura automatica delle giocate sui giocatori (dicembre 2026): una volta a settimana rifà le previsioni dei
    giocatori sulle partite degli ultimi PROPS_CAL_DAYS giorni con i soli dati di prima, poi cerca la correzione
    p' = σ(a + b·logit p) (solo probabilità dal 50% in su). Si usa solo se, scelta sulla prima metà dei giorni,
    migliora la seconda metà. Prima prova (novembre 2026, 21.563 giocate): 0,86 → 0,82, 0,93 → 0,90."""
    import math
    path = CACHE / "nba" / "props_cal.json"
    cal = store.load(path, {})
    if cal.get("week") == today.isocalendar()[:2] and "a" in cal:
        status["taratura_giocatori"] = cal.get("txt")
        return cal
    lg = lambda p: math.log(p / (1 - p))
    sg = lambda z: 1 / (1 + math.exp(-z))
    by_team = {}
    for g in games:
        if g.get("hs") is not None:
            for t in (g["home"], g["away"]):
                by_team.setdefault(t, []).append((g["date"][:10], g["id"]))
    lines = sorted(lines, key=lambda x: x["date"])
    by_game = {}
    for x in lines:
        by_game.setdefault(x["event"], {})[x["pid"]] = x
    start = (today - timedelta(days=PROPS_CAL_DAYS)).isoformat()
    days = sorted({x["date"] for x in lines if x["date"] >= start})
    pairs = []
    k = 0
    for d in days:
        while k < len(lines) and lines[k]["date"] < d:
            k += 1
        prior = lines[:k]
        for g in games:
            if g["date"][:10] != d or g["id"] not in by_game:
                continue
            act = by_game[g["id"]]
            for t in (g["home"], g["away"]):
                ids = [gid for dd, gid in sorted(by_team.get(t, []), reverse=True) if dd < d]
                for pl in N.player_props(prior, t, ids, 1.0, {}):
                    a = act.get(pl["pid"])
                    if not a:
                        continue
                    for stat, v in (pl.get("props") or {}).items():
                        val = a.get("pts", 0) + a.get("reb", 0) + a.get("ast", 0) if stat == "pra" else a.get(stat)
                        if val is None:
                            continue
                        for line, pr in v["p"].items():
                            if pr >= 0.5:
                                pairs.append((d, pr, val >= int(line)))

    def ll(ps, a, b):
        tot = 0.0
        for _, p, y in ps:
            q = sg(a + b * lg(min(max(p, 1e-4), 1 - 1e-4)))
            tot -= math.log(max(1e-9, q if y else 1 - q))
        return tot / len(ps)
    grid = [(a / 40, b / 40) for a in range(-12, 13) for b in range(28, 45)]
    res = {"week": list(today.isocalendar()[:2]), "a": 0.0, "b": 1.0, "n": len(pairs)}
    if len(pairs) >= 2000:
        ds = sorted({d for d, _, _ in pairs})
        mid = ds[len(ds) // 2]
        tr, te = [x for x in pairs if x[0] < mid], [x for x in pairs if x[0] >= mid]
        a1, b1 = min(grid, key=lambda ab: ll(tr, *ab))
        before, after = ll(te, 0, 1), ll(te, a1, b1)
        if after < before - 0.0003:
            res["a"], res["b"] = min(grid, key=lambda ab: ll(pairs, *ab))
        res["prova"] = [round(before, 4), round(after, 4)]
        res["map"] = {str(p): round(sg(res["a"] + res["b"] * lg(p)), 3) for p in (0.6, 0.8, 0.9, 0.95)}
    res["txt"] = (f"a {res['a']:+.2f}, b {res['b']:.2f} su {len(pairs)} giocate" if (res["a"] or res["b"] != 1)
                  else f"nessuna correzione ({len(pairs)} giocate)")
    store.save(path, res)
    status["taratura_giocatori"] = res["txt"]
    return res


def cal_props(players: list[dict], cal: dict) -> list[dict]:
    """Applica la taratura delle giocate sui giocatori (solo da 50% in su, dove è stata provata)."""
    import math
    a, b = cal.get("a", 0.0), cal.get("b", 1.0)
    if not a and b == 1:
        return players
    lg = lambda p: math.log(p / (1 - p))
    for pl in players:
        for v in (pl.get("props") or {}).values():
            v["p"] = {k: (round(1 / (1 + math.exp(-(a + b * lg(min(max(p, 1e-4), 1 - 1e-4))))), 3) if p >= 0.5 else p)
                      for k, p in v["p"].items()}
    return players


def on_off(lines: list[dict], games: list[dict]) -> dict:
    """Con e senza: per ogni squadra e giocatore, margine medio della squadra nelle partite giocate da lui e in quelle
    in cui non ha giocato (solo partite con tabellino). {(squadra, pid): {"w": [n, margine], "wo": [n, margine]}}"""
    res = {}
    for g in games:
        if g.get("hs") is not None:
            res[g["id"]] = {g["home"]: g["hs"] - g["as"], g["away"]: g["as"] - g["hs"]}
    played, team_games = {}, {}
    for x in lines:
        gid, t = x["event"], str(x.get("team"))
        if gid not in res or t not in res[gid]:
            continue
        team_games.setdefault(t, set()).add(gid)
        if (x.get("min") or 0) > 0:
            played.setdefault((t, str(x["pid"])), set()).add(gid)
    out = {}
    for (t, pid), gs in played.items():
        allg = team_games.get(t, set())
        wo = allg - gs
        if len(gs) < 3:
            continue
        m = lambda S: round(sum(res[g][t] for g in S) / len(S), 1) if S else None
        out[(t, pid)] = {"w": [len(gs), m(gs)], "wo": [len(wo), m(wo)]}
    return out


def build(today: date):
    status = {}
    sy = config.nba_season_start_year(today)
    try:
        prev = _games(sy - 1, today, status, final=True)
        cur = _games(sy, today, status, final=False)
    except Exception as ex:
        log.exception("NBA calendario")
        return [], {}, {"errore": f"{type(ex).__name__}: {ex}"}
    games = prev + cur
    cur_done = [g for g in cur if g.get("hs") is not None]
    season_from = min((g["date"][:10] for g in cur), default=f"{sy}-10-15")
    lines, preds = _box(sy, cur, status)
    try:
        onoff = on_off(lines, cur)
    except Exception:
        log.exception("Con e senza")
        onoff = {}
    bpi_path = CACHE / "nba" / f"bpi_{sy}.json"
    bpi = store.load(bpi_path, {})        # previsione ESPN registrata prima della partita
    preds = {**preds, **bpi}
    mdl = N.fit(games, today, season_from)
    if mdl is None:
        return [], {}, {**status, "errore": "storico insufficiente"}
    bt = N.backtest(games, (date.fromisoformat(prev[0]["date"][:10]) + timedelta(days=45)).isoformat() if prev else season_from,
                    season_from, preds)
    w_espn = bt["espn"]["weight"]
    status["incrocio_espn"] = bt["espn"]
    reliability = {"nba": {"name": "NBA", **bt}}
    rec = N.records(games, season_from)
    rest = N.rest_days(games)
    names = {}
    for g in games:
        for side in ("home", "away"):
            old = names.get(g[side], (None, None, None, None))
            names[g[side]] = (g[side + "_name"], g.get(side + "_abbr"), g.get(side + "_color") or old[2], g.get(side + "_logo") or old[3])
    team_ids = {}
    for g in sorted(cur_done, key=lambda g: g["date"], reverse=True):
        for t in (g["home"], g["away"]):
            team_ids.setdefault(t, []).append(g["id"])

    now = datetime.now(timezone.utc)
    upcoming = [g for g in cur if g["state"] in ("pre", "in")     # anche quelle in corso
                and datetime.fromisoformat(g["date"].replace("Z", "+00:00")) >= now - timedelta(hours=4)
                and date.fromisoformat(g["date"][:10]) <= today + timedelta(days=config.DAYS_AHEAD["nba"])]
    try:
        pcal = props_cal(lines, cur_done, today, status)
    except Exception as ex:
        log.exception("Taratura giocatori NBA")
        status["taratura_giocatori"] = f"errore: {type(ex).__name__}"
        pcal = {}
    try:            # quote dei punti dei giocatori (The Odds API, solo se c'è la chiave): solo confronto
        from .sources import oddsapi
        pp_odds = oddsapi.player_points(upcoming, status)
    except Exception as ex:
        log.exception("Quote giocatori")
        status["quote_giocatori"] = f"non disponibili ({type(ex).__name__})"
        pp_odds, oddsapi = {}, None

    def with_book(players, gid):
        od = pp_odds.get(gid) or {}
        if not od or oddsapi is None:
            return players
        for pl in players:
            mine = od.get(oddsapi._norm(pl.get("name")))
            v = (pl.get("props") or {}).get("pts")
            if mine and v:
                # «almeno L punti» = Over (L − 0,5) del bookmaker
                v["book"] = {k: mine[str(int(k) - 0.5)] for k in v["p"] if str(int(k) - 0.5) in mine}
        return players
    index = []
    for g in upcoming:
        try:
            summ = espn.summary("basketball", "nba", g["id"]) or {}
            inj = espn.injuries(summ)
            book = espn.pickcenter_odds(summ) or g.get("odds")
            hb = rest.get((g["id"], g["home"]), 9) == 1
            ab = rest.get((g["id"], g["away"]), 9) == 1
            p_espn = espn.predictor(summ)
            if p_espn is not None:
                bpi[g["id"]] = round(p_espn, 4)
            th = N.team_summary(games, g["home"], season_from)
            ta = N.team_summary(games, g["away"], season_from)
            inj_h = {x["pid"]: x for x in inj.get(g["home"], [])}
            inj_a = {x["pid"]: x for x in inj.get(g["away"], [])}
            # prima i giocatori (per sapere chi manca e quanto pesa), poi i mercati con gli assenti
            pl_h0 = N.player_props(lines, g["home"], team_ids.get(g["home"], []), 1.0, inj_h)
            pl_a0 = N.player_props(lines, g["away"], team_ids.get(g["away"], []), 1.0, inj_a)
            adj = (N.injury_impact(pl_h0), N.injury_impact(pl_a0))
            shift = N.blend_shift(mdl, g["home"], g["away"], hb, ab, p_espn, w_espn, adj)
            mk = N.markets(mdl, g["home"], g["away"], hb, ab, book, shift, adj)
            mk["espn_bpi"] = p_espn
            mk["espn_weight"] = w_espn if p_espn is not None else 0.0
            mk["injury_pts"] = list(adj)
            fh = mk["exp"][0] / (th["season"].get("pf") or mk["exp"][0])
            fa = mk["exp"][1] / (ta["season"].get("pf") or mk["exp"][1])
            def team(t, b2b, injd):
                n = names.get(t, (t, None, None, None))
                rr = rec.get(t, {"w": 0, "l": 0})
                return {"name": n[0], "short": n[1], "color": n[2], "logo": n[3], "id": t, "lk": "nba", "record": rr,
                        "b2b": b2b, "rating": mdl.ratings().get(t), "injuries": list(injd.values())}
            detail = {
                "id": f"basket-nba-{g['id']}", "sport": "nba", "league": "nba", "league_name": "NBA",
                "date": g["date"], "home": team(g["home"], hb, inj_h), "away": team(g["away"], ab, inj_a),
                "markets": mk, "book": book,
                "form": {"home": th, "away": ta}, "h2h": N.h2h(games, g["home"], g["away"]),
                "trends": {"home": trends.nba(th["last"], "home"), "away": trends.nba(ta["last"], "away")},
                "players": {"home": with_book(cal_props(N.player_props(lines, g["home"], team_ids.get(g["home"], []), fh, inj_h), pcal), g["id"]),
                            "away": with_book(cal_props(N.player_props(lines, g["away"], team_ids.get(g["away"], []), fa, inj_a), pcal), g["id"])},
                "names": {t: v[0] for t, v in names.items()},
                "onoff": {side: {pid: v for (t, pid), v in onoff.items() if t == str(g[side])} for side in ("home", "away")},
                "reliability": bt["win"].get("grade"),
                "updated": now.isoformat(timespec="minutes"),
            }
            store.save(PUBLIC_DATA / "events" / f"{detail['id']}.json", detail)
            index.append({"id": detail["id"], "sport": "nba", "league": "nba", "league_name": "NBA",
                          "date": g["date"], "home": detail["home"]["name"], "away": detail["away"]["name"],
                          "home_short": detail["home"]["short"], "away_short": detail["away"]["short"],
                          "home_color": detail["home"]["color"], "away_color": detail["away"]["color"],
                          "home_logo": detail["home"]["logo"], "away_logo": detail["away"]["logo"],
                          "main": mk["win"], "main_labels": ["1", "2"],
                          "book": [r(book["p_home"]), r(book["p_away"])] if book and book.get("p_home") else None,
                          "extra": {f"Over {mk['total_line']:g}": mk["totals"].get(f"{mk['total_line']:g}")},
                          "exp_score": mk["exp"],
                          # giocatori importanti fuori (almeno 12 punti di media): si vedono già nell'elenco
                          "out": [[p["name"] for p in detail["players"][s] if p.get("out") and (p.get("avg15") or {}).get("pts", 0) >= 12]
                                  for s in ("home", "away")]})
        except Exception as ex:
            log.exception("NBA partita %s", g["id"])
            status.setdefault("errori_partite", []).append(f"{g['id']}: {ex}")
    store.save(bpi_path, bpi)
    try:  # classifica e schede squadra: un errore qui non tocca le partite
        league_page(games, lines, rec, names, season_from)
    except Exception:
        log.exception("Pagina NBA")
    status["partite_in_arrivo"] = len(upcoming)
    status["partite_stagione"] = len(cur_done)
    return index, reliability, status


# ---------------------------------------------------------------- classifica e schede squadra

EAST = {"ATL", "BOS", "BKN", "CHA", "CHI", "CLE", "DET", "IND", "MIA", "MIL", "NY", "ORL", "PHI", "TOR", "WSH"}


def league_page(games, lines, rec, names, season_from):
    from collections import defaultdict
    by_team = defaultdict(lambda: defaultdict(list))
    for x in lines:
        by_team[x["team"]][x["pid"]].append(x)
    rows, teams = [], {}
    for t, n in names.items():
        rr = rec.get(t)
        if not rr:
            continue
        summ = N.team_summary(games, t, season_from)
        gp = rr["w"] + rr["l"]
        row = {"id": t, "name": n[0], "short": n[1], "color": n[2], "logo": n[3], "w": rr["w"], "l": rr["l"],
               "pct": round(rr["w"] / gp, 3) if gp else 0, "group": "Est" if n[1] in EAST else "Ovest",
               "pf": summ["season"].get("pf"), "pa": summ["season"].get("pa"), "form": summ["form5"].get("seq", [])}
        rows.append(row)
        players = []
        for pid, rs in by_team[t].items():
            rs = sorted(rs, key=lambda x: x["date"], reverse=True)
            b = N.player_block(rs, 200)
            if b and b["min"] >= 8:
                players.append({"pid": pid, "name": rs[0]["name"], "pos": rs[0].get("pos"), "gp": len(rs), **b})
        players.sort(key=lambda p: -p["pts"])
        teams[t] = {"id": t, "name": n[0], "short": n[1], "color": n[2], "logo": n[3], "record": rr, "group": row["group"],
                    "last": summ["last"][:10], "form5": summ["form5"], "form10": summ["form10"], "season": summ["season"],
                    "home_season": summ["home_season"], "away_season": summ["away_season"], "players": players[:15],
                    "trends": trends.nba(summ["last"])}
    for g in ("Est", "Ovest"):
        grp = sorted([x for x in rows if x["group"] == g], key=lambda x: (-x["pct"], -x["w"]))
        for i, x in enumerate(grp, 1):
            x["pos"] = i
    rows.sort(key=lambda x: (x["group"], x["pos"]))
    for t in teams.values():
        t["pos"] = next(x["pos"] for x in rows if x["id"] == t["id"])
    store.save(PUBLIC_DATA / "leagues" / "nba.json", {
        "key": "nba", "name": "NBA", "sport": "nba", "updated": datetime.now(timezone.utc).isoformat(timespec="minutes"),
        "table": rows, "teams": teams, "names": {t: v[0] for t, v in names.items()}})
