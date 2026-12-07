"""Taratura con l'archivio: se nelle partite già concluse il modello è stato troppo sicuro (o troppo prudente)
sul risultato principale, le percentuali dei prossimi incontri vengono ammorbidite (o rese più nette) per sport.

Metodo: "temperatura" sulla probabilità dell'esito principale (1X2 nel calcio, vincente in NBA e tennis),
scelta per minimizzare l'errore (log loss) sull'archivio e poi avvicinata a 1 in proporzione a quante partite ci sono
(con poche partite cambia pochissimo; serve almeno MIN_N per iniziare). Le quote dei bookmaker non entrano.
Si applica solo alle partite non ancora iniziate, una volta sola (campo "cal").

Dicembre 2026: anche le giocate sì/no (Over 2,5 e Goal nel calcio, totale punti NBA, totale game nel tennis), con una
correzione logistica p' = σ(a + b·logit p): `a` sposta (il modello vede troppi o troppo pochi Over), `b` < 1 ammorbidisce
(troppo sicuro). Si applica solo se, tarata sulle prime 60% delle partite dell'archivio, migliora le ultime 40%
(prova fuori campione): altrimenti resta com'è. Il modello originale si conserva in "raw" (indice) perché l'archivio
deve imparare sempre dal modello grezzo, non da quello già corretto."""
import json
import logging
import math
from datetime import datetime, timezone

from . import store
from .config import PUBLIC_DATA

log = logging.getLogger("taratura")
PATH = PUBLIC_DATA / "calibration.json"
MIN_N = 60          # partite chiuse minime per sport
PRIOR_N = 300       # quante partite "valgono" la fiducia iniziale nel modello
GRID = [0.70 + 0.02 * i for i in range(36)]   # 0,70 … 1,40


def _outcome(row: dict) -> int | None:
    rr = row.get("r") or []
    if len(rr) < 2 or rr[0] is None or rr[1] is None:
        return None
    h, a = rr[0], rr[1]
    if row["s"] == "soccer":
        return 0 if h > a else 1 if h == a else 2
    if row["s"] == "tennis" and len(rr) > 2 and rr[2] in (0, 1):
        return rr[2]
    if h == a:
        return None
    return 0 if h > a else 1


def _temper(p: list[float], t: float) -> list[float]:
    q = [max(x, 1e-6) ** (1 / t) for x in p]
    s = sum(q)
    return [x / s for x in q]


def _ll(pairs, t):
    return sum(-math.log(max(_temper(p, t)[y], 1e-9)) for p, y in pairs) / len(pairs)


def fit(rows: list[dict]) -> dict:
    out = {}
    for sport in ("soccer", "nba", "tennis"):
        pairs = []
        for row in rows:
            if row.get("s") != sport or not row.get("p"):
                continue
            y = _outcome(row)
            if y is not None and y < len(row["p"]):
                pairs.append((row["p"], y))
        n = len(pairs)
        if n < MIN_N:
            out[sport] = {"n": n, "t": 1.0, "nota": f"servono almeno {MIN_N} partite concluse"}
            continue
        best = min(GRID, key=lambda t: _ll(pairs, t))
        t_eff = 1 + (best - 1) * n / (n + PRIOR_N)
        out[sport] = {"n": n, "t_fit": round(best, 2), "t": round(t_eff, 3),
                      "logloss": round(_ll(pairs, 1.0), 4), "logloss_tarata": round(_ll(pairs, t_eff), 4)}
    return out


# ------------------------------------------------------------------ giocate sì/no

LG = lambda p: math.log(p / (1 - p))
SG = lambda z: 1 / (1 + math.exp(-z))
BIN_GRID = [(a / 20, b / 20) for a in range(-24, 25) for b in range(8, 31)]   # a −1,2…1,2; b 0,4…1,5
BIN_PRIOR_N = 300
BIN_TEST = 0.4


def _bin_pairs(rows, fam):
    out = []
    for x in sorted(rows, key=lambda r: r.get("d", "")):
        rr = x.get("r") or []
        if len(rr) < 2 or rr[0] is None or rr[1] is None:
            continue
        h, a = rr[0], rr[1]
        if fam == "soccer_ou" and x.get("s") == "soccer" and x.get("o") is not None:
            out.append((x["o"], h + a > 2.5))
        elif fam == "soccer_btts" and x.get("s") == "soccer" and x.get("g") is not None:
            out.append((x["g"], h > 0 and a > 0))
        elif fam == "nba_total" and x.get("s") == "nba" and x.get("t") and h + a != x["t"][0]:
            out.append((x["t"][1], h + a > x["t"][0]))
        elif fam == "tennis_games" and x.get("s") == "tennis" and x.get("t") and x.get("tg") is not None:
            out.append((x["t"][1], x["tg"] > x["t"][0]))
    return out


def _bin_ll(pairs, a, b):
    s = 0.0
    for p, y in pairs:
        q = SG(a + b * LG(min(max(p, 1e-4), 1 - 1e-4)))
        s += -math.log(max(1e-9, q if y else 1 - q))
    return s / len(pairs)


def _bin_fit(pairs):
    best = min(BIN_GRID, key=lambda ab: _bin_ll(pairs, *ab))
    w = len(pairs) / (len(pairs) + BIN_PRIOR_N)
    return best[0] * w, 1 + (best[1] - 1) * w


