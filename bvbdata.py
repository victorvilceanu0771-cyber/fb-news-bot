"""Arhiva zilnică a tranzacțiilor BVB (piața reglementată, acțiuni) și analizele construite pe ea.

Sursa: sumarul zilnic de tranzacționare al Bursei de Valori București (CSV „Descărcare rapidă”,
m.bvb.ro → Sumare tranzacționare). Arhiva se ține în bvb_daily.json:

  {"names": {simbol: nume},
   "days":  {"AAAA-LL-ZZ": [[simbol, închidere, preț_ref, var_%, rulaj_lei, maxim, minim], ...]},
   "empty": ["AAAA-LL-ZZ", ...]}           # zile lucrătoare fără tranzacționare (sărbători)

BVB publică acest fișier doar pentru ultimele ~7 ședințe, așa că arhiva se construiește de acum
înainte, zi de zi (rulajul neobișnuit are nevoie de 20 de ședințe). Maximele și minimele pe 52 de
săptămâni nu se calculează din arhivă, ci din valorile oficiale BVB (pagina fiecărei acțiuni,
„Max./Min. 52 săptămâni”, pe prețuri ajustate).
"""

from __future__ import annotations

import json
import time
from datetime import date, timedelta
from pathlib import Path

import bvbinfo
import topbvb

FILE = Path(__file__).parent / "bvb_daily.json"
HISTORY_DAYS = 60           # calendaristice: destul pentru media pe 20 de ședințe
BACKFILL_DAYS = 12          # BVB păstrează fișierul zilnic doar pentru ultimele ședințe
HIGHLOW_MIN_VALUE = 50_000  # lei rulaj în ziua respectivă
VOLUME_MULT = 3.0
VOLUME_MIN_VALUE = 200_000
VOLUME_LOOKBACK = 20
LAST_ERRORS: list[str] = []


def load() -> dict:
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
        d.setdefault("names", {}), d.setdefault("days", {}), d.setdefault("empty", []), d.setdefault("deals", {})
        # „zi fără tranzacții” e acceptată doar pentru sărbătorile legale (un răspuns gol poate fi și un refuz)
        d["empty"] = [k for k in d["empty"] if _is_holiday(k)]
        return d
    except Exception:
        return {"names": {}, "days": {}, "empty": [], "deals": {}}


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
                    topbvb._num(r["Var (%)"]), round(topbvb._num(r["Value"]), 2),
                    topbvb._num(r.get("High", "")), topbvb._num(r.get("Low", ""))])
    return out


DEAL_MIN_VALUE = 1_000_000  # lei: pachetele negociate (piața DEALS) afișate la închiderea bursei


def _deals(rows: list[dict], names: dict) -> list[list]:
    """Tranzacțiile negociate (piața DEALS) peste DEAL_MIN_VALUE: [simbol, valoare, preț, volum]."""
    out = []
    for r in rows:
        if r.get("Market") != "DEALS":
            continue
        value = topbvb._num(r.get("Value", ""))
        if value >= DEAL_MIN_VALUE:
            names.setdefault(r["Symbol"], topbvb.clean_name(r.get("Name", "")))
            out.append([r["Symbol"], round(value, 2), topbvb._num(r.get("Close", "")), int(topbvb._num(r.get("Volume", "")))])
    return sorted(out, key=lambda x: -x[1])


