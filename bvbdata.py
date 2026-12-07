"""Arhiva zilnică a tranzacțiilor BVB (piața reglementată, acțiuni) și analizele construite pe ea.

Sursa: sumarul zilnic de tranzacționare al Bursei de Valori București (CSV „Descărcare rapidă”,
m.bvb.ro → Sumare tranzacționare). Arhiva se ține în bvb_daily.json:

  {"names": {simbol: nume},
   "days":  {"AAAA-LL-ZZ": [[simbol, închidere, preț_ref, var_%, rulaj_lei], ...]},
   "empty": ["AAAA-LL-ZZ", ...]}           # zile lucrătoare fără tranzacționare (sărbători)

La prima rulare se completează istoricul pe HISTORY_DAYS zile, în loturi de câte BACKFILL_BATCH
zile pe rulare, ca o rulare să nu dureze prea mult.
"""

from __future__ import annotations

import json
import time
from datetime import date, timedelta
from pathlib import Path

import bvbinfo
import topbvb

FILE = Path(__file__).parent / "bvb_daily.json"
HISTORY_DAYS = 380          # calendaristice: acoperă 52 de săptămâni de tranzacționare
BACKFILL_BATCH = 40         # zile lucrătoare cerute la o rulare
MIN_HISTORY_SESSIONS = 240  # sub atât, nu calculăm maxime/minime pe 52 de săptămâni
HIGHLOW_MIN_VALUE = 50_000  # lei rulaj în ziua respectivă
VOLUME_MULT = 3.0
VOLUME_MIN_VALUE = 200_000
VOLUME_LOOKBACK = 20
LAST_ERRORS: list[str] = []


def load() -> dict:
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
        d.setdefault("names", {}), d.setdefault("days", {}), d.setdefault("empty", [])
        # „zi fără tranzacții” e acceptată doar pentru sărbătorile legale (un răspuns gol poate fi și un refuz)
        d["empty"] = [k for k in d["empty"] if _is_holiday(k)]
        return d
    except Exception:
        return {"names": {}, "days": {}, "empty": []}


def _is_holiday(iso: str) -> bool:
    x = date.fromisoformat(iso)
    return x.weekday() >= 5 or x in bvbinfo.ro_holidays(x.year)