def fit_binary(rows):
    out = {}
    for fam in BIN_FAMS:
        pairs = _bin_pairs(rows, fam)
        n = len(pairs)
        if n < MIN_N:
            out[fam] = {"n": n, "a": 0.0, "b": 1.0, "nota": f"servono almeno {MIN_N} partite concluse"}
            continue
        cut = int(n * (1 - BIN_TEST))
        a_tr, b_tr = _bin_fit(pairs[:cut])
        te = pairs[cut:]
        before, after = _bin_ll(te, 0, 1), _bin_ll(te, a_tr, b_tr)
        a, b = _bin_fit(pairs)
        ok = after < before - 0.0005
        out[fam] = {"n": n, "a": round(a if ok else 0.0, 3), "b": round(b if ok else 1.0, 3),
                    "prova": {"partite": len(te), "prima": round(before, 4), "dopo": round(after, 4)},
                    "pred": round(sum(p for p, _ in pairs) / n, 3), "uscite": round(sum(y for _, y in pairs) / n, 3),
                    **({} if ok else {"nota": "la correzione non migliora le partite più recenti: non applicata"})}
    return out


BIN_FAMS = ("soccer_ou", "soccer_btts", "nba_total", "tennis_games")


def _bin_apply(p, c):
    return round(SG(c["a"] + c["b"] * LG(min(max(p, 1e-4), 1 - 1e-4))), 3)


def _apply_binary(e, d, cal_b):
    """Corregge nel file della partita e nell'indice le giocate sì/no della famiglia giusta. True se ha cambiato."""
    mk = d.get("markets") or {}
    x = e.get("extra") or {}
    done = False
    def fam_ok(f):
        c = cal_b.get(f) or {}
        return c if (abs(c.get("a", 0)) > 0.01 or abs(c.get("b", 1) - 1) > 0.01) else None
    raw = e.setdefault("raw", {})
    if e["sport"] == "soccer":
        c = fam_ok("soccer_ou")
        if c and isinstance(mk.get("ou"), dict):
            mk["ou"] = {k: _bin_apply(v, c) for k, v in mk["ou"].items()}
            if x.get("Over 2,5") is not None:
                raw["Over 2,5"] = x["Over 2,5"]
                x["Over 2,5"] = mk["ou"].get("2.5", x["Over 2,5"])
            done = True
        c = fam_ok("soccer_btts")
        if c and isinstance(mk.get("btts"), (int, float)):
            mk["btts"] = _bin_apply(mk["btts"], c)
            if x.get("Goal") is not None:
                raw["Goal"] = x["Goal"]
                x["Goal"] = mk["btts"]
            done = True
    elif e["sport"] in ("nba", "tennis"):
        c = fam_ok("nba_total" if e["sport"] == "nba" else "tennis_games")
        if c and isinstance(mk.get("totals"), dict):
            mk["totals"] = {k: _bin_apply(v, c) for k, v in mk["totals"].items()}
            for k in list(x):
                if k.startswith("Over ") and k[5:] in mk["totals"]:
                    raw[k] = x[k]
                    x[k] = mk["totals"][k[5:]]
            done = True
    if not raw:
        e.pop("raw", None)
    return done


def _dc(x12):
    return {"1X": round(x12[0] + x12[1], 3), "X2": round(x12[1] + x12[2], 3), "12": round(x12[0] + x12[2], 3)}


def apply(events: list[dict], status: dict) -> None:
    rows = (store.load(PUBLIC_DATA / "archive.json", {"rows": []}) or {}).get("rows", [])
    cal = fit(rows)
    cal_b = fit_binary(rows)
    now = datetime.now(timezone.utc).isoformat()[:16]
    changed = changed_b = 0
    for e in events:
        if e["sport"] not in ("soccer", "nba", "tennis"):
            continue
        if e.get("cal") or e.get("calb") or e["date"] <= now or not e.get("main"):
            continue
        path = PUBLIC_DATA / "events" / f"{e['id']}.json"
        d = store.load(path)
        if not d:
            continue
        if _apply_binary(e, d, cal_b):
            e["calb"] = 1
            d.setdefault("markets", {})["calb"] = 1
            store.save(path, d)
            changed_b += 1
        c = cal.get(e["sport"] if e["sport"] in ("nba", "tennis") else "soccer")
        if not c or abs(c["t"] - 1) < 0.02:
            continue
        t = c["t"]
        mk = d.get("markets") or {}
        key = "1x2" if "1x2" in mk else "win" if "win" in mk else None
        if not key:
            continue
        new = [round(x, 3) for x in _temper(mk[key], t)]
        mk[key] = new
        if key == "1x2" and "dc" in mk:
            mk["dc"] = _dc(new)
            if "dnb" in mk:
                mk["dnb"] = {"home": round(new[0] / (new[0] + new[2]), 3), "away": round(new[2] / (new[0] + new[2]), 3)}
        mk["cal"] = t
        d["markets"] = mk
        store.save(path, d)
        if len(e["main"]) == len(new):
            e.setdefault("raw", {})["main"] = e["main"]     # l'archivio impara dal modello grezzo
            e["main"] = new
        e["cal"] = t
        changed += 1
    store.save(PATH, {"updated": datetime.now(timezone.utc).isoformat(timespec="minutes"), "sports": cal, "binary": cal_b})
    status["taratura"] = {s: (f"x{v['t']:.2f} su {v['n']} partite" if v.get("t_fit") else v.get("nota")) for s, v in cal.items()}
    status["taratura"]["partite_ritoccate"] = changed
    status["taratura"]["giocate_si_no"] = {f: (v.get("nota") or f"a {v['a']:+.2f}, b {v['b']:.2f}") for f, v in cal_b.items()}
    status["taratura"]["giocate_si_no_ritoccate"] = changed_b
