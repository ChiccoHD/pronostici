"""Tennis: storico e incontri in programma da ESPN (tabelloni completi dei tornei), Elo per superficie."""
import logging
import math
from datetime import date, datetime, timedelta, timezone

from . import config, photos, store
from .config import CACHE, PUBLIC_DATA
from .sources import espn
from .models import tennis as T
from .models.common import Scorer

log = logging.getLogger("tennis")

HISTORY_DAYS = 730   # due anni di storico
SCAN_STEP = 4        # ogni torneo dura almeno una settimana: un giorno ogni 4 li prende tutti
RESCAN_DAYS = 12     # gli ultimi giorni si riscaricano sempre (risultati nuovi)

CLAY = ("roland garros", "french open", "monte carlo", "monte-carlo", "madrid", "rome", "roma", "internazionali",
        "barcelona", "hamburg", "bastad", "båstad", "gstaad", "umag", "kitzbuhel", "kitzbühel", "estoril",
        "marrakech", "houston", "buenos aires", "rio de janeiro", "rio open", "santiago", "cordoba", "córdoba",
        "lyon", "geneva", "munich", "bmw open", "bucharest", "iasi", "iași", "palermo", "prague", "parma",
        "rabat", "bogota", "bogotá", "charleston", "stuttgart porsche", "strasbourg", "rouen", "budapest",
        "lausanne", "warsaw", "bad homburg porsche", "sopo", "colsanitas", "directv open", "cluj", "gstaad")
GRASS = ("wimbledon", "queen", "halle", "s-hertogenbosch", "'s-hertogenbosch", "libema", "eastbourne",
         "mallorca", "newport", "berlin", "bad homburg", "nottingham", "birmingham", "stuttgart boss", "boss open")


def surface_of(tournament: str, location: str, d: str) -> str:
    t = f"{tournament} {location}".lower()
    if any(k in t for k in GRASS):
        return "Grass"
    if any(k in t for k in CLAY):
        return "Clay"
    month = int(d[5:7]) if d else 1
    if month in (4, 5):
        return "Clay"
    return "Hard"


def _history(tour: str, today: date, status: dict) -> list[dict]:
    path = CACHE / "tennis" / f"espn_{tour}.json"
    cache = store.load(path, {"scanned": [], "matches": {}})
    scanned = set(cache["scanned"])
    matches = cache["matches"]
    start = today - timedelta(days=HISTORY_DAYS)
    days = []
    d = start
    while d <= today:
        iso = d.isoformat()
        if iso not in scanned or d >= today - timedelta(days=RESCAN_DAYS):
            days.append(d)
        d += timedelta(days=SCAN_STEP)
    if today not in days:
        days.append(today)
    new = 0
    for d in days:
        evs = espn.scoreboard_day("tennis", tour, d)
        for m in espn.tennis_matches(evs or [], tour):
            surf = surface_of(m["tournament"], m["location"], (m["date"] or "")[:10])
            row = espn.tennis_result_row(m, tour, surf)
            if row and row["id"] not in matches:
                matches[row["id"]] = row
                new += 1
        if evs is not None:
            scanned.add(d.isoformat())
    cutoff = (today - timedelta(days=HISTORY_DAYS + 30)).isoformat()
    matches = {k: v for k, v in matches.items() if v["date"] >= cutoff}
    store.save(path, {"scanned": sorted(scanned), "matches": matches})
    status["storico"] = f"{len(matches)} incontri (+{new})"
    return sorted(matches.values(), key=lambda m: (m["date"], m["id"]))


ROUND_ORDER = ["Qualifying", "Group Stage", "Round Robin", "Round 1", "Round of 128", "Round 2", "Round of 64", "Round 3", "Round of 32", "Round 4",
               "Round of 16", "Quarterfinal", "Quarterfinals", "Semifinal", "Semifinals", "Final"]


def _round_key(name: str) -> int:
    n = (name or "").strip()
    for i, k in enumerate(ROUND_ORDER):
        if n.lower() == k.lower():
            return i
    return 50 if "final" in n.lower() else 5


