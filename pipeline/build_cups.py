"""Coppe europee (Champions, Europa League, Conference) e Champions femminile.

Le squadre di una coppa arrivano da campionati diversi, quindi serve una scala comune:
il modello si adatta su tre stagioni di 11 campionati europei (football-data) più le partite
di coppa (ESPN). Sono le partite di coppa a collegare i campionati tra loro.
La Champions femminile usa solo i risultati ESPN della competizione (meno dati, meno affidabile)."""
import logging
from datetime import date, datetime, timedelta, timezone

from . import config, http, store
from .config import CACHE, CUPS, EURO_LINK_FD, EURO_LINK_FDNEW, PUBLIC_DATA, SOCCER_LEAGUES, WOMEN_CUPS
from .names import Matcher, norm
from .sources import espn, footballdata
from .models import soccer as S
from .build_soccer import _fd_history, espn_book, PLAYER_BASE
from . import photos, trends, weather

log = logging.getLogger("cups")

CUP_WEEKDAYS = {1, 2, 3}       # martedì, mercoledì, giovedì
RESCAN_DAYS = 10


DOM_CODES = {"ita": ["I1", "I2"], "eng": ["E0", "E1", "E2"], "esp": ["SP1", "SP2"], "ger": ["D1", "D2"], "fra": ["F1", "F2"]}
MAX_BACK = 40   # giorni passati scaricati per giro e per coppa (il primo storico arriva in qualche giro)


def _cup_events(code: str, start: date, end: date, today: date, status: dict, any_day: bool = False) -> list[dict]:
    """Partite di una coppa tra due date, scaricando solo i giorni di coppa e una volta sola quelli passati."""
    path = CACHE / "cups" / f"{code}.json"
    cache = store.load(path, {"scanned": [], "events": {}})
    scanned, events = set(cache["scanned"]), cache["events"]
    d, n_req, n_back = start, 0, 0
    while d <= end:
        iso = d.isoformat()
        weekend_final = d.month in (5, 6) and d.weekday() == 5
        # coppe nazionali: anche gli altri giorni, ma solo per i giorni vicini (turni sparsi su più giorni)
        near = any_day and d >= today - timedelta(days=RESCAN_DAYS)
        if (d.weekday() in CUP_WEEKDAYS or weekend_final or near) and (iso not in scanned or d >= today - timedelta(days=RESCAN_DAYS)):
            old = d < today - timedelta(days=RESCAN_DAYS)
            if old and n_back >= MAX_BACK:
                d += timedelta(days=1)
                continue
            n_back += old
            evs = espn.scoreboard_day("soccer", code, d)
            n_req += 1
            if evs is not None:
                for ev in evs:
                    p = espn.parse_event(ev)
                    if p:
                        events[p["id"]] = p
                if d < today - timedelta(days=1):
                    scanned.add(iso)
        d += timedelta(days=1)
    store.save(path, {"scanned": sorted(scanned), "events": events})
    status[f"espn_{code}"] = f"{sum(1 for e in events.values() if e['completed'])} giocate, {n_req} giorni controllati"
    return sorted(events.values(), key=lambda e: e["date"])


# Coefficiente UEFA delle federazioni (5 anni, uomini; aggiornare a ogni stagione, fonte uefa.com / Wikipedia
# "UEFA coefficient", novembre 2026). Serve solo a far partire le squadre senza campionato dal livello della nazione.
UEFA_COEF = {   # riserva: ogni settimana vengono sostituiti da quelli del sito UEFA (sources/uefa.py)
    "England": 103.1, "Italy": 88.3, "Spain": 83.2, "Germany": 81.3, "France": 68.7, "Portugal": 65.0, "Belgium": 59.1,
    "Netherlands": 52.6, "Turkey": 49.9, "Poland": 45.1, "Czechia": 44.7, "Greece": 44.2, "Norway": 38.6, "Denmark": 38.3,
    "Cyprus": 34.2, "Switzerland": 30.2, "Austria": 27.7, "Hungary": 27.3, "Scotland": 26.3, "Sweden": 25.8, "Croatia": 25.7,
    "Romania": 24.9, "Ukraine": 24.3, "Israel": 23.9, "Azerbaijan": 23.7, "Slovenia": 22.8, "Slovakia": 22.4, "Bulgaria": 20.6,
    "Serbia": 18.3, "Russia": 17.3, "Iceland": 17.0, "Ireland": 16.3, "Armenia": 15.8, "Kosovo": 14.0, "Bosnia": 14.0,
    "Latvia": 13.9, "Finland": 13.6, "Kazakhstan": 12.4, "Liechtenstein": 11.0, "Moldova": 10.3, "Faroe Islands": 9.9,
    "Albania": 9.0, "North Macedonia": 9.0, "Belarus": 8.7, "Lithuania": 8.1, "Andorra": 7.8, "Malta": 7.6, "Gibraltar": 7.2,
    "Estonia": 7.0, "Northern Ireland": 6.6, "Georgia": 6.5, "Luxembourg": 6.3, "Montenegro": 5.8, "Wales": 4.5, "San Marino": 3.0,
}
COEF_REF = 30.0
# prefisso dello slug ESPN (es. "ukr.shakhtar_donetsk") → nazione
SLUG_CC = {"eng": "England", "ita": "Italy", "esp": "Spain", "ger": "Germany", "fra": "France", "por": "Portugal", "bel": "Belgium",
           "ned": "Netherlands", "tur": "Turkey", "pol": "Poland", "cze": "Czechia", "gre": "Greece", "nor": "Norway", "den": "Denmark",
           "cyp": "Cyprus", "sui": "Switzerland", "aut": "Austria", "hun": "Hungary", "sco": "Scotland", "swe": "Sweden",
           "cro": "Croatia", "rou": "Romania", "ukr": "Ukraine", "isr": "Israel", "aze": "Azerbaijan", "svn": "Slovenia", "slo": "Slovenia",
           "svk": "Slovakia", "bul": "Bulgaria", "srb": "Serbia", "rus": "Russia", "isl": "Iceland", "irl": "Ireland", "arm": "Armenia",
           "kos": "Kosovo", "bih": "Bosnia", "lva": "Latvia", "fin": "Finland", "kaz": "Kazakhstan", "lie": "Liechtenstein",
           "mda": "Moldova", "fro": "Faroe Islands", "alb": "Albania", "mkd": "North Macedonia", "blr": "Belarus", "ltu": "Lithuania",
           "and": "Andorra", "mlt": "Malta", "gib": "Gibraltar", "est": "Estonia", "nir": "Northern Ireland", "geo": "Georgia",
           "lux": "Luxembourg", "mne": "Montenegro", "wal": "Wales", "smr": "San Marino"}
