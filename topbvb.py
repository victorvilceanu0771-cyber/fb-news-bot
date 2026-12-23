"""Topul săptămânal BVB: cele mai mari 5 creșteri și 5 scăderi ale acțiunilor de pe piața reglementată.

Datele vin din sumarele zilnice de tranzacționare publicate de Bursa de Valori București
(m.bvb.ro → Sumare tranzacționare → „Descărcare rapidă”, un CSV cu toate simbolurile zilei).

Variația săptămânală se obține înlănțuind variațiile zilnice oficiale BVB (închidere față de prețul
de referință): (1 + v1) × (1 + v2) × … − 1. Prima zi a săptămânii se raportează deci la închiderea
din săptămâna anterioară, iar ajustările pe care BVB le face prețului de referință sunt preluate.

Filtre: doar piața reglementată (REGS), fără fonduri/ETF-uri, și doar acțiunile cu un rulaj de cel
puțin MIN_VALUE lei în săptămână (ca titlurile cu 2–3 tranzacții mici să nu domine topul).
"""

from __future__ import annotations

import csv
import io
import re
from datetime import date, timedelta

import requests

URL = "https://m.bvb.ro/TradingAndStatistics/Trading/HistoricalTradingInfo.ashx?day={:%Y%m%d}"
UA = {"User-Agent": "Mozilla/5.0 (fb-news-bot; +https://github.com/victorvilceanu0771-cyber/fb-news-bot)"}
MIN_VALUE = 100_000  # lei, rulaj minim în săptămână
TOP_N = 5
MONTHS = ["ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august",
          "septembrie", "octombrie", "noiembrie", "decembrie"]


def _num(x: str) -> float:
    return float(x.replace(",", "")) if x else 0.0


def fetch_day(d: date) -> list[dict]:
    """Rândurile zilei d (listă goală în zilele fără tranzacționare)."""
    r = requests.get(URL.format(d), headers=UA, timeout=15)
    r.raise_for_status()
    text = r.content.decode("utf-8-sig", errors="replace").strip()
    if not text:
        return []
    return list(csv.DictReader(io.StringIO(text)))


def is_share(row: dict) -> bool:
    if row.get("Market") != "REGS":
        return False
    sym, name = row.get("Symbol", ""), row.get("Name", "").upper()
    return not (sym.endswith("ETF") or "FONDUL DESCHIS" in name or "FOND DESCHIS" in name)


def clean_name(name: str) -> str:
    n = re.sub(r"\s*[-–]?\s*\b(S\.?\s?A\.?|SA)\b\.?\s*(BUCURESTI|Bucuresti)?\s*$", "", name.strip(), flags=re.I)
    return n.strip(" .-") or name


def week_bounds(today: date) -> tuple[date, date]:
    """Luni–vineri ale ultimei săptămâni încheiate (sâmbăta/duminica: săptămâna curentă)."""
    friday = today - timedelta(days=(today.weekday() - 4) % 7)
    if friday == today and today.weekday() == 4:
        friday -= timedelta(days=7)  # vineri, săptămâna nu e încă încheiată
    return friday - timedelta(days=4), friday


def compute(days: dict[date, list[dict]], prev: list[dict] | None = None) -> dict:
    """days = {zi: rânduri din săptămână}; prev = rândurile ultimei zile de tranzacționare dinainte.
    Variația = închidere finală / închiderea anterioară − 1 (exact). Dacă BVB a ajustat între timp prețul
    de referință (split, majorare etc.), cele două metode diferă cu peste 1 punct și folosim
    variația înlănțuită din datele oficiale BVB."""
    prev_close = {r["Symbol"]: _num(r["Close"]) for r in (prev or []) if is_share(r) and _num(r["Close"]) > 0}
    stats: dict[str, dict] = {}
    for d in sorted(days):
        for row in days[d]:
            if not is_share(row):
                continue
            s = stats.setdefault(row["Symbol"], {"symbol": row["Symbol"], "name": clean_name(row["Name"]),
                                                 "factor": 1.0, "value": 0.0, "days": 0})
            s["factor"] *= 1 + _num(row["Var (%)"]) / 100
            s["value"] += _num(row["Value"])
            s["days"] += 1
            s["close"] = _num(row["Close"])
    out = []
    for s in stats.values():
        chained = (s["factor"] - 1) * 100
        pc = prev_close.get(s["symbol"])
        direct = (s["close"] / pc - 1) * 100 if pc else None
        s["pct"] = round(direct if direct is not None and abs(direct - chained) < 1 else chained, 2)
        out.append(s)
    return {"all": out, "liquid": [s for s in out if s["value"] >= MIN_VALUE]}