def _tournaments(tour, todo, results, elo, today, index) -> list[dict]:
    """Tabellone di ogni torneo in corso: turni giocati e in programma, chi è ancora in gara e la stima di chi vince il torneo.
    La stima non conosce l'ordine esatto del tabellone: per ogni giocatore moltiplica la probabilità media di battere
    gli altri rimasti, per il numero di turni che mancano (indicativa)."""
    out = []
    by_t = {}
    for m in todo:
        by_t.setdefault(m["tournament"], []).append(m)
    start = (today - timedelta(days=16)).isoformat()
    for name, ups in by_t.items():
        done = [r for r in results if r.get("tournament") == name and r["date"] >= start]
        surface = surface_of(name, ups[0].get("location"), (ups[0].get("date") or "")[:10])
        idx = {e["id"].split("-")[-1]: e for e in index if e["sport"] == "tennis" and e["league"] == tour}
        rounds = {}
        for r in done:
            rounds.setdefault(r.get("round") or "Turno", []).append({"w": r["w"], "l": r["l"], "sets": r.get("sets"), "d": r["date"]})
        for m in ups:
            a, b = m["players"]
            e = idx.get(str(m["id"]))
            rounds.setdefault(m.get("round") or "Turno", []).append({"a": a["name"], "b": b["name"], "d": m.get("date"),
                                                                     "id": e["id"] if e else None, "p": e["main"][0] if e else None})
        losers = {r["l"] for r in done}
        group = any("group" in (k or "").lower() or "robin" in (k or "").lower() for k in rounds)
        alive = sorted({p["name"] for m in ups for p in m["players"]} | ({r["w"] for r in done} - losers if not group else set()))
        if group:    # girone all'italiana: nessuno è eliminato finché non finisce il girone
            alive = sorted({p["name"] for m in ups for p in m["players"]} | {r["w"] for r in done} | {r["l"] for r in done})
        left = max(1, math.ceil(math.log2(max(2, len(alive))))) if not group else 3
        strength = {}
        for p in alive:
            others = [q for q in alive if q != p]
            avg = sum(elo.prob(p, q, surface) for q in others) / max(1, len(others))
            strength[p] = avg ** left
        tot = sum(strength.values()) or 1
        title = sorted(({"name": p, "p": round(v / tot, 4)} for p, v in strength.items()), key=lambda x: -x["p"])[:12]
        out.append({"tour": tour, "name": name, "surface": surface, "group": group,
                    "rounds": [{"name": k, "m": v} for k, v in sorted(rounds.items(), key=lambda kv: _round_key(kv[0]))],
                    "title": title, "alive": len(alive)})
    return out


def _rankings(tour: str, today: date, status: dict) -> dict:
    """Classifica mondiale ESPN (prime 150, una richiesta per circuito). Si tiene una fotografia a settimana in
    data/cache/tennis/rank_<circuito>.json: per ora è solo informazione nel sito, la storia servirà a provarla nel modello."""
    path = CACHE / "tennis" / f"rank_{tour}.json"
    cache = store.load(path, {"weeks": {}})
    week = (today - timedelta(days=today.weekday())).isoformat()
    if week not in cache["weeks"]:
        try:
            js = espn.http.get_json(f"{espn.SITE}/tennis/{tour}/rankings", tries=2) or {}
            rows = ((js.get("rankings") or [{}])[0] or {}).get("ranks") or []
            got = {(r.get("athlete") or {}).get("displayName"): r.get("current") for r in rows if r.get("current")}
            got.pop(None, None)
            if got:
                cache["weeks"][week] = got
                cache["weeks"] = dict(sorted(cache["weeks"].items())[-104:])
                store.save(path, cache)
        except Exception as ex:
            status["classifica"] = f"errore: {type(ex).__name__}"
    last = cache["weeks"][max(cache["weeks"])] if cache["weeks"] else {}
    status["classifica"] = status.get("classifica") or f"{len(last)} giocatori in classifica"
    return last


RANK_MIN_WEEKS = 8          # settimane di classifiche salvate prima di provare la classifica nel modello
RANK_UNRANKED = 200         # chi è fuori dalle prime 150 conta come 200°