COUNTRY_ALIAS = {"Türkiye": "Turkey", "Czech Republic": "Czechia", "Republic of Ireland": "Ireland",
                 "Bosnia and Herzegovina": "Bosnia", "Bosnia-Herzegovina": "Bosnia", "Macedonia": "North Macedonia"}
# livello di partenza = (coef/30)^b; scope "cup": solo squadre senza campionato (senza nazione: NO_COUNTRY),
# "all": anche le squadre dei campionati, così la forza dei campionati non dipende solo dalle poche partite di coppa
PRIOR_GRID = [("cup", 0.0), ("cup", 0.2), ("all", 0.3), ("all", 0.45), ("all", 0.6), ("all", 0.8), ("all", 1.0), ("all", 1.25)]
NO_COUNTRY = 0.9
LOWER_DIV = 0.7
CODE_COUNTRY = {"I1": "Italy", "E0": "England", "SP1": "Spain", "D1": "Germany", "F1": "France", "N1": "Netherlands",
                "T1": "Turkey", "SC0": "Scotland", "B1": "Belgium", "P1": "Portugal", "G1": "Greece", "AUT": "Austria",
                "DNK": "Denmark", "POL": "Poland", "ROU": "Romania", "SWE": "Sweden", "SWZ": "Switzerland", "NOR": "Norway",
                "IRL": "Ireland", "FIN": "Finland"}   # le serie B (I2, E1) restano fuori
COUNTRY_MAX_REQ = 40
COUNTRY_NET = True   # spento dai dati di esempio


def _country(name: str | None) -> str | None:
    if not name:
        return None
    name = COUNTRY_ALIAS.get(name, name)
    return name if name in UEFA_COEF else None


def team_countries(cup_events: dict, ids: dict, status: dict) -> dict:
    """{nome squadra: nazione} per le squadre senza campionato. Prima lo slug ESPN della squadra
    (es. "cro.dinamo_zagreb"), poi lo stadio della scheda ESPN, poi lo stadio più frequente nelle partite in casa
    (Verifica fonti modo `nazione`). Cache permanente per id."""
    path = CACHE / "cups" / "countries.json"
    cache = store.load(path, {})
    venue = {}
    for evs in cup_events.values():
        for e in evs:
            c = _country(e.get("country"))
            if c and not e.get("neutral"):
                venue.setdefault(e["home"]["name"], []).append(c)
    out, n_req = {}, 0
    for name, tid in ids.items():
        c = cache.get(str(tid))
        if c is None and COUNTRY_NET and n_req < COUNTRY_MAX_REQ:
            n_req += 1
            c = ""
            js = None
            try:
                js = http.get_json(f"{espn.SITE}/soccer/all/teams/{tid}", delay=0.4, tries=1)
            except Exception:
                log.exception("Nazione %s", name)
            t = (js or {}).get("team") or {}
            pre = str(t.get("slug") or "").split(".")[0] if "." in str(t.get("slug") or "") else ""
            c = SLUG_CC.get(pre, "")
            if not c:
                try:
                    core = http.get_json(f"https://sports.core.api.espn.com/v2/sports/soccer/leagues/uefa.europa/teams/{tid}", delay=0.4, tries=1)
                    c = _country((((core or {}).get("venue") or {}).get("address") or {}).get("country")) or ""
                except Exception:
                    pass
            if js is not None:
                cache[str(tid)] = c
        if not c and venue.get(name):
            vs = venue[name]
            c = max(set(vs), key=vs.count)
        if c:
            out[name] = c
    store.save(path, cache)
    status["nazioni_squadre"] = f"{len(out)} su {len(ids)} ({n_req} richieste)"
    return out


def _levels(cup_only, countries, league_country, scope, b) -> dict:
    lv = lambda c: (UEFA_COEF[c] / COEF_REF) ** b
    top = set(CODE_COUNTRY.values())
    # senza campionato ma di una nazione di cui abbiamo la prima divisione (es. Torreense, serie B portoghese):
    # è una squadra di categoria inferiore, parte più in basso della sua nazione
    out = {t: (lv(countries[t]) * LOWER_DIV if countries[t] in top else lv(countries[t])) if t in countries else NO_COUNTRY
           for t in cup_only}
    if scope == "all":
        out.update({t: lv(c) for t, c in league_country.items()})
    return out


def _prior_level(matches, cup_only, countries, league_country, since, is_test, today, status) -> tuple[str, float]:
    """Sceglie (scope, b) con la log-loss sulle coppe: livello di partenza = (coefficiente della nazione / 30)^b."""
    path = CACHE / "cups" / "prior_level.json"
    old = store.load(path, {})
    if old.get("scope") and old.get("date", "") >= (today - timedelta(days=7)).isoformat():
        status["livello_senza_campionato"] = old
        return old["scope"], old["b"]
    res = {}
    for scope, b in PRIOR_GRID:
        try:
            bt = S.backtest(matches, since, is_test=is_test, prior=_levels(cup_only, countries, league_country, scope, b))
            res[f"{scope}|{b}"] = bt["1x2"].get("logloss")
        except Exception:
            log.exception("Livello %s %s", scope, b)
    ok = {k: v for k, v in res.items() if v is not None}
    if not ok:
        return "cup", 0.0
    scope, b = min(ok, key=ok.get).split("|")
    out = {"scope": scope, "b": float(b), "date": today.isoformat(), "logloss": res, "squadre": len(cup_only),
           "con_nazione": sum(1 for t in cup_only if t in countries)}
    store.save(path, out)
    status["livello_senza_campionato"] = out
    return scope, float(b)


def _as_match(e: dict, home: str, away: str, comp: str) -> dict:
    return {"date": e["date"][:10], "home": home, "away": away, "hg": float(e["home"]["score"]),
            "ag": float(e["away"]["score"]), "comp": comp}


