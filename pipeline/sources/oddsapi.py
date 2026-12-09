"""Quote dei punti dei giocatori NBA da The Odds API (piano gratuito: 500 crediti al mese, chiave gratuita via email).
Si attiva solo se c'è il segreto ODDS_API_KEY su GitHub. Costo: 1 credito per partita (mercato player_points, una
regione), al massimo una volta al giorno per partita e solo nelle ultime ore prima della palla a due: ~8-10 partite
al giorno ≈ 250-300 crediti al mese. Sotto RESERVE crediti rimasti si ferma da solo fino al mese dopo.
Solo confronto: mai dentro il modello."""
import os
from datetime import datetime, timedelta, timezone

from .. import http, store
from ..config import CACHE

BASE = "https://api.the-odds-api.com/v4/sports/basketball_nba"
PATH = CACHE / "nba" / "oddsapi.json"
RESERVE = 40
WINDOW_H = 6          # si chiedono le quote solo per le partite che iniziano entro 6 ore


def _norm(s: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return " ".join(w for w in s.replace(".", " ").replace("-", " ").split() if w not in ("jr", "sr", "ii", "iii"))


def player_points(games: list[dict], status: dict) -> dict:
    """{id partita ESPN: {nome normalizzato: {linea (es. 24.5): p Over senza margine}}} per le partite vicine."""
    key = os.environ.get("ODDS_API_KEY")
    cache = store.load(PATH, {"events": {}, "odds": {}})
    if not key:
        status["quote_giocatori"] = "spente (manca il segreto ODDS_API_KEY)"
        return cache.get("odds", {})
    now = datetime.now(timezone.utc)
    if (cache.get("left") or 999) < RESERVE and cache.get("month") == now.strftime("%Y-%m"):
        status["quote_giocatori"] = f"ferme: restano {cache.get('left')} crediti questo mese"
        return cache.get("odds", {})
    near = [g for g in games if timedelta(0) < datetime.fromisoformat(g["date"].replace("Z", "+00:00")) - now < timedelta(hours=WINDOW_H)]
    todo = [g for g in near if cache["odds"].get(g["id"], {}).get("_day") != now.strftime("%Y-%m-%d")]
    if not todo:
        status["quote_giocatori"] = f"nessuna partita nelle prossime {WINDOW_H} ore da chiedere"
        return cache.get("odds", {})
    # elenco degli eventi (gratis): per abbinare le partite ESPN agli id di The Odds API
    r = http.get(f"{BASE}/events", {"apiKey": key}, tries=2)
    evs = r.json() if r is not None and r.ok else []
    used = 0
    for g in todo:
        ev = next((e for e in evs if _norm(e.get("home_team")) == _norm(g.get("home_name")) and
                   abs((datetime.fromisoformat(e["commence_time"].replace("Z", "+00:00")) -
                        datetime.fromisoformat(g["date"].replace("Z", "+00:00"))).total_seconds()) < 6 * 3600), None)
        if not ev:
            continue
        r = http.get(f"{BASE}/events/{ev['id']}/odds", {"apiKey": key, "regions": "eu", "markets": "player_points",
                                                         "oddsFormat": "decimal"}, tries=1)
        if r is None or not r.ok:
            continue
        used += 1
        left = r.headers.get("x-requests-remaining")
        if left is not None:
            cache["left"], cache["month"] = int(float(left)), now.strftime("%Y-%m")
        lines = {}
        for bm in r.json().get("bookmakers", []):
            for mk in bm.get("markets", []):
                byp = {}
                for o in mk.get("outcomes", []):
                    byp.setdefault((_norm(o.get("description")), o.get("point")), {})[o.get("name")] = o.get("price")
                for (pl, pt), pr in byp.items():
                    if pt is None or not pr.get("Over") or not pr.get("Under"):
                        continue
                    io, iu = 1 / pr["Over"], 1 / pr["Under"]
                    lines.setdefault(pl, {}).setdefault(str(pt), []).append(io / (io + iu))   # senza margine
        cache["odds"][g["id"]] = {"_day": now.strftime("%Y-%m-%d"),
                                  **{pl: {pt: round(sum(v) / len(v), 3) for pt, v in d.items()} for pl, d in lines.items()}}
        if (cache.get("left") or 999) < RESERVE:
            break
    # tiene solo le partite degli ultimi giorni
    keep = {g["id"] for g in games}
    cache["odds"] = {k: v for k, v in cache["odds"].items() if k in keep}
    store.save(PATH, cache)
    status["quote_giocatori"] = f"{used} partite chieste, restano {cache.get('left', '?')} crediti"
    return cache["odds"]
