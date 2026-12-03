"""Modello tennis: Elo generale e per superficie per la probabilità di vittoria; poi una
simulazione esatta punto-game-set (catena di Markov) per game totali, set, handicap e tie-break."""
import math
import zlib
from collections import defaultdict
from datetime import date, timedelta
from functools import lru_cache

from .common import r, devig, Scorer

SURF = {"Hard": "Hard", "Clay": "Clay", "Grass": "Grass", "Carpet": "Hard"}
# Punti vinti al servizio medi per circuito e superficie
P0 = {("atp", "Hard"): 0.645, ("atp", "Clay"): 0.625, ("atp", "Grass"): 0.665,
      ("wta", "Hard"): 0.565, ("wta", "Clay"): 0.555, ("wta", "Grass"): 0.575}


# Tarati rifacendo le previsioni sugli incontri passati (vedi report/taratura.md)
K_BASE, K_SHAPE = 300, 0.5   # quanto si muove l'Elo dopo ogni incontro: tanto all'inizio, meno con l'esperienza
SURFACE_BLEND = 0.3          # peso dell'Elo sulla superficie rispetto a quello generale
# Chi compare per la prima volta (dopo i primi mesi dello storico) non parte dalla media del circuito ma più in basso,
# e ancora più in basso se arriva dalle qualificazioni: prima i nuovi partivano a 1500 e chi batteva molte
# esordienti delle qualificazioni saliva troppo (dicembre 2026, Podrez-Falkowska). Prova sugli ultimi 12 mesi
# (report/taratura.md): log-loss WTA 0,638 → 0,618, ATP 0,640 → 0,629.
NEW_OFF = {"wta": (200, 300), "atp": (150, 250)}   # (esordio nel tabellone principale, esordio nelle qualificazioni)
NEW_WARM_DAYS = 120          # nei primi mesi dello storico tutti sono "nuovi": lì si parte da 1500


def k_factor(n):
    return K_BASE / ((n + 5) ** K_SHAPE)


def expected(ra, rb):
    return 1 / (1 + 10 ** ((rb - ra) / 400))


class Elo:
    def __init__(self):
        self.r = defaultdict(lambda: 1500.0)
        self.n = defaultdict(int)
        self.rs = defaultdict(lambda: 1500.0)  # (player, surface)
        self.ns = defaultdict(int)
        self.last = {}

    def rating(self, p, surface):
        s = SURF.get(surface, "Hard")
        return (1 - SURFACE_BLEND) * self.r[p] + SURFACE_BLEND * self.rs[(p, s)]

    def prob(self, a, b, surface):
        return expected(self.rating(a, surface), self.rating(b, surface))

    def update(self, w, l, surface, d):
        s = SURF.get(surface, "Hard")
        ew = expected(self.r[w], self.r[l])
        kw, kl = k_factor(self.n[w]), k_factor(self.n[l])
        self.r[w] += kw * (1 - ew)
        self.r[l] -= kl * (1 - ew)
        ews = expected(self.rs[(w, s)], self.rs[(l, s)])
        kws, kls = k_factor(self.ns[(w, s)]), k_factor(self.ns[(l, s)])
        self.rs[(w, s)] += kws * (1 - ews)
        self.rs[(l, s)] -= kls * (1 - ews)
        self.n[w] += 1; self.n[l] += 1; self.ns[(w, s)] += 1; self.ns[(l, s)] += 1
        self.last[w] = self.last[l] = d


def build_elo(matches, until: str | None = None, scorer: Scorer | None = None, score_from: str = "9999",
              tour: str | None = None):
    elo = Elo()
    ms = sorted(matches, key=lambda x: x["date"])
    off = NEW_OFF.get(tour)
    warm_until = (date.fromisoformat(ms[0]["date"]) + timedelta(days=NEW_WARM_DAYS)).isoformat() if ms and off else None
    seen = set()
    for m in ms:
        if until and m["date"] >= until:
            break
        if m["comment"] not in ("Completed", "Retired"):
            continue
        if off:
            q = "qualif" in (m.get("round") or "").lower()
            for p in (m["w"], m["l"]):
                if p not in seen:
                    seen.add(p)
                    if m["date"] > warm_until:
                        start = 1500.0 - off[1 if q else 0]
                        elo.r[p] = start
                        for sf in ("Hard", "Clay", "Grass"):
                            elo.rs[(p, sf)] = start
        if scorer is not None and m["date"] >= score_from and m["comment"] == "Completed":
            p = elo.prob(m["w"], m["l"], m["surface"])
            # Orientamento casuale ma stabile per non sapere chi ha vinto
            flip = zlib.crc32((m["w"] + m["l"] + m["date"]).encode()) % 2 == 0
            book = devig([m["ow"], m["ol"]]) if m.get("ow") and m.get("ol") else None
            if flip:
                scorer.add([1 - p, p], 1, [book[1], book[0]] if book else None)
            else:
                scorer.add([p, 1 - p], 0, book)
        if m["comment"] == "Completed":
            elo.update(m["w"], m["l"], m["surface"], m["date"])
    return elo