def _detail(key, name, e, home, away, matches, ratings, bt, share, kind):
    lh, la = ratings.lambdas(home, away)
    mk = S.markets(lh, la, share)
    sf = (date.fromisoformat(e["date"][:10]) - timedelta(days=365)).isoformat()

    def team(side, nm):
        t = e[side]
        return {"name": t["name"], "short": t["short"], "abbr": t.get("abbr"), "color": t.get("color"),
                "id": t.get("id"), "lk": (_player_base().get(str(t.get("id") or "")) or {}).get("league"),
                "alt": t.get("alt"), "logo": t.get("logo"), "fd": nm, "rating": ratings.table().get(nm)}
    th, ta = S.team_summary(matches, home, sf), S.team_summary(matches, away, sf)
    known = lambda nm: sum(1 for m in matches if nm in (m["home"], m["away"]))
    # giocatori: i ritmi di stagione nel loro campionato, con i gol attesi di questa partita di coppa
    base = _player_base()
    def players(side, lam):
        b = base.get(str(e[side].get("id") or ""))
        if not b or kind != "men":
            return []
        out = S.player_finalize(b["players"], lam, b["avg"])
        for p in out:
            u = photos.url_for(p["pid"])
            if u is not None:
                p["photo"] = u
        return out
    # tiri, tiri in porta e angoli: ritmi di ciascuna squadra nel suo campionato (come nei campionati,
    # ma ognuna rispetto alla media della sua lega); solo se entrambe giocano in un campionato con football-data
    def counts(nm):
        ch = ((base.get(str(e["home"].get("id") or "")) or {}).get("counts") or {}).get(nm) or _fd_counts(home).get(nm)
        ca = ((base.get(str(e["away"].get("id") or "")) or {}).get("counts") or {}).get(nm) or _fd_counts(away).get(nm)
        if kind != "men" or not ch or not ca:
            return None
        fH, aH, lhH, laH = ch
        fA, aA, lhA, laA = ca
        mH, mA = (lhH + laH) / 2, (lhA + laA) / 2
        eh = (lhH + lhA) / 2 * (fH / mH) ** 0.75 * (aA / mA) ** 0.5
        ea = (laH + laA) / 2 * (fA / mA) ** 0.75 * (aH / mH) ** 0.5
        return eh, ea
    shots, sot, corners = counts("shots"), counts("sot"), counts("corners")
    return {
        "id": f"calcio-{key}-{e['id']}", "sport": "soccer", "league": key, "league_name": name, "cup": kind,
        "date": e["date"], "venue": e.get("venue"),
        "home": team("home", home), "away": team("away", away),
        "markets": mk, "book": espn_book(e) or None, "cards": None,
        "corners": S.count_market(*corners, lines=(7.5, 8.5, 9.5, 10.5, 11.5), disp=1.3) if corners else None,
        "shots": S.count_market(*shots, lines=(20.5, 22.5, 24.5, 26.5, 28.5, 30.5), disp=1.3,
                                team_lines=(8.5, 10.5, 12.5, 14.5, 16.5), team_disp=1.8) if shots else None,
        "sot": S.count_market(*sot, lines=(5.5, 6.5, 7.5, 8.5, 9.5, 10.5, 11.5), disp=1.3,
                              team_lines=(2.5, 3.5, 4.5, 5.5, 6.5), team_disp=1.2) if sot else None,
        "form": {"home": th, "away": ta}, "h2h": S.h2h(matches, home, away), "players": {"home": players("home", lh), "away": players("away", la)},
        "low_data": known(home) < 15 or known(away) < 15,
        "trends": {"home": trends.soccer(th["last"], "home"), "away": trends.soccer(ta["last"], "away")},
        "reliability": bt["1x2"].get("grade"),
        "updated": datetime.now(timezone.utc).isoformat(timespec="minutes"),
    }


_ROWS_OF, _CODES_OF, _FDC = {}, {}, {}
def _fd_counts(team):
    """Ritmi di tiri/angoli di una squadra dal suo campionato football-data (anche serie B: SP2, D2, F2, E2),
    per chi non è nei campionati del sito (es. squadre di Segunda in Copa del Rey). Come _team_counts in build_soccer."""
    if team in _FDC:
        return _FDC[team]
    out = {}
    codes = [c for c in _CODES_OF.get(team, ()) if _ROWS_OF.get(c)]
    if codes:   # il campionato dove ha giocato più di recente
        code = max(codes, key=lambda c: max((m["date"] for m in _ROWS_OF[c] if team in (m["home"], m["away"])), default=""))
        rows = _ROWS_OF[code]
        for name, kh, ka in (("shots", "hs", "as"), ("sot", "hst", "ast"), ("corners", "hc", "ac")):
            lh, la = S.league_avg(rows, kh, ka)
            f, a = S.count_rates(rows, config.today(), team, name + "_f", name + "_a")
            if lh is not None and f is not None:
                out[name] = [f, a, lh, la]
    _FDC[team] = out
    return out


_PB = None
def _player_base():
    global _PB
    if _PB is None:
        _PB = store.load(PLAYER_BASE, {}) or {}
    return _PB


def _index_entry(d):
    mk = d["markets"]
    return {"id": d["id"], "sport": "soccer", "league": d["league"], "league_name": d["league_name"],
            "date": d["date"], "home": d["home"]["name"], "away": d["away"]["name"],
            "home_short": d["home"].get("abbr") or d["home"]["short"], "away_short": d["away"].get("abbr") or d["away"]["short"],
            "home_color": d["home"].get("color"), "away_color": d["away"].get("color"), "home_alt": d["home"].get("alt"), "away_alt": d["away"].get("alt"),
            "home_logo": d["home"].get("logo"), "away_logo": d["away"].get("logo"),
            "main": mk["1x2"], "main_labels": ["1", "X", "2"], "book": (d.get("book") or {}).get("1x2"),
            "extra": {"Over 2,5": mk["ou"]["2.5"], "Goal": mk["btts"]}, "xg": mk["xg"],
            **({"cnt": S.count_lines(d)} if S.count_lines(d) else {})}


def _upcoming(events, today, days):
    now = datetime.now(timezone.utc)
    return [e for e in events if e["state"] in ("pre", "in")     # anche quelle in corso
            and datetime.fromisoformat(e["date"].replace("Z", "+00:00")) >= now - timedelta(hours=4)
            and date.fromisoformat(e["date"][:10]) <= today + timedelta(days=days)]