def rank_blend(tour: str, results: list[dict], today: date, status: dict) -> dict:
    """Prova la classifica mondiale nel modello (si attiva da sola): con almeno RANK_MIN_WEEKS fotografie settimanali,
    per ogni incontro dopo la prima fotografia usa la classifica della settimana prima e mescola
    logit p = (1 − w)·logit p_Elo + w·k·(ln r_perdente − ln r_vincente). w e k scelti sulla prima metà degli
    incontri, tenuti solo se migliorano la seconda metà. Una volta a settimana, cache rank_blend_<circuito>.json."""
    import bisect
    import math
    path = CACHE / "tennis" / f"rank_blend_{tour}.json"
    week = list(today.isocalendar()[:2])
    cache = store.load(path, {})
    if cache.get("week") == week:
        status["classifica_nel_modello"] = cache.get("txt")
        return cache
    hist = (store.load(CACHE / "tennis" / f"rank_{tour}.json", {"weeks": {}}) or {}).get("weeks", {})
    res = {"week": week, "w": 0.0, "k": 0.0}
    if len(hist) < RANK_MIN_WEEKS:
        res["txt"] = f"in attesa: {len(hist)} settimane di classifiche su {RANK_MIN_WEEKS}"
    else:
        weeks = sorted(hist)
        first = weeks[0]
        rows = []
        elo = T.Elo()
        off = T.NEW_OFF.get(tour)
        for m in sorted(results, key=lambda x: x["date"]):
            if m["comment"] not in ("Completed", "Retired"):
                continue
            if m["comment"] == "Completed" and m["date"][:10] > first:
                i = bisect.bisect_left(weeks, m["date"][:10]) - 1
                rk = hist[weeks[max(i, 0)]]
                rw, rl = rk.get(m["w"]), rk.get(m["l"])
                if rw or rl:
                    rows.append((m["date"][:10], elo.prob(m["w"], m["l"], m["surface"]),
                                 math.log(rl or RANK_UNRANKED) - math.log(rw or RANK_UNRANKED)))
            elo.update(m["w"], m["l"], m["surface"], m["date"])
        lg = lambda p: math.log(p / (1 - p))

        def ll(rs, w, k):
            t = 0.0
            for _, p, d in rs:
                z = (1 - w) * lg(min(max(p, 1e-4), 1 - 1e-4)) + w * k * d
                t += math.log(1 + math.exp(-z))      # il vincente è sempre il primo
            return t / len(rs)
        grid = [(w / 10, k / 10) for w in range(0, 7) for k in range(3, 16, 2)]
        if len(rows) >= 300:
            mid = rows[len(rows) // 2][0]
            tr, te = [r for r in rows if r[0] < mid], [r for r in rows if r[0] >= mid]
            w1, k1 = min(grid, key=lambda g: ll(tr, *g))
            before, after = ll(te, 0, 0), ll(te, w1, k1)
            res["prova"] = [len(te), round(before, 4), round(after, 4)]
            if w1 > 0 and after < before - 0.002:
                res["w"], res["k"] = min(grid, key=lambda g: ll(rows, *g))
            res["txt"] = (f"attiva: peso {res['w']:.1f}, prova {before:.3f} → {after:.3f} su {len(te)} incontri" if res["w"]
                          else f"provata, non migliora ({before:.3f} → {after:.3f} su {len(te)} incontri)")
        else:
            res["txt"] = f"in attesa: {len(rows)} incontri con classifica su 300"
    store.save(path, res)
    status["classifica_nel_modello"] = res["txt"]
    return res


def apply_rank(pa: float, ra, rb, blend: dict) -> float:
    """Probabilità del primo giocatore con la classifica mescolata all'Elo (solo se la prova l'ha attivata)."""
    import math
    w, k = blend.get("w", 0), blend.get("k", 0)
    if not w or not (ra or rb):
        return pa
    z = (1 - w) * math.log(pa / (1 - pa)) + w * k * (math.log(rb or RANK_UNRANKED) - math.log(ra or RANK_UNRANKED))
    return 1 / (1 + math.exp(-z))


def build(today: date):
    index, reliability, status_all = [], {}, {}
    tours_out = []
    now = datetime.now(timezone.utc)
    for tour in ("atp", "wta"):
        status = {}
        try:
            results = _history(tour, today, status)
            if len(results) < 200:
                status_all[tour] = {**status, "errore": "storico insufficiente"}
                continue
            sc = Scorer()
            elo = T.build_elo(results, scorer=sc, score_from=(today - timedelta(days=365)).isoformat(), tour=tour)
            ranks = _rankings(tour, today, status)
            try:
                blend = rank_blend(tour, results, today, status)
            except Exception as ex:
                log.exception("Classifica nel modello %s", tour)
                status["classifica_nel_modello"] = f"errore: {type(ex).__name__}"
                blend = {}
            bt = sc.summary()
            reliability[tour] = {"name": tour.upper(), "win": bt}
            known = {m["w"] for m in results} | {m["l"] for m in results}

            seen, todo = set(), []
            for k in range(config.DAYS_AHEAD["tennis"] + 1):
                for m in espn.tennis_matches(espn.scoreboard("tennis", tour, today + timedelta(days=k)), tour):
                    if m["state"] in ("pre", "in") and m["id"] not in seen:   # anche gli incontri in corso
                        seen.add(m["id"])
                        todo.append(m)
            status["espn"] = f"{len(todo)} incontri in programma"
            profiles = {}
            for m in todo:
                a, b = m["players"]
                surface = surface_of(m["tournament"], m["location"], (m["date"] or "")[:10])
                pa = apply_rank(min(max(elo.prob(a["name"], b["name"], surface), 1e-4), 1 - 1e-4),
                                ranks.get(a["name"]), ranks.get(b["name"]), blend)
                mk = T.markets(pa, tour, surface, m["best_of"])
                pls = []
                for p in (a, b):
                    s = T.player_summary(results, p["name"], surface, today.isoformat()) if p["name"] in known \
                        else {"name": p["name"], "matches_known": 0}
                    s["display"] = p["name"]
                    s["rank"] = p.get("rank") or s.get("rank")
                    if ranks.get(p["name"]):
                        s["wrank"] = ranks[p["name"]]          # classifica mondiale (solo informazione, prime 150)
                    s["country"] = p.get("country")
                    s["cc"] = p.get("cc")
                    s["flag"] = p.get("flag")
                    s["pid"] = p.get("pid") or p.get("id") or None  # numero ESPN del giocatore: serve al sito per la foto
                    try:
                        ph = photos.tennis_photo(p["name"], s["pid"], today)
                        if ph is not None:
                            s["photo"] = ph
                    except Exception:
                        log.exception("Foto tennista %s", p["name"])
                    s["elo"] = round(elo.rating(p["name"], surface))
                    pls.append(s)
                    if p["name"] not in profiles:
                        pr = T.player_profile(results, p["name"], elo, today.isoformat())
                        profiles[p["name"]] = {**pr, "country": p.get("country"), "flag": p.get("flag"), "pid": s.get("pid"),
                                               "seed": p.get("rank"), "wrank": ranks.get(p["name"]),
                                               **({"photo": s["photo"]} if "photo" in s else {})}
                detail = {
                    "id": f"tennis-{tour}-{m['id']}", "sport": "tennis", "league": tour,
                    "league_name": f"{tour.upper()} · {m['tournament']}", "tournament": m["tournament"],
                    "round": m.get("round"), "surface": surface, "date": m["date"], "time_valid": m.get("time_valid"),
                    "home": {"name": a["name"]}, "away": {"name": b["name"]},
                    "markets": mk, "players": {"home": pls[0], "away": pls[1]},
                    "h2h": T.h2h(results, a["name"], b["name"]),
                    "low_data": pls[0].get("matches_known", 0) < 15 or pls[1].get("matches_known", 0) < 15,
                    "reliability": bt.get("grade"), "updated": now.isoformat(timespec="minutes"),
                }
                store.save(PUBLIC_DATA / "events" / f"{detail['id']}.json", detail)
                tot = list(mk["totals"].items())
                index.append({"id": detail["id"], "sport": "tennis", "league": tour,
                              "league_name": detail["league_name"], "date": m["date"], "time_valid": m.get("time_valid"),
                              "home": a["name"], "away": b["name"], "main": mk["win"], "main_labels": ["1", "2"],
                              "home_short": a.get("cc"), "away_short": b.get("cc"),
                              "home_flag": a.get("flag"), "away_flag": b.get("flag"),
                              "book": None, "extra": {f"Over {k}": v for k, v in tot[3:4]}, "surface": surface,
                              "bo": m["best_of"]})
            store.save(PUBLIC_DATA / "tennis" / f"{tour}.json", {"tour": tour, "updated": now.isoformat(timespec="minutes"),
                                                                 "players": profiles})
            try:
                tours_out.extend(_tournaments(tour, todo, results, elo, today, index))
            except Exception:
                log.exception("Tabellone %s", tour)
            status_all[tour] = status
        except Exception as ex:
            log.exception("Tennis %s", tour)
            status_all[tour] = {**status, "errore": f"{type(ex).__name__}: {ex}"}
    try:
        store.save(PUBLIC_DATA / "tennis" / "tornei.json", {"updated": now.isoformat(timespec="minutes"), "tournaments": tours_out})
    except Exception:
        log.exception("Tabelloni non salvati")
    try:
        photos.save()
    except Exception:
        log.exception("Foto tennisti non salvate")
    return index, reliability, status_all