def _fmt_pct(p: float) -> str:
    return ("+" if p > 0 else "") + f"{p:.2f}".replace(".", ",") + "%"


def _fmt_price(p: float) -> str:
    s = f"{p:,.4f}".rstrip("0").rstrip(".")
    if "." not in s:
        s += ".00"
    elif len(s.split(".")[1]) == 1:
        s += "0"
    return s.replace(",", " ").replace(".", ",").replace(" ", ".")


def _period(days: list[date]) -> str:
    a, b = days[0], days[-1]
    if a.month == b.month:
        return f"{a.day}–{b.day} {MONTHS[b.month - 1]} {b.year}" if a != b else f"{b.day} {MONTHS[b.month - 1]} {b.year}"
    return f"{a.day} {MONTHS[a.month - 1]} – {b.day} {MONTHS[b.month - 1]} {b.year}"


def build(today: date | None = None, fetch=fetch_day) -> tuple[str, dict] | None:
    """Textul postării pentru ultima săptămână încheiată, sau None dacă nu sunt date suficiente."""
    monday, friday = week_bounds(today or date.today())
    days = {}
    for i in range(5):
        d = monday + timedelta(days=i)
        rows = fetch(d)
        if rows:
            days[d] = rows
    if not days:
        return None
    prev = []
    for i in range(1, 8):  # ultima zi de tranzacționare dinaintea săptămânii (sărind peste sărbători)
        prev = fetch(monday - timedelta(days=i))
        if prev:
            break
    res = compute(days, prev)
    liquid = res["liquid"]
    up = sorted([s for s in liquid if s["pct"] > 0], key=lambda s: -s["pct"])[:TOP_N]
    down = sorted([s for s in liquid if s["pct"] < 0], key=lambda s: s["pct"])[:TOP_N]
    if len(up) + len(down) < 3:
        return None
    tdays = sorted(days)

    def line(i, s):
        return f"{i}. {s['symbol']} ({s['name']}): {_fmt_pct(s['pct'])} · închidere {_fmt_price(s['close'])} lei"

    parts = [f"📊 BVB – topul săptămânii ({_period(tdays)})", "",
             "Acțiunile de pe piața reglementată a Bursei de Valori București cu cele mai mari variații de preț "
             f"în ultima săptămână ({len(tdays)} {'zi' if len(tdays) == 1 else 'zile'} de tranzacționare). "
             f"Sunt incluse doar acțiunile cu un rulaj de cel puțin {MIN_VALUE:,} lei în săptămână.".replace(",", "."), ""]
    if up:
        parts += ["📈 Cele mai mari creșteri"] + [line(i, s) for i, s in enumerate(up, 1)] + [""]
    if down:
        parts += ["📉 Cele mai mari scăderi"] + [line(i, s) for i, s in enumerate(down, 1)] + [""]
    parts += ["ℹ️ Variația compară închiderea din ultima zi de tranzacționare a săptămânii cu închiderea din "
              "săptămâna anterioară, pe baza prețurilor de închidere publicate de BVB. Nu este ajustată pentru dividende: "
              "o acțiune care a intrat în perioada ex-dividend poate apărea în scădere din acest motiv.", "",
              "📰 Sursa: Bursa de Valori București (bvb.ro) – sumarele zilnice de tranzacționare", "",
              "#BVB #bursa #topulsaptamanii"]
    meta = {"week": f"{friday.isocalendar().year}-W{friday.isocalendar().week:02d}", "days": len(tdays),
            "liquid": len(liquid), "shares": len(res["all"]), "up": up, "down": down, "period": _period(tdays)}
    return "\n".join(parts), meta