# ------------------------------------------------------------------ catena di Markov

def p_hold(p):
    q = 1 - p
    deuce = p * p / (1 - 2 * p * q)
    return p ** 4 * (1 + 4 * q + 10 * q * q) + 20 * p ** 3 * q ** 3 * deuce


def p_tiebreak(pa, pb):
    """A serve il primo punto del tie-break."""
    @lru_cache(None)
    def f(a, b):
        if a >= 7 and a - b >= 2:
            return 1.0
        if b >= 7 and b - a >= 2:
            return 0.0
        if a == b and a >= 6:
            x, y = pa * (1 - pb), (1 - pa) * pb
            return x / (x + y)
        k = a + b
        a_serves = k == 0 or ((k - 1) // 2) % 2 == 1
        p = pa if a_serves else 1 - pb
        return p * f(a + 1, b) + (1 - p) * f(a, b + 1)
    return f(0, 0)


def set_dist(pa, pb, a_first):
    """Distribuzione dei punteggi di un set. Restituisce {(ga, gb): prob}."""
    ha, hb = p_hold(pa), p_hold(pb)
    tb_a_first = p_tiebreak(pa, pb)
    tb_b_first = 1 - p_tiebreak(pb, pa)
    dist = defaultdict(float)
    states = {(0, 0): 1.0}
    while states:
        nxt = defaultdict(float)
        for (ga, gb), pr in states.items():
            if (ga >= 6 or gb >= 6) and abs(ga - gb) >= 2 or ga == 7 or gb == 7:
                dist[(ga, gb)] += pr
                continue
            if ga == 6 and gb == 6:
                a_srv = a_first  # il 13° game lo serve chi ha servito il primo
                pw = tb_a_first if a_srv else tb_b_first
                dist[(7, 6)] += pr * pw
                dist[(6, 7)] += pr * (1 - pw)
                continue
            a_srv = ((ga + gb) % 2 == 0) == a_first
            pw = ha if a_srv else 1 - hb
            nxt[(ga + 1, gb)] += pr * pw
            nxt[(ga, gb + 1)] += pr * (1 - pw)
        states = nxt
    return dict(dist)


def fast_win(pa, pb, best_of=3):
    """Solo la probabilità di vincere l'incontro (più veloce, per la taratura)."""
    need = 2 if best_of == 3 else 3
    sd = {t: set_dist(pa, pb, t) for t in (True, False)}
    win_set = {t: sum(v for (a, b), v in sd[t].items() if a > b) for t in sd}
    keep = {t: sum(v for (a, b), v in sd[t].items() if (a + b) % 2 == 0) for t in sd}
    states = {(0, 0, True): 0.5, (0, 0, False): 0.5}
    total = 0.0
    while states:
        nxt = defaultdict(float)
        for (sa, sb, af), pr in states.items():
            if sa == need:
                total += pr
                continue
            if sb == need:
                continue
            # vittoria/sconfitta nel set e chi serve il successivo (approssimato come indipendente)
            for won in (True, False):
                pw = win_set[af] if won else 1 - win_set[af]
                for same in (True, False):
                    pk = keep[af] if same else 1 - keep[af]
                    nxt[(sa + won, sb + (not won), af if same else not af)] += pr * pw * pk
        states = nxt
    return total


def match_dist(pa, pb, best_of=3):
    need = 2 if best_of == 3 else 3
    sd = {True: set_dist(pa, pb, True), False: set_dist(pa, pb, False)}
    final = defaultdict(float)
    states = {(0, 0, True, 0, 0, False): 0.5, (0, 0, False, 0, 0, False): 0.5}
    while states:
        nxt = defaultdict(float)
        for (sa, sb, af, gA, gB, tb), pr in states.items():
            if sa == need or sb == need:
                final[(sa, sb, gA, gB, tb)] += pr
                continue
            for (ga, gb), ps in sd[af].items():
                n_af = af if (ga + gb) % 2 == 0 else not af
                key = (sa + (ga > gb), sb + (gb > ga), n_af, gA + ga, gB + gb, tb or (ga + gb == 13))
                nxt[key] += pr * ps
        states = nxt
    return final


# la catena di Markov con punti indipendenti dà troppi game: sugli incontri 2026 (8.000) la media prevista supera quella
# vera di circa 2 game (ATP +2,0, WTA +2,3). Spostando il totale di 2 game l'errore sugli Over/Under scende
# (log-loss ATP 0,684 → 0,654, WTA 0,671 → 0,630, uguale sulle due metà del periodo). Vedi report/taratura.md.
GAMES_SHIFT = 2


def markets(p_match: float, tour: str, surface: str, best_of: int) -> dict:
    s = SURF.get(surface, "Hard")
    p0 = P0.get((tour, s), 0.62)
    lo, hi = -0.25, 0.25
    for _ in range(30):
        mid = (lo + hi) / 2
        pm = fast_win(p0 + mid, p0 - mid, best_of)
        if pm < p_match:
            lo = mid
        else:
            hi = mid
    d = (lo + hi) / 2
    pa, pb = p0 + d, p0 - d
    md = match_dist(pa, pb, best_of)
    win = sum(v for (sa, sb, *_), v in md.items() if sa > sb)
    sets = defaultdict(float)
    tot = defaultdict(float)
    diff = defaultdict(float)
    tb = 0.0
    for (sa, sb, gA, gB, t), v in md.items():
        sets[f"{sa}-{sb}"] += v
        tot[max(gA + gB - GAMES_SHIFT, 12 if best_of == 3 else 18)] += v
        diff[gA - gB] += v
        tb += v * t
    exp_games = sum(k * v for k, v in tot.items())
    base = math.floor(exp_games) + 0.5
    totals = {f"{base + k:g}": r(sum(v for g, v in tot.items() if g > base + k)) for k in (-3, -2, -1, 0, 1, 2, 3)}
    hcp = {}
    for h in (-5.5, -4.5, -3.5, -2.5, -1.5, 1.5, 2.5, 3.5, 4.5):
        hcp[f"{h:+g}"] = r(sum(v for g, v in diff.items() if g + h > 0))
    deciding = sum(v for k, v in sets.items() if k in ("2-1", "1-2", "3-2", "2-3"))
    return {"win": [r(win), r(1 - win)], "serve_points": [r(pa), r(pb)],
            "hold": [r(p_hold(pa)), r(p_hold(pb))],
            "sets": {k: r(v) for k, v in sorted(sets.items(), key=lambda x: -x[1])},
            "exp_games": r(exp_games, 1), "totals": totals, "handicap": hcp,
            "tiebreak": r(tb), "deciding_set": r(deciding), "best_of": best_of}


# ------------------------------------------------------------------ statistiche giocatore

def player_summary(matches, name, surface, today_iso):
    ms = sorted([m for m in matches if name in (m["w"], m["l"]) and m["comment"] in ("Completed", "Retired")],
                key=lambda m: m["date"], reverse=True)
    year_from = today_iso[:4] + "-01-01"
    s = SURF.get(surface, "Hard")
    last = []
    for m in ms[:15]:
        won = m["w"] == name
        last.append({"date": m["date"], "opp": m["l"] if won else m["w"], "res": "V" if won else "P",
                     "score": " ".join(f"{a}-{b}" if won else f"{b}-{a}" for a, b in m["sets"]),
                     "tournament": m["tournament"], "surface": m["surface"], "round": m["round"]})

    def form_block(n):
        """forma sugli ultimi n incontri, come per calcio e basket: risultati, set, game, tie-break"""
        sel = ms[:n]
        if not sel:
            return {"seq": [], "w": 0, "l": 0, "n": 0}
        sw = sl = gw = gl = tbw = tbp = straight = 0
        for m in sel:
            won = m["w"] == name
            for a, b in m["sets"]:          # a = game del vincitore del match
                mine, theirs = (a, b) if won else (b, a)
                gw += mine; gl += theirs
                if mine > theirs: sw += 1
                elif theirs > mine: sl += 1
                if a + b == 13:
                    tbp += 1; tbw += mine > theirs
            lost_sets = sum(1 for a, b in m["sets"] if (b > a if won else a > b))
            if won and lost_sets == 0 and m["comment"] == "Completed":
                straight += 1
        k = len(sel)
        w = sum(1 for m in sel if m["w"] == name)
        return {"seq": ["V" if m["w"] == name else "P" for m in sel], "w": w, "l": k - w, "n": k,
                "sets": [sw, sl], "gw": r(gw / k, 1), "gl": r(gl / k, 1),
                "game_pct": r(gw / (gw + gl), 3) if gw + gl else None,
                "games": r((gw + gl) / k, 1), "tb": [tbw, tbp],
                "straight": r(straight / w, 3) if w else None}
    def rec(sel):
        w = sum(1 for m in sel if m["w"] == name)
        return {"w": w, "l": len(sel) - w}
    year = [m for m in ms if m["date"] >= year_from]
    surf12 = [m for m in ms if SURF.get(m["surface"]) == s and m["date"] >= _minus_days(today_iso, 365)]
    sets_played = [st for m in ms[:30] for st in m["sets"]]
    tb_rate = sum(1 for a, b in sets_played if a + b == 13) / len(sets_played) if sets_played else None
    games = [sum(a + b for a, b in m["sets"]) for m in ms[:20] if m["bo"] == 3 and m["comment"] == "Completed"]
    rank = None
    for m in ms:
        rank = m["wr"] if m["w"] == name else m["lr"]
        if rank:
            break
    # condizione: riposo, incontri ravvicinati, cambio di superficie. Solo informazione: provate come correzioni
    # dell'Elo sullo storico non migliorano le previsioni (report/taratura.md), quindi non toccano le percentuali
    from datetime import date as _d
    td = _d.fromisoformat(today_iso[:10])
    days_off = (td - _d.fromisoformat(ms[0]["date"])).days if ms else None
    m7 = sum(1 for m in ms[:10] if 0 <= (td - _d.fromisoformat(m["date"])).days <= 7)
    m14 = sum(1 for m in ms[:15] if 0 <= (td - _d.fromisoformat(m["date"])).days <= 14)
    prev_surf = SURF.get(ms[0]["surface"], "Hard") if ms else None
    cond = {"days_off": days_off, "m7": m7, "m14": m14,
            "surface_change": bool(prev_surf and prev_surf != s and days_off is not None and days_off <= 30),
            "prev_surface": prev_surf}
    return {"name": name, "rank": int(rank) if rank else None, "last": last, "cond": cond,
            "form5": form_block(5), "form10": form_block(10), "form15": form_block(15),
            "year": rec(year), "surface12m": rec(surf12),
            "tb_rate": r(tb_rate, 3) if tb_rate is not None else None,
            "avg_games_bo3": r(sum(games) / len(games), 1) if games else None,
            "matches_known": len(ms)}


def player_profile(matches, name, elo, today_iso):
    """Scheda del giocatore: Elo e record per superficie, stagione, ultimi incontri, tornei dell'anno."""
    ms = sorted([m for m in matches if name in (m["w"], m["l"]) and m["comment"] in ("Completed", "Retired")],
                key=lambda m: m["date"], reverse=True)
    y0, d365 = today_iso[:4] + "-01-01", _minus_days(today_iso, 365)
    def rec(sel):
        w = sum(1 for m in sel if m["w"] == name)
        return {"w": w, "l": len(sel) - w}
    surf = {}
    for s in ("Hard", "Clay", "Grass"):
        sel = [m for m in ms if SURF.get(m["surface"]) == s]
        surf[s] = {"elo": round(elo.rating(name, s)), "y": rec([m for m in sel if m["date"] >= d365]), "all": rec(sel)}
    last = []
    for m in ms[:20]:
        won = m["w"] == name
        last.append({"date": m["date"], "opp": m["l"] if won else m["w"], "res": "V" if won else "P",
                     "score": " ".join(f"{a}-{b}" if won else f"{b}-{a}" for a, b in m["sets"]),
                     "tournament": m["tournament"], "surface": m["surface"], "round": m["round"]})
    tours = {}
    for m in sorted([m for m in ms if m["date"] >= y0], key=lambda m: m["date"]):
        t = tours.setdefault(m["tournament"], {"tournament": m["tournament"], "surface": m["surface"], "date": m["date"], "w": 0, "l": 0})
        won = m["w"] == name
        t["w" if won else "l"] += 1
        t["last_round"] = m["round"]
        rd = str(m["round"]).lower()
        t["title"] = won and rd in ("final", "finals", "championship")
    streak, res0 = 0, (last[0]["res"] if last else None)
    for x in last:
        if x["res"] != res0:
            break
        streak += 1
    return {"name": name, "elo": round(elo.rating(name, "Hard")), "surfaces": surf, "year": rec([m for m in ms if m["date"] >= y0]),
            "y365": rec([m for m in ms if m["date"] >= d365]), "last": last, "streak": {"res": res0, "n": streak},
            "tournaments": sorted(tours.values(), key=lambda t: t["date"], reverse=True), "matches_known": len(ms)}


def _minus_days(iso, n):
    return (date.fromisoformat(iso) - timedelta(days=n)).isoformat()


def h2h(matches, a, b):
    ms = sorted([m for m in matches if {m["w"], m["l"]} == {a, b} and m["comment"] in ("Completed", "Retired")],
                key=lambda m: m["date"], reverse=True)
    return {"n": len(ms), "a": sum(m["w"] == a for m in ms), "b": sum(m["w"] == b for m in ms),
            "games": [{"date": m["date"], "winner": m["w"], "tournament": m["tournament"],
                       "surface": m["surface"], "score": " ".join(f"{x}-{y}" for x, y in m["sets"])} for m in ms[:10]]}