def build_men(today: date):
    status, index, reliability = {}, [], {}
    y = config.soccer_season_start_year(today)
    # coefficienti UEFA aggiornati ogni settimana dal sito UEFA (quelli scritti sopra restano di riserva)
    try:
        from .sources import uefa
        UEFA_COEF.update(uefa.coefficients(today, status))
    except Exception as ex:
        status["coefficienti_uefa"] = f"errore: {type(ex).__name__}"
    # 1) campionati europei
    pool, codes_of, rows_of = [], {}, {}
    codes = [lg["fd"] for lg in SOCCER_LEAGUES.values() if lg.get("kind") == "fd"] + list(EURO_LINK_FD)
    for code in codes:
        st = {}
        rows = _fd_history(code, y, st)
        rows_of[code] = rows
        pool += rows
        for r in rows:
            for t in (r["home"], r["away"]):
                codes_of.setdefault(t, set()).add(code)
        if not rows:
            status.setdefault("campionati_mancanti", []).append(code)
    _ROWS_OF.clear(); _ROWS_OF.update(rows_of); _CODES_OF.clear(); _CODES_OF.update(codes_of); _FDC.clear()
    since = date(y - 3, 1, 1).isoformat()
    for country, lname in EURO_LINK_FDNEW:
        path = CACHE / "cups" / f"link_{country}.json"
        rows = footballdata.new_league(country, lname, since)
        if rows:
            store.save(path, rows)
        else:
            rows = store.load(path, [])
            status.setdefault("campionati_mancanti", []).append(country)
        pool += rows
        for r in rows:
            for t in (r["home"], r["away"]):
                codes_of.setdefault(t, set()).add(country)
    matcher = Matcher([m["home"] for m in pool] + [m["away"] for m in pool], min_score=0.86)
    # Controllo del campionato: una squadra dei nostri campionati ha l'id ESPN nella base giocatori.
    # Senza questo «Inter D'Escaldes» (Andorra) veniva presa per l'Inter.
    main_codes = {lg["fd"] for lg in SOCCER_LEAGUES.values() if lg.get("kind") == "fd"}
    by_code = {}

    def code_matcher(code):
        if code not in by_code:
            by_code[code] = Matcher([t for t, cs in codes_of.items() if code in cs], min_score=0.72)
        return by_code[code]
    # 2) partite di coppa delle ultime due stagioni
    cup_events = {}
    for key, cup in CUPS.items():
        start = date(y, 7, 1) if cup.get("domestic") and not cup.get("bracket") else date(y - 1, 6, 20)
        cup_events[key] = _cup_events(cup["espn"], start, today + timedelta(days=config.DAYS_AHEAD["cups"]), today, status,
                                      any_day=bool(cup.get("domestic")))
    unmatched = set()

    dom_map = {}      # squadre delle coppe nazionali già riconosciute (id ESPN → nome nello storico)

    def nm(team):
        if str(team.get("id") or "") in dom_map:
            return dom_map[str(team["id"])]
        lk = (_player_base().get(str(team.get("id") or "")) or {}).get("league")
        code = (SOCCER_LEAGUES.get(lk) or {}).get("fd") if (SOCCER_LEAGUES.get(lk) or {}).get("kind") == "fd" else None
        if code:
            m = code_matcher(code).match(team["name"]) or matcher.match(team["name"])
        else:
            m = matcher.match(team["name"])
            cs = codes_of.get(m, set()) if m else set()
            if m and cs and cs <= main_codes and norm(m) != norm(team["name"]):
                x = f"{team['name']} ≠ {m}"
                if x not in status.setdefault("abbinamenti_scartati", []):
                    status["abbinamenti_scartati"].append(x)
                m = None
        if not m:
            unmatched.add(team["name"])
        return m or team["name"]
    pool_teams = {t for m in pool for t in (m["home"], m["away"])}

    def known_pair(key, e):
        """Coppe nazionali: solo partite tra squadre dei nostri campionati di quella nazione (prima e seconda serie;
        le altre non hanno storico)."""
        if not CUPS[key].get("domestic"):
            return True
        got = [_quiet_match(key, t) for t in (e["home"], e["away"])]
        if not all(g in pool_teams for g in got):
            return False
        for t, g in zip((e["home"], e["away"]), got):
            dom_map[str(t.get("id") or "")] = g
        return True

    def _quiet_match(key, team):
        lk = (_player_base().get(str(team.get("id") or "")) or {}).get("league")
        lg = SOCCER_LEAGUES.get(lk) or {}
        if lg.get("kind") == "fd":
            return code_matcher(lg["fd"]).match(team["name"])
        for code in DOM_CODES.get(CUPS[key]["espn"].split(".")[0], []):   # stessa nazione, anche la serie B
            if code in rows_of:
                got = code_matcher(code).match(team["name"])
                if got in pool_teams:
                    return got
        return None
    cup_matches = []
    for key, evs in cup_events.items():
        for e in evs:
            if e["completed"] and e["home"]["score"] is not None and e["away"]["score"] is not None and known_pair(key, e):
                cup_matches.append(_as_match(e, nm(e["home"]), nm(e["away"]), key))
    matches = sorted(pool + cup_matches, key=lambda m: m["date"])
    status["partite_modello"] = f"{len(pool)} di campionato, {len(cup_matches)} di coppa"
    # Squadre senza storico di campionato (Andorra, Malta, Kosovo...): partono sotto la media,
    # al livello scelto provando sulle partite di coppa già giocate (cache settimanale).
    league_teams = {t for m in pool for t in (m["home"], m["away"])}
    cup_only = {t for m in cup_matches for t in (m["home"], m["away"])} - league_teams
    euro = {k for k, c in CUPS.items() if not c.get("domestic")}
    is_cup = lambda m: m.get("comp") in euro      # prove e livello di partenza solo sulle coppe europee
    ids = {}
    for evs in cup_events.values():
        for e in evs:
            for side in ("home", "away"):
                t = e[side]
                if t["name"] in cup_only and t.get("id"):
                    ids[t["name"]] = t["id"]
    try:
        countries = team_countries(cup_events, ids, status)
    except Exception:
        log.exception("Nazioni"); countries = {}
    league_country = {t: CODE_COUNTRY[c] for t, cs in codes_of.items() for c in sorted(cs) if c in CODE_COUNTRY}
    scope, b = _prior_level(matches, cup_only, countries, league_country, date(y - 1, 9, 1).isoformat(), is_cup, today, status)
    prior = _levels(cup_only, countries, league_country, scope, b)
    ratings = S.fit(matches, today, prior=prior)
    if ratings is None:
        return [], {}, {**status, "errore": "storico insufficiente"}
    bt = S.backtest(matches, date(y - 1, 9, 1).isoformat(), is_test=is_cup, prior=prior)
    reliability["coppe"] = {"name": "Coppe europee", **bt}
    share = S.ht_share(pool)
    for key, cup in CUPS.items():
        n = 0
        for e in _upcoming(cup_events[key], today, config.DAYS_AHEAD["cups"]):
            if not known_pair(key, e):
                status.setdefault(f"senza_storico_{key}", []).append(f"{e['home']['name']} – {e['away']['name']}")
                continue
            d = _detail(key, cup["name"], e, nm(e["home"]), nm(e["away"]), matches, ratings, bt, share, "men")
            weather.attach([d], {e["id"]: e}, today)
            store.save(PUBLIC_DATA / "events" / f"{d['id']}.json", d)
            index.append(_index_entry(d))
            n += 1
        status[f"in_arrivo_{key}"] = n
        if cup.get("domestic") and not cup.get("bracket"):
            continue
        if cup.get("domestic"):
            try:              # niente fase a campionato: il tabellone dagli ottavi
                cup_bracket(key, cup, cup_events[key], ratings, nm, today, status, rows_of.get("I1", []))
            except Exception as ex:
                log.exception("Tabellone %s", key)
                status[f"tabellone_{key}"] = f"errore: {type(ex).__name__}"
            continue
        try:
            cup_page(key, cup, cup_events[key], ratings, nm, today, status)
        except Exception as ex:
            log.exception("Classifica %s", key)
            status[f"classifica_{key}"] = f"errore: {type(ex).__name__}"
    if unmatched:
        status["squadre_senza_campionato"] = sorted(unmatched)
    weather.save()
    return index, reliability, status


