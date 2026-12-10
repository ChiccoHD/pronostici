"""Archivio dei pronostici: ogni partita conclusa resta qui (180 giorni) con il pronostico di prima del via,
le quote e il risultato, per vedere nel tempo dove il modello va meglio (pagina Info → Archivio).
Formato compatto: una riga per partita, campi brevi."""
import re
from datetime import datetime, timedelta, timezone

from . import store
from .config import PUBLIC_DATA

PATH = PUBLIC_DATA / "archive.json"
KEEP_DAYS = 180


STAT_KEY = {"angoli": "wonCorners", "tiri": "totalShots", "tiri in porta": "shotsOnTarget"}


def judge_bal(bal, e: dict, f: dict):
    """Esito della giocata «equilibrata» (campo bal: [etichetta, p, quota, categoria, lato]): 'w', 'l', 'v' o None."""
    lab, side, sp = bal[0], bal[4], e.get("sport")
    yes = lambda c: "w" if c else "l"
    H, A = f.get("h"), f.get("a")
    if H is None or A is None:
        return None
    H, A = float(H), float(A)
    mine = (H, A) if side == "home" else (A, H) if side == "away" else None
    m = re.match(r"^(Over|Under) (\d+),5 (angoli|tiri in porta|tiri)(?: (.+))?$", lab)
    if m:
        st = (f.get("stats") or {}).get(STAT_KEY[m.group(3)])
        try:
            v = [float(st[0]), float(st[1])]
        except (TypeError, ValueError, IndexError):
            return None
        c = v[0] + v[1] if not m.group(4) else (v[0] if side == "home" else v[1] if side == "away" else None)
        if c is None:
            return None
        return yes(c > int(m.group(2)) if m.group(1) == "Over" else c <= int(m.group(2)))
    m = re.match(r"^(Over|Under) (\d+),5(?: (punti|game))?$", lab)
    if m:
        tot = f.get("games") if m.group(3) == "game" else H + A
        if tot is None:
            return None
        return yes(tot > int(m.group(2)) if m.group(1) == "Over" else tot <= int(m.group(2)))
    if lab.startswith("Goal"):
        return yes(H > 0 and A > 0)
    if lab == "No Goal":
        return yes(not (H > 0 and A > 0))
    if lab == "Pareggio":
        return yes(H == A)
    m = re.match(r"^Multigol (?:.+ )?(\d+)-(\d+)$", lab)
    if m and sp == "soccer":
        c = (H + A) if lab.count(" ") == 1 else (mine[0] if mine else None)
        return None if c is None else yes(int(m.group(1)) <= c <= int(m.group(2)))
    if mine is None:
        return None
    if lab.endswith(" vince"):
        if sp == "tennis" and f.get("w") is not None:
            return yes(f["w"] == (0 if side == "home" else 1))
        return yes(mine[0] > mine[1])
    if lab.endswith(" o pareggio"):
        return yes(mine[0] >= mine[1])
    if lab.startswith("DNB "):
        return "v" if H == A else yes(mine[0] > mine[1])
    return None


def _row(e: dict) -> dict | None:
    f = e.get("final") or {}
    if e.get("sport") == "f1":
        # F1: i tre favoriti di prima del via (cognome, vittoria, podio) e i primi tre all'arrivo
        top = (e.get("f1") or {}).get("top") or []
        if not f.get("names") or not top:
            return None
        return {"id": e["id"], "d": e["date"][:16], "s": "f1", "l": "f1", "ln": "Formula 1", "h": e["home"], "a": e.get("away", ""),
                "fp": [[t[0], round(t[3], 3), round(t[4], 3)] for t in top], "w": f["names"][:3],
                **({"wm": (e.get("f1") or {})["wm"]} if (e.get("f1") or {}).get("wm") else {})}
    if f.get("void") or f.get("h") is None:
        return None
    r = {"id": e["id"], "d": e["date"][:16], "s": e["sport"], "l": e["league"], "ln": e.get("league_name", ""),
         "h": e["home"], "a": e["away"], "p": [round(x, 3) for x in ((e.get("raw") or {}).get("main") or e["main"])],
         "r": [f["h"], f["a"]] + ([f["w"]] if f.get("w") is not None else [])}
    if e.get("book"):
        r["b"] = [round(x, 3) for x in e["book"]]
    if e.get("rot"):
        r["rot"] = e["rot"]          # rischio turnover segnalato prima del via: per misurarne l'effetto più avanti
    x = {**(e.get("extra") or {}), **{k: v for k, v in (e.get("raw") or {}).items() if k != "main"}}   # modello grezzo
    if x.get("Over 2,5") is not None:
        r["o"] = round(x["Over 2,5"], 3)
    if x.get("Goal") is not None:
        r["g"] = round(x["Goal"], 3)
    # angoli, tiri, tiri in porta: linea, probabilità dell'Over prima del via e totale vero (dalle statistiche ESPN)
    st = f.get("stats") or {}
    for k, sk in (("corners", "wonCorners"), ("shots", "totalShots"), ("sot", "shotsOnTarget")):
        c, v = (e.get("cnt") or {}).get(k), st.get(sk)
        try:
            if c and v and v[0] is not None and v[1] is not None:
                r.setdefault("c", {})[k] = [c[0], round(c[1], 3), int(float(v[0])) + int(float(v[1]))]
        except (TypeError, ValueError):
            pass
    if e.get("bal"):      # giocata «equilibrata» di prima del via e com'è finita
        res = judge_bal(e["bal"], e, f)
        if res:
            r["bp"] = e["bal"][:4] + [res]
    tot = next((k for k in x if k.startswith("Over ") and "." in k), None)
    if tot:
        r["t"] = [float(tot[5:]), round(x[tot], 3)]
        if f.get("games") is not None:
            r["tg"] = f["games"]
    return r


def update(events: list[dict], status: dict) -> None:
    data = store.load(PATH, {"rows": []}) or {"rows": []}
    rows = {r["id"]: r for r in data.get("rows", [])}
    added = 0
    for e in events:
        if e["id"] in rows:
            continue
        r = _row(e)
        if r:
            rows[e["id"]] = r
            added += 1
    lim = (datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)).isoformat()[:16]
    out = sorted((r for r in rows.values() if r["d"] >= lim), key=lambda r: r["d"], reverse=True)
    store.save(PATH, {"updated": datetime.now(timezone.utc).isoformat(timespec="minutes"), "rows": out})
    status["archivio"] = {"partite": len(out), "nuove": added}