def save(d: dict) -> None:
    d["days"] = dict(sorted(d["days"].items()))
    d["empty"] = sorted(set(d["empty"]))
    FILE.write_text(json.dumps(d, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def _rows_to_entries(rows: list[dict], names: dict) -> list[list]:
    out = []
    for r in rows:
        if not topbvb.is_share(r):
            continue
        sym = r["Symbol"]
        names[sym] = topbvb.clean_name(r["Name"])
        out.append([sym, topbvb._num(r["Close"]), topbvb._num(r.get("Ref. price", "")),
                    topbvb._num(r["Var (%)"]), round(topbvb._num(r["Value"]), 2)])
    return out


def ensure_days(d: dict, days: list[date], fetch=topbvb.fetch_day) -> int:
    """Descarcă zilele lipsă. Întoarce câte zile cu tranzacții au fost adăugate."""
    todo = [x for x in days if x.isoformat() not in d["days"] and x.isoformat() not in d["empty"]]
    if not todo:
        return 0

    errors: list[str] = []
    LAST_ERRORS.clear()
    added = 0
    for x in todo:  # secvențial, cu pauză scurtă: serverul BVB refuză cererile prea dese
        rows = None
        for attempt in range(3):
            try:
                rows = fetch(x)
                if rows or _is_holiday(x.isoformat()) or x >= date.today():
                    break
                rows = None  # răspuns gol într-o zi lucrătoare: probabil refuz temporar, reîncercăm
                if attempt == 2:
                    errors.append(f"{x}: răspuns gol")
            except Exception as exc:
                if attempt == 2:
                    errors.append(f"{x}: {str(exc)[:80]}")
            time.sleep(2 * (attempt + 1))
        time.sleep(0.4)
        if rows is None:
            continue
        if rows:
            d["days"][x.isoformat()] = _rows_to_entries(rows, d["names"])
            added += 1
        elif x < date.today():
            d["empty"].append(x.isoformat())  # zi trecută fără tranzacții = sărbătoare
    if errors:
        LAST_ERRORS[:] = errors
    return added


def backfill(d: dict, today: date, log=print, fetch=topbvb.fetch_day) -> None:
    """Completează istoricul lipsă (cel mult BACKFILL_BATCH zile lucrătoare pe rulare, cele mai recente întâi)."""
    start = today - timedelta(days=HISTORY_DAYS)
    missing = []
    x = today - timedelta(days=1)
    while x >= start and len(missing) < BACKFILL_BATCH:
        if x.weekday() < 5 and x.isoformat() not in d["days"] and x.isoformat() not in d["empty"]:
            missing.append(x)
        x -= timedelta(days=1)
    if missing:
        n = ensure_days(d, missing, fetch)
        log(f"[arhivă BVB] istoric completat: {n} ședințe noi (din {len(missing)} zile cerute); "
            f"total {len(d['days'])} ședințe." + (f" Erori la {len(LAST_ERRORS)} zile, ex. {LAST_ERRORS[0]}" if LAST_ERRORS else ""))
    # păstrăm doar fereastra necesară
    cutoff = (today - timedelta(days=HISTORY_DAYS + 7)).isoformat()
    d["days"] = {k: v for k, v in d["days"].items() if k >= cutoff}
    d["empty"] = [k for k in d["empty"] if k >= cutoff]


def adjusted_series(d: dict, sym: str, upto: str) -> list[tuple[str, float, float]]:
    """[(zi, închidere ajustată, rulaj)] pentru sym până la `upto` inclusiv. Când prețul de referință
    al unei zile diferă cu peste 2% de închiderea anterioară (split, comasare, majorare cu drepturi),
    prețurile anterioare se ajustează cu raportul ref/închidere, ca maximele să nu fie false.
    Dividendele în bani nu sunt ajustate (BVB nu ajustează prețul de referință pentru ele)."""
    pts = []
    for day in sorted(k for k in d["days"] if k <= upto):
        for e in d["days"][day]:
            if e[0] == sym:
                pts.append((day, e[1], e[2], e[4]))
                break
    out: list[list] = []
    for i, (day, close, ref, val) in enumerate(pts):
        if i and ref > 0 and pts[i - 1][1] > 0:
            f = ref / pts[i - 1][1]
            if abs(f - 1) > 0.02:
                for o in out:
                    o[1] *= f
        out.append([day, close, val])
    return [tuple(o) for o in out]


def daily_signals(d: dict, day: str) -> dict:
    """Maxime/minime pe 52 de săptămâni și rulaj neobișnuit pentru ziua `day`."""
    sessions = sorted(k for k in d["days"] if k <= day)
    res = {"highs": [], "lows": [], "volume": [], "history": len(sessions)}
    if day not in d["days"]:
        return res
    prev_sessions = sessions[:-1][-VOLUME_LOOKBACK:]
    for sym, close, ref, var, val in d["days"][day]:
        name = d["names"].get(sym, sym)
        # rulaj neobișnuit: față de media ultimelor 20 de ședințe (zilele fără tranzacții contează cu 0)
        if len(prev_sessions) == VOLUME_LOOKBACK and val >= VOLUME_MIN_VALUE:
            vals = []
            for s in prev_sessions:
                vals.append(next((e[4] for e in d["days"][s] if e[0] == sym), 0.0))
            avg = sum(vals) / len(vals)
            if avg > 0 and val >= VOLUME_MULT * avg:
                res["volume"].append({"symbol": sym, "name": name, "value": val, "mult": val / avg, "var": var})
        # maxime/minime pe 52 de săptămâni
        if len(sessions) >= MIN_HISTORY_SESSIONS and val >= HIGHLOW_MIN_VALUE:
            ser = adjusted_series(d, sym, day)
            if len(ser) < 60:
                continue  # titlu prea rar tranzacționat ca să vorbim de un maxim „pe un an”
            first_day = (date.fromisoformat(day) - timedelta(days=364)).isoformat()
            past = [c for (k, c, _) in ser[:-1] if k >= first_day]
            if not past:
                continue
            if close > max(past):
                res["highs"].append({"symbol": sym, "name": name, "close": close, "var": var})
            elif close < min(past):
                res["lows"].append({"symbol": sym, "name": name, "close": close, "var": var})
    res["volume"].sort(key=lambda x: -x["mult"])
    return res


def last_close(d: dict, sym: str) -> tuple[str, float] | None:
    for day in sorted(d["days"], reverse=True):
        for e in d["days"][day]:
            if e[0] == sym:
                return day, e[1]
    return None


def update(today: date, hm: int, log=print, fetch=topbvb.fetch_day) -> dict:
    """Apelat la fiecare rulare: completează istoricul și, după 18:15, ședința zilei."""
    d = load()
    before = (len(d["days"]), len(d["empty"]))
    t0 = time.time()
    if today.weekday() < 5 and hm >= 18 * 60 + 15:
        ensure_days(d, [today], fetch)
    backfill(d, today, log, fetch)
    if (len(d["days"]), len(d["empty"])) != before:
        save(d)
        log(f"[arhivă BVB] actualizată în {time.time() - t0:.0f}s: {len(d['days'])} ședințe.")
    return d