def build_women(today: date):
    status, index, reliability = {}, [], {}
    y = config.soccer_season_start_year(today)
    for key, cup in WOMEN_CUPS.items():
        evs = _cup_events(cup["espn"], date(y - 2, 7, 1), today + timedelta(days=config.DAYS_AHEAD["cups"]), today, status)
        matches = [_as_match(e, e["home"]["name"], e["away"]["name"], key) for e in evs
                   if e["completed"] and e["home"]["score"] is not None and e["away"]["score"] is not None]
        ratings = S.fit(matches, today)
        if ratings is None:
            status["errore"] = f"storico insufficiente ({len(matches)} partite)"
            continue
        bt = S.backtest(matches, date(y - 1, 9, 1).isoformat())
        reliability[key] = {"name": cup["name"], **bt}
        for e in _upcoming(evs, today, config.DAYS_AHEAD["cups"]):
            d = _detail(key, cup["name"], e, e["home"]["name"], e["away"]["name"], matches, ratings, bt, 0.45, "women")
            d["low_data"] = True
            store.save(PUBLIC_DATA / "events" / f"{d['id']}.json", d)
            index.append(_index_entry(d))
        status["partite_storico"] = len(matches)
    return index, reliability, status


def build(today: date):
    index, rel, status = [], {}, {}
    for name, fn in (("uomini", build_men), ("donne", build_women)):
        try:
            i, r, s = fn(today)
            index += i
            rel.update(r)
            status[name] = s
        except Exception as ex:
            log.exception("Coppe %s", name)
            status[name] = {"errore": f"{type(ex).__name__}: {ex}"}
    return index, rel, status


# ------------------------------------------------------------------ pagina della coppa: classifica, giornate, proiezione
LEAGUE_PHASE_MD = 8            # partite a testa nella fase a campionato (dal 2024-25)
SIMS = 10000


