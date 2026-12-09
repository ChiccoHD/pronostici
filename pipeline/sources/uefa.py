"""Coefficienti UEFA per nazione (API pubblica del sito UEFA, gratuita e senza chiave; formato verificato con
Verifica fonti modo uefa, dicembre 2026). Una richiesta a settimana, risultato in data/cache/cups/uefa_coef.json:
così i livelli di partenza delle squadre senza campionato nelle coppe non vanno più aggiornati a mano."""
from datetime import date

from .. import http, store
from ..config import CACHE

URL = "https://comp.uefa.com/v2/coefficients"
PATH = CACHE / "cups" / "uefa_coef.json"
# codici UEFA → nomi usati in build_cups.UEFA_COEF
CODE_NAME = {"TUR": "Turkey", "IRL": "Ireland", "BIH": "Bosnia", "CZE": "Czechia", "NIR": "Northern Ireland",
             "FRO": "Faroe Islands", "MKD": "North Macedonia", "RUS": "Russia"}


def coefficients(today: date, status: dict) -> dict:
    cache = store.load(PATH, {})
    week = list(today.isocalendar()[:2])
    if cache.get("week") == week and cache.get("coef"):
        return cache["coef"]
    season_end = today.year + 1 if today.month >= 7 else today.year
    try:
        js = http.get_json(URL, {"coefficientRange": "OVERALL", "coefficientType": "MEN_ASSOCIATION", "language": "EN",
                                 "page": 1, "pagesize": 100, "seasonYear": season_end}, tries=2) or {}
        coef = {}
        for m in (js.get("data") or {}).get("members") or []:
            mem, rk = m.get("member") or {}, m.get("overallRanking") or {}
            name = CODE_NAME.get(mem.get("countryCode")) or mem.get("countryName")
            val = rk.get("totalValue") or rk.get("totalPoints")
            if name and isinstance(val, (int, float)) and val > 0:
                coef[name] = round(float(val), 2)
        if len(coef) >= 30:
            store.save(PATH, {"week": week, "season": season_end, "coef": coef})
            status["coefficienti_uefa"] = f"{len(coef)} nazioni (stagione {season_end})"
            return coef
        status["coefficienti_uefa"] = "risposta incompleta: uso quelli salvati"
    except Exception as ex:
        status["coefficienti_uefa"] = f"sito UEFA non raggiunto ({type(ex).__name__}): uso quelli salvati"
    return cache.get("coef") or {}