def ensure_days(d: dict, days: list[date], fetch=topbvb.fetch_day, budget_s: float = 45.0) -> int:
    """Descarcă zilele lipsă. Întoarce câte zile cu tranzacții au fost adăugate."""
    todo = [x for x in days if x.isoformat() not in d["days"] and x.isoformat() not in d["empty"]]
    if not todo:
        return 0

    errors: list[str] = []
    LAST_ERRORS.clear()
    added, fails_in_row, t_end = 0, 0, time.time() + budget_s
    for x in todo:  # secvențial, cu pauză scurtă și limită de timp, ca rularea botului să nu întârzie
        if time.time() > t_end or fails_in_row >= 3:
            break
        rows = None
        for attempt in range(2):
            try:
                rows = fetch(x)
                if rows or _is_holiday(x.isoformat()) or x >= date.today():
                    break
                rows = None  # răspuns gol într-o zi lucrătoare: probabil refuz temporar
                if attempt == 1:
                    errors.append(f"{x}: răspuns gol")
            except Exception as exc:
                if attempt == 1:
                    errors.append(f"{x}: {str(exc)[:80]}")
            time.sleep(1.5)
        time.sleep(0.3)
        if rows is None:
            fails_in_row += 1
            continue
        fails_in_row = 0
        if rows:
            d["days"][x.isoformat()] = _rows_to_entries(rows, d["names"])
            deals = _deals(rows, d["names"])
            if deals:
                d.setdefault("deals", {})[x.isoformat()] = deals
            added += 1
        elif x < date.today():
            d["empty"].append(x.isoformat())  # sărbătoare legală fără tranzacții
    if errors:
        LAST_ERRORS[:] = errors
    return added


def backfill(d: dict, today: date, log=print, fetch=topbvb.fetch_day) -> None:
    """Completează ședințele lipsă din ultimele BACKFILL_DAYS zile (cât păstrează BVB)."""
    start = today - timedelta(days=BACKFILL_DAYS)
    missing = []
    x = today - timedelta(days=1)
    while x >= start:
        if x.weekday() < 5 and x.isoformat() not in d["days"] and x.isoformat() not in d["empty"]:
            missing.append(x)
        x -= timedelta(days=1)
    if missing:
        n = ensure_days(d, missing, fetch)
        if n or LAST_ERRORS:
            log(f"[arhivă BVB] completat: {n} ședințe noi (din {len(missing)} zile lipsă); "
                f"total {len(d['days'])} ședințe." + (f" Erori la {len(LAST_ERRORS)} zile, ex. {LAST_ERRORS[0]}" if LAST_ERRORS else ""))
    cutoff = (today - timedelta(days=HISTORY_DAYS)).isoformat()
    d["days"] = {k: v for k, v in d["days"].items() if k >= cutoff}
    d["empty"] = [k for k in d["empty"] if k >= cutoff]
    d["deals"] = {k: v for k, v in d.get("deals", {}).items() if k >= cutoff}


def daily_signals(d: dict, day: str, week52=None) -> dict:
    """Rulaj neobișnuit (din arhivă) și maxime/minime pe 52 de săptămâni (valorile oficiale BVB,
    prin funcția week52(simbol) -> (max, min)) pentru ziua `day`."""
    sessions = sorted(k for k in d["days"] if k <= day)
    res = {"highs": [], "lows": [], "volume": [], "history": len(sessions)}
    if day not in d["days"]:
        return res
    prev_sessions = sessions[:-1][-VOLUME_LOOKBACK:]
    for e in d["days"][day]:
        sym, close, ref, var, val = e[:5]
        high, low = (e[5], e[6]) if len(e) >= 7 else (close, close)
        name = d["names"].get(sym, sym)
        if len(prev_sessions) == VOLUME_LOOKBACK and val >= VOLUME_MIN_VALUE:
            vals = [next((x[4] for x in d["days"][s] if x[0] == sym), 0.0) for s in prev_sessions]
            avg = sum(vals) / len(vals)
            if avg > 0 and val >= VOLUME_MULT * avg:
                res["volume"].append({"symbol": sym, "name": name, "value": val, "mult": val / avg, "var": var})
        if week52 and val >= HIGHLOW_MIN_VALUE and high > 0:
            try:
                mx, mn = week52(sym)
            except Exception:
                continue
            if mx and high >= mx * 0.9999:
                res["highs"].append({"symbol": sym, "name": name, "close": close, "level": max(mx, high), "var": var})
            elif mn and low <= mn * 1.0001:
                res["lows"].append({"symbol": sym, "name": name, "close": close, "level": min(mn, low), "var": var})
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