def cup_page(key: str, cup: dict, events: list[dict], ratings, nm, today: date, status: dict):
    """Scrive public/data/leagues/<coppa>.json: classifica della fase a campionato (ufficiale ESPN se c'è, altrimenti
    dai risultati), forma, giornate, numeri della competizione e una proiezione (ottavi diretti / playoff / fuori)
    simulando le partite che mancano col modello delle coppe."""
    import numpy as np
    from .build_soccer import rounds_of
    y = config.soccer_season_start_year(today)
    lp = [e for e in events if f"{y}-09-01" <= e["date"][:10] < f"{y + 1}-02-01"]
    if not lp:
        return 0
    teams, form = {}, {}
    for e in lp:
        for side in ("home", "away"):
            t = e[side]
            tid = str(t.get("id") or t["name"])
            if tid not in teams:
                teams[tid] = {"id": tid, "name": t["name"], "short": t.get("short") or t["name"], "abbr": t.get("abbr"),
                              "logo": t.get("logo"), "color": t.get("color"), "fd": nm(t),
                              "lk": (_player_base().get(tid) or {}).get("league"),
                              "p": 0, "w": 0, "d": 0, "l": 0, "gf": 0, "ga": 0, "pts": 0}
    done = [e for e in lp if e["completed"] and e["home"].get("score") is not None]
    for e in sorted(done, key=lambda e: e["date"]):
        h, a = str(e["home"].get("id") or e["home"]["name"]), str(e["away"].get("id") or e["away"]["name"])
        hg, ag = int(e["home"]["score"]), int(e["away"]["score"])
        for tid, gf, ga in ((h, hg, ag), (a, ag, hg)):
            T = teams[tid]
            T["p"] += 1; T["gf"] += gf; T["ga"] += ga
            res = "V" if gf > ga else ("N" if gf == ga else "P")
            T["w" if res == "V" else "d" if res == "N" else "l"] += 1
            T["pts"] += 3 if res == "V" else (1 if res == "N" else 0)
            form.setdefault(tid, []).insert(0, res)
    for T in teams.values():
        T["gd"] = T["gf"] - T["ga"]
        T["form"] = form.get(T["id"], [])[:5]
    table = sorted(teams.values(), key=lambda T: (-T["pts"], -T["gd"], -T["gf"], T["name"]))
    src = "risultati"
    try:   # classifica ufficiale (criteri di parità UEFA): stesse squadre, ordine e punti di ESPN
        groups = espn.group_standings("soccer", cup["espn"])
        rows = groups[0]["rows"] if len(groups) == 1 else []
        if len(rows) >= len(table) * 0.9:
            pos = {r["id"]: r for r in rows}
            for T in table:
                o = pos.get(T["id"])
                if o:
                    T.update({k: o[k] for k in ("pos", "p", "w", "d", "l", "gf", "ga", "gd", "pts")})
            table.sort(key=lambda T: T.get("pos") or 99)
            src = "ESPN"
    except Exception:
        log.exception("Classifica ufficiale %s", key)
    for i, T in enumerate(table, 1):
        T["pos"] = i
    # proiezione: partite che mancano (quelle già in calendario, le altre contro un avversario medio)
    left = [e for e in lp if not e["completed"]]
    n = len(table)
    ids = [T["id"] for T in table]
    ix = {t: i for i, t in enumerate(ids)}
    base_pts = np.array([T["pts"] for T in table], float)
    base_gd = np.array([T["gd"] for T in table], float)
    base_gf = np.array([T["gf"] for T in table], float)
    rng = np.random.default_rng(7)
    pts = np.repeat(base_pts[None, :], SIMS, 0); gd = np.repeat(base_gd[None, :], SIMS, 0); gf = np.repeat(base_gf[None, :], SIMS, 0)
    sched = {t: 0 for t in ids}

    def play(i, j, lh, la):
        g1, g2 = rng.poisson(lh, SIMS), rng.poisson(la, SIMS)
        for k, a, b in ((i, g1, g2), (j, g2, g1)):
            if k is None:
                continue
            pts[:, k] += np.where(a > b, 3, np.where(a == b, 1, 0)); gd[:, k] += a - b; gf[:, k] += a
    for e in left:
        h, a = str(e["home"].get("id") or e["home"]["name"]), str(e["away"].get("id") or e["away"]["name"])
        if h not in ix or a not in ix:
            continue
        lh, la = ratings.lambdas(teams[h]["fd"], teams[a]["fd"])
        play(ix[h], ix[a], lh, la)
        sched[h] += 1; sched[a] += 1
    avg = ratings.base
    for t in ids:      # partite non ancora in calendario: metà in casa e metà fuori contro una squadra media
        miss = LEAGUE_PHASE_MD - teams[t]["p"] - sched[t]
        for m in range(max(0, miss)):
            att, dfn = ratings._ad(teams[t]["fd"])
            if m % 2 == 0:
                play(ix[t], None, avg * ratings.home * att, avg * dfn)
            else:
                play(ix[t], None, avg * att, avg * ratings.home * dfn)
    proj = None
    if left or any(teams[t]["p"] < LEAGUE_PHASE_MD for t in ids):
        score = pts * 1e6 + gd * 1e3 + gf + rng.random(pts.shape)
        rank = (-score).argsort(1).argsort(1) + 1
        proj = True
        for i, T in enumerate(table):
            r = rank[:, i]
            T["sim"] = {"top8": round(float((r <= 8).mean()), 3), "po": round(float(((r > 8) & (r <= 24)).mean()), 3),
                        "out": round(float((r > 24).mean()), 3), "xpts": round(float(pts[:, i].mean()), 1)}
    # numeri della competizione
    tot = len(done)
    hg = [int(e["home"]["score"]) for e in done]; ag = [int(e["away"]["score"]) for e in done]
    stats = {}
    if tot:
        stats = {"matches": tot, "goals": round((sum(hg) + sum(ag)) / tot, 2), "home_w": round(sum(1 for x, y2 in zip(hg, ag) if x > y2) / tot, 3),
                 "draw": round(sum(1 for x, y2 in zip(hg, ag) if x == y2) / tot, 3), "over25": round(sum(1 for x, y2 in zip(hg, ag) if x + y2 > 2) / tot, 3),
                 "btts": round(sum(1 for x, y2 in zip(hg, ag) if x and y2) / tot, 3)}
        best = lambda f, rev=True: sorted(table, key=f, reverse=rev)[:3]
        stats["attack"] = [[T["short"], T["gf"]] for T in best(lambda T: T["gf"])]
        stats["defense"] = [[T["short"], T["ga"]] for T in best(lambda T: T["ga"], False) if T["p"]]
        stats["unbeaten"] = [T["short"] for T in table if T["p"] and not T["l"]][:6]
    for T in table:
        T.pop("fd", None)
    store.save(PUBLIC_DATA / "leagues" / f"{key}.json", {
        "key": key, "name": cup["name"], "sport": "soccer", "cup": True, "src": src, "proj": bool(proj),
        "updated": datetime.now(timezone.utc).isoformat(timespec="minutes"), "table": table, "teams": {},
        "rounds": rounds_of(lp, date(y, 9, 1)), "stats": stats})
    status[f"classifica_{key}"] = f"{len(table)} squadre ({src})"
    return len(table)


# ------------------------------------------------------------------ tabellone della Coppa Italia

# posizione delle teste di serie nel tabellone dagli ottavi (regola verificata sul 2025/26: quarti 1-8, 4-5, 2-7, 3-6;
# semifinali (1/8)-(4/5) e (2/7)-(3/6))
SEED_ORDER = [1, 8, 4, 5, 2, 7, 3, 6]
ROUND_NAMES = ["Ottavi", "Quarti", "Semifinali", "Finale"]
BRACKET_SIMS = 20000


def _team_card(t):
    return {"id": str(t.get("id") or ""), "name": t["name"], "short": t.get("short") or t["name"], "abbr": t.get("abbr"),
            "logo": t.get("logo"), "color": t.get("color")}


def _winner(e, later_ids):
    """Chi passa in una partita secca: dal punteggio, dai rigori (ESPN), o da chi compare nel turno dopo."""
    if not e["completed"]:
        return None
    h, a = e["home"], e["away"]
    if h.get("winner") is True:
        return "home"
    if a.get("winner") is True:
        return "away"
    if h.get("score") is not None and a.get("score") is not None and h["score"] != a["score"]:
        return "home" if h["score"] > a["score"] else "away"
    if h.get("pen") is not None and a.get("pen") is not None and h["pen"] != a["pen"]:
        return "home" if h["pen"] > a["pen"] else "away"
    if str(h.get("id")) in later_ids:
        return "home"
    if str(a.get("id")) in later_ids:
        return "away"
    return None


def _prev_table(rows, y):
    """Classifica finale della stagione scorsa (nomi football-data): [nome] dal primo all'ultimo."""
    tab = {}
    for m in rows:
        if not (f"{y - 1}-07-01" <= m["date"] < f"{y}-07-01"):
            continue
        for t, gf, ga in ((m["home"], m["hg"], m["ag"]), (m["away"], m["ag"], m["hg"])):
            r = tab.setdefault(t, [0, 0, 0])
            r[0] += 3 if gf > ga else 1 if gf == ga else 0
            r[1] += gf - ga
            r[2] += gf
    return sorted(tab, key=lambda t: tab[t], reverse=True)


def cup_bracket(key, cup, events, ratings, nm, today, status, league_rows):
    """Tabellone dagli ottavi alla finale (leagues/<coppa>.json con `bracket`): partite, risultati, chi passa e
    la probabilità di passare il turno e di vincere la coppa, simulando col modello le partite che mancano
    (partita secca fino ai quarti con i rigori al 50%, semifinali andata e ritorno, finale in campo neutro)."""
    import numpy as np
    y = config.soccer_season_start_year(today)
    season = [e for e in events if e["date"][:10] >= f"{y}-07-01"]
    prev = [e for e in events if f"{y - 1}-07-01" <= e["date"][:10] < f"{y}-07-01"]
    if not season:
        return
    # turni: gruppi ESPN (season_type) in ordine di data; gli ottavi sono il primo turno da novembre
    groups = {}
    for e in season:
        groups.setdefault(e.get("season_type"), []).append(e)
    rounds = sorted(groups.values(), key=lambda g: min(x["date"] for x in g))
    start = next((i for i, g in enumerate(rounds) if min(x["date"] for x in g)[:10] >= f"{y}-11-01"), None)
    if start is None:
        return
    r16, later = rounds[start], rounds[start + 1:start + 4]
    prev_r16 = rounds[start - 1] if start > 0 else []
    # teste di serie: vincitrice della coppa scorsa, poi la classifica della Serie A scorsa
    pf = sorted(prev, key=lambda e: e["date"])[-1:] if prev else []
    champ = None
    if pf:
        w = _winner(pf[0], set())
        champ = nm(pf[0][w]) if w else None
    table = _prev_table(league_rows, y)
    rank = ([champ] if champ else []) + [t for t in table if t != champ]
    homes = {nm(e["home"]): e["home"] for e in r16}
    seeds = [t for t in rank if t in homes] + [t for t in rank if t not in homes]
    seeds = seeds[:8] if all(h in rank[:9] for h in homes) else None
    if not seeds or len(seeds) < 8:
        status[f"tabellone_{key}"] = "teste di serie non riconosciute"
        return
    seed_no = {t: rank.index(t) + 1 for t in seeds}
    seeds = sorted(seeds, key=lambda t: seed_no[t])
    cards = {}
    for e in sorted(events, key=lambda e: e["date"], reverse=True):   # anche la stagione scorsa: chi entra agli ottavi
        for s in ("home", "away"):                                      # e non ha ancora giocato
            cards.setdefault(nm(e[s]), _team_card(e[s]))
    # vincitrici del turno prima ancora senza ottavo (l'avversaria delle teste di serie che non hanno giocato)
    later_names = {nm(e[s]) for g in [r16] + later for e in g for s in ("home", "away")}
    later_ids = {str(e[s].get("id")) for g in [r16] + later for e in g for s in ("home", "away")}
    pending = []
    for e in prev_r16:
        w = _winner(e, later_ids)
        cands = [nm(e[w])] if w else ([nm(e["home"]), nm(e["away"])] if e["completed"] else [])
        pending += [c for c in cands if c not in later_names]
    pending = sorted(set(pending))
    # partite secche: probabilità 1-X-2 dal modello (Poisson), rigori al 50%
    G = np.arange(11)
    fact = np.array([float(np.prod(np.arange(1, k + 1))) for k in G])
    pmf = lambda lam: np.exp(-lam) * lam ** G / fact
    rng = np.random.default_rng(7)
    lam = lambda h, a: ratings.lambdas(h, a)

    def play(h, a, n, neutral=False):
        if neutral:
            l1, l2 = lam(h, a); m1, m2 = lam(a, h)
            lh, la = (l1 + m2) / 2, (l2 + m1) / 2
        else:
            lh, la = lam(h, a)
        return rng.poisson(lh, n), rng.poisson(la, n)
    # ottavi in ordine di tabellone
    ties = []
    for s in SEED_ORDER:
        t = seeds[s - 1]
        ev = next((e for e in r16 if nm(e["home"]) == t or nm(e["away"]) == t), None)
        opp = None
        if ev:
            opp = nm(ev["away"]) if nm(ev["home"]) == t else nm(ev["home"])
        ties.append({"seed": s, "a": t, "b": opp, "events": [ev] if ev else []})
    n = BRACKET_SIMS
    # simulazione: ogni turno produce, per ogni simulazione, l'indice della squadra che passa
    names = sorted(set(seeds) | set(pending) | {t["b"] for t in ties if t["b"]})
    ix = {t: i for i, t in enumerate(names)}
    open_slots = [i for i, t in enumerate(ties) if not t["b"]]
    opp_draw = np.full((len(ties), n), -1)
    if open_slots:
        pool_p = [ix[p] for p in pending] or [None]
        for k in range(n):
            pick = rng.permutation(len(pool_p))
            for j, slot in enumerate(open_slots):
                opp_draw[slot, k] = pool_p[pick[j % len(pool_p)]] if pool_p[0] is not None else -1
    out_rounds = []

    def single(ti, home_i, away_i, ev, n):
        """home_i/away_i: array di indici squadra per simulazione. Ritorna l'indice di chi passa."""
        if ev and ev["completed"]:
            w = _winner(ev, later_ids)
            if w:
                return np.full(n, ix[nm(ev[w])])
        win = np.empty(n, dtype=int)
        pairs = {}
        for k in range(n):
            pairs.setdefault((home_i[k], away_i[k]), []).append(k)
        for (h, a), ks in pairs.items():
            ks = np.array(ks)
            if a < 0:
                win[ks] = h; continue
            gh, ga = play(names[h], names[a], len(ks))
            pen = rng.random(len(ks)) < 0.5
            win[ks] = np.where(gh > ga, h, np.where(gh < ga, a, np.where(pen, h, a)))
        return win
    # ottavi
    cur = []
    tie_out = []
    for i, t in enumerate(ties):
        a_i = np.full(n, ix[t["a"]])
        b_i = np.full(n, ix[t["b"]]) if t["b"] else opp_draw[i]
        ev = t["events"][0] if t["events"] else None
        if ev and nm(ev["home"]) != t["a"]:
            w = single(i, b_i, a_i, ev, n)
        else:
            w = single(i, a_i, b_i, ev, n)
        cur.append(w)
        tie_out.append((t, w))
    out_rounds.append(tie_out)
    # quarti, semifinali (andata e ritorno), finale
    slot_seed = [min(SEED_ORDER[2 * i], SEED_ORDER[2 * i + 1]) for i in range(4)]
    for r in range(3):
        evs = later[r] if r < len(later) else []
        nxt, tie_out = [], []
        for i in range(0, len(cur), 2):
            wa, wb = cur[i], cur[i + 1]
            # chi gioca in casa: la squadra dal lato della testa di serie migliore (quarti), ritorno in casa sua (semifinali)
            ta = {names[x] for x in np.unique(wa)}
            tb = {names[x] for x in np.unique(wb)}
            mine = [e for e in evs if {nm(e["home"]), nm(e["away"])} <= (ta | tb) and ({nm(e["home"]), nm(e["away"])} & ta) and ({nm(e["home"]), nm(e["away"])} & tb)]
            mine.sort(key=lambda e: e["date"])
            if r == 0:          # quarti, partita secca
                ev = mine[0] if mine else None
                if ev and nm(ev["home"]) in tb:
                    w = single(None, wb, wa, ev, n)
                else:
                    w = single(None, wa, wb, ev, n)
            elif r == 1:        # semifinali: andata in casa della peggiore, ritorno della migliore
                legs = mine[:2]
                done = [e for e in legs if e["completed"]]
                if len(done) == 2:
                    gA = sum((e["home"]["score"] if nm(e["home"]) in ta else e["away"]["score"]) for e in done)
                    gB = sum((e["away"]["score"] if nm(e["home"]) in ta else e["home"]["score"]) for e in done)
                    w2 = _winner(done[1], later_ids)
                    if gA != gB:
                        w = wa if gA > gB else wb
                    elif w2:
                        w = wa if nm(done[1][w2]) in ta else wb
                    else:
                        w = np.where(rng.random(n) < .5, wa, wb)
                else:
                    gA = np.zeros(n); gB = np.zeros(n)
                    for e in done:
                        a_home = nm(e["home"]) in ta
                        gA += e["home"]["score"] if a_home else e["away"]["score"]
                        gB += e["away"]["score"] if a_home else e["home"]["score"]
                    w = np.empty(n, dtype=int)
                    pairs = {}
                    for k in range(n):
                        pairs.setdefault((wa[k], wb[k]), []).append(k)
                    for (ha, hb), ks in pairs.items():
                        ks = np.array(ks)
                        tot_a, tot_b = gA[ks].copy(), gB[ks].copy()
                        for leg in range(len(done), 2):
                            # andata in casa di B, ritorno in casa di A (lato della testa di serie migliore)
                            if leg == 0:
                                gb_, ga_ = play(names[hb], names[ha], len(ks))
                            else:
                                ga_, gb_ = play(names[ha], names[hb], len(ks))
                            tot_a += ga_; tot_b += gb_
                        pen = rng.random(len(ks)) < .5
                        w[ks] = np.where(tot_a > tot_b, ha, np.where(tot_a < tot_b, hb, np.where(pen, ha, hb)))
                ev = None
            else:               # finale in campo neutro
                ev = mine[0] if mine else None
                if ev and ev["completed"]:
                    w = single(None, wa, wb, ev, n)
                else:
                    w = np.empty(n, dtype=int)
                    pairs = {}
                    for k in range(n):
                        pairs.setdefault((wa[k], wb[k]), []).append(k)
                    for (ha, hb), ks in pairs.items():
                        ks = np.array(ks)
                        g1, g2 = play(names[ha], names[hb], len(ks), neutral=True)
                        pen = rng.random(len(ks)) < .5
                        w[ks] = np.where(g1 > g2, ha, np.where(g1 < g2, hb, np.where(pen, ha, hb)))
            nxt.append(w)
            tie_out.append(({"events": mine, "from": (i, i + 1)}, w))
        out_rounds.append(tie_out)
        cur = nxt
    champ_w = cur[0]

    def ev_json(e):
        return {"id": e["id"], "date": e["date"], "home": tid(nm(e["home"])), "away": tid(nm(e["away"])),
                "hs": e["home"].get("score") if e["state"] != "pre" else None, "as": e["away"].get("score") if e["state"] != "pre" else None,
                "hp": e["home"].get("pen"), "ap": e["away"].get("pen"), "state": e["state"], "done": e["completed"],
                "eid": f"calcio-{key}-{e['id']}"}

    # nel file le squadre sono indicate con l'id ESPN (i nomi vengono tradotti in italiano dopo, le chiavi no)
    tid = lambda t: (cards.get(t) or {}).get("id") or t

    def dist(w):
        u, c = np.unique(w, return_counts=True)
        return sorted([[tid(names[i]), round(float(k) / n, 3)] for i, k in zip(u, c)], key=lambda x: -x[1])
    rounds_json = []
    prev_w = None
    for r, tie_out in enumerate(out_rounds):
        rj = {"name": ROUND_NAMES[r], "ties": []}
        for j, (t, w) in enumerate(tie_out):
            if r == 0:
                teams_in = [tid(t["a"])] + ([tid(t["b"])] if t["b"] else [])
                tj = {"seed": t["seed"], "teams": teams_in, "cands": [] if t["b"] else [tid(p) for p in pending]}
            else:
                a, b = prev_w[2 * j], prev_w[2 * j + 1]
                da, db = dist(a), dist(b)
                tj = {"teams": [x[0][0] for x in (da, db) if len(x) == 1], "side": [da[:4], db[:4]]}
            tj["events"] = [ev_json(e) for e in t["events"] if e]
            tj["next"] = dist(w)[:4]
            rj["ties"].append(tj)
        rounds_json.append(rj)
        prev_w = [w for _, w in tie_out]
    used = {x for x in names}
    out = {"key": key, "name": cup["name"], "sport": "soccer", "cup": True, "knockout": True, "season": f"{y}/{str(y + 1)[2:]}",
           "teams": {tid(t): cards[t] for t in used if t in cards},
           "seeds": [[seed_no[t], tid(t)] for t in seeds],
           "bracket": rounds_json, "win": dist(champ_w),
           "updated": datetime.now(timezone.utc).isoformat(timespec="minutes")}
    store.save(PUBLIC_DATA / "leagues" / f"{key}.json", out)
    status[f"tabellone_{key}"] = f"{len(r16)} ottavi in calendario, {len(pending)} avversarie da definire"
