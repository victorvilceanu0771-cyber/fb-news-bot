"""„Cifrele lunii”: o imagine cu evoluția indicilor BVB și a cursului EUR/RON, publicată în prima zi
de tranzacționare a lunii.

Surse:
- indicii BVB: pagina oficială „Performanța indicilor” (m.bvb.ro), coloanele „1 lună” și „Anul curent”,
  calculate de BVB la ultima închidere;
- cursul EUR/RON: cursurile de referință BNR (fișierul anual XML al BNR; dacă nu e accesibil, cursurile
  salvate zilnic de bot în bnr_eur.json).

Dobânda de politică monetară, IRCC și inflația nu sunt incluse: site-urile BNR și INS nu pot fi citite
automat de bot, iar regula este ca fiecare cifră să vină direct din sursa oficială.
"""

from __future__ import annotations

import io
import json
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from pathlib import Path

import requests

import bvbinfo

INDICES = ["BET", "BET-TR", "BET-FI", "BET-NG", "BET-BK"]
EUR_FILE = Path(__file__).parent / "bnr_eur.json"
MONTHS = bvbinfo.MONTHS_RO


def indices_performance() -> dict[str, dict]:
    rows = bvbinfo._rows(bvbinfo.get_html("/FinancialInstruments/Indices/IndicesPerformance"))
    out = {}
    for c in rows:
        cells = [bvbinfo._text(x) for x in c]
        if len(cells) >= 7 and cells[0] in INDICES:
            out[cells[0]] = {"day": bvbinfo._num_ro(cells[1]), "week": bvbinfo._num_ro(cells[2]),
                             "month": bvbinfo._num_ro(cells[3]), "m6": bvbinfo._num_ro(cells[4]),
                             "year": bvbinfo._num_ro(cells[5]), "ytd": bvbinfo._num_ro(cells[6])}
    return out


def remember_eur(rates_date: str, eur: float) -> None:
    """Apelat zilnic din postarea BNR: păstrează cursul EUR pentru calculul lunar."""
    try:
        d = json.loads(EUR_FILE.read_text(encoding="utf-8"))
    except Exception:
        d = {}
    d[rates_date] = eur
    keep = sorted(d)[-500:]
    EUR_FILE.write_text(json.dumps({k: d[k] for k in keep}, indent=0), encoding="utf-8")


def eur_series(year: int) -> dict[str, float]:
    out: dict[str, float] = {}
    for y in (year - 1, year):
        for url in (f"https://curs.bnr.ro/files/xml/years/nbrfxrates{y}.xml",
                    f"https://www.bnr.ro/files/xml/years/nbrfxrates{y}.xml"):
            try:
                r = requests.get(url, timeout=30, headers={"User-Agent": "Mozilla/5.0"})
                r.raise_for_status()
                root = ET.fromstring(r.content)
                for cube in root.iter():
                    if cube.tag.endswith("Cube") and cube.get("date"):
                        for rate in cube:
                            if rate.get("currency") == "EUR":
                                out[cube.get("date")] = float(rate.text)
                break
            except Exception:
                continue
    if not out:
        try:
            out = {k: float(v) for k, v in json.loads(EUR_FILE.read_text(encoding="utf-8")).items()}
        except Exception:
            out = {}
    return out


def eur_month(today: date) -> dict | None:
    """Cursul EUR la sfârșitul lunii trecute față de sfârșitul lunii dinainte."""
    first = today.replace(day=1)
    prev_end = first - timedelta(days=1)
    prev2_end = prev_end.replace(day=1) - timedelta(days=1)
    s = eur_series(today.year)
    a = [k for k in s if k <= prev2_end.isoformat()]
    b = [k for k in s if prev_end.replace(day=1).isoformat() <= k <= prev_end.isoformat()]
    if not a or not b:
        return None
    ka, kb = max(a), max(b)
    if ka < (prev2_end - timedelta(days=10)).isoformat():
        return None
    return {"from_date": ka, "from": s[ka], "to_date": kb, "to": s[kb], "pct": (s[kb] / s[ka] - 1) * 100}


def _ro(x: float, dec: int = 2, sign: bool = True) -> str:
    s = f"{x:+.{dec}f}" if sign else f"{x:.{dec}f}"
    return s.replace(".", ",")


def render(perf: dict, eur: dict | None, month_label: str, close_label: str) -> bytes:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    names = [n for n in INDICES if n in perf and perf[n]["month"] is not None]
    bg, ink, mute, up, down = "#0f1720", "#f2f4f7", "#9aa5b1", "#22c55e", "#ef4444"
    fig = plt.figure(figsize=(10.8, 10.8), dpi=100, facecolor=bg)
    fig.text(0.06, 0.93, "Cifrele lunii", color=ink, fontsize=38, fontweight="bold")
    fig.text(0.06, 0.885, f"Bursa de Valori București · {month_label}", color=mute, fontsize=19)
    ys = list(range(len(names)))[::-1]
    top, height = 0.30, 0.50
    for i, n in enumerate(names):  # coloana cu numele indicilor
        y = top + height * (ys[i] + 0.5) / len(names)
        fig.text(0.06, y, n, color=ink, fontsize=18, fontweight="bold", va="center")
    for col, (key, title) in enumerate((("month", "Ultima lună"), ("ytd", "De la începutul anului"))):
        ax = fig.add_axes([0.25 + col * 0.38, top, 0.33, height], facecolor=bg)
        vals = [perf[n][key] or 0.0 for n in names]
        lo, hi = min(0.0, min(vals)), max(0.0, max(vals))
        span = (hi - lo) or 1.0
        ax.set_xlim(lo - (span * 0.55 if lo < 0 else span * 0.02), hi + (span * 0.55 if hi > 0 else span * 0.02))
        ax.set_ylim(-0.5, len(names) - 0.5)
        ax.barh(ys, vals, color=[up if v >= 0 else down for v in vals], height=0.6)
        ax.axvline(0, color=mute, lw=1)
        for y, v in zip(ys, vals):
            pad = span * 0.04
            ax.text(v + (pad if v >= 0 else -pad), y, _ro(v) + "%", va="center",
                    ha="left" if v >= 0 else "right", color=ink, fontsize=16, fontweight="bold")
        ax.set_yticks([])
        ax.set_xticks([])
        for sp in ax.spines.values():
            sp.set_visible(False)
        fig.text(0.25 + col * 0.38, top + height + 0.02, title, color=ink, fontsize=19)
    if eur:
        arrow = "▲" if eur["pct"] > 0 else "▼" if eur["pct"] < 0 else "■"
        fig.text(0.06, 0.20, "Cursul BNR EUR/RON", color=mute, fontsize=18)
        fig.text(0.06, 0.145, f"{_ro(eur['to'], 4, False)} lei  {arrow} {_ro(eur['pct'])}% față de "
                 f"{date.fromisoformat(eur['from_date']).strftime('%d.%m.%Y')} ({_ro(eur['from'], 4, False)} lei)",
                 color=ink, fontsize=21, fontweight="bold")
    fig.text(0.06, 0.06, f"Indici: calcul BVB la {close_label}. Curs: Banca Națională a României.",
             color=mute, fontsize=13)
    fig.text(0.06, 0.035, "Informație cu caracter general, nu reprezintă recomandare de investiții.", color=mute, fontsize=13)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=bg)
    plt.close(fig)
    return buf.getvalue()


def build(today: date) -> tuple[bytes, str] | None:
    perf = indices_performance()
    if "BET" not in perf or perf["BET"]["month"] is None:
        return None
    prev = today.replace(day=1) - timedelta(days=1)
    month_label = f"{MONTHS[prev.month - 1]} {prev.year}"
    close_label = f"închiderea din {bvbinfo.prev_trading_day(today).strftime('%d.%m.%Y')}"
    eur = eur_month(today)
    img = render(perf, eur, month_label, close_label)
    ytd_ok = today.month != 1  # în ianuarie, „anul curent” abia a început
    lines = [f"📊 Cifrele lunii – {month_label}", ""]
    for n in INDICES:
        if n in perf and perf[n]["month"] is not None:
            lines.append(f"• {n}: {_ro(perf[n]['month'])}% în ultima lună"
                         + (f", {_ro(perf[n]['ytd'])}% de la începutul anului" if ytd_ok and perf[n]["ytd"] is not None else ""))
    if eur:
        lines.append(f"• EUR/RON (BNR): {_ro(eur['to'], 4, False)} lei pe {date.fromisoformat(eur['to_date']).strftime('%d.%m')}, "
                     f"{_ro(eur['pct'])}% față de {date.fromisoformat(eur['from_date']).strftime('%d.%m')}")
    lines += ["", f"ℹ️ Variațiile indicilor sunt cele calculate de BVB la {close_label} („1 lună” și „anul curent”). "
              "BET-TR include dividendele reinvestite.", "",
              "📰 Surse: Bursa de Valori București (bvb.ro) – Performanța indicilor; Banca Națională a României (bnr.ro) – "
              "cursul de referință", "", "#BVB #BET #cifrelelunii"]
    return img, "\n".join(lines)


def first_trading_day_of_month(d: date) -> bool:
    x = d.replace(day=1)
    while not bvbinfo.is_trading_day(x):
        x += timedelta(days=1)
    return x == d


# ---------------------------------------------------------------- bilanțul anului (31 decembrie)

YEAR_INDICES = ["BET", "BET-TR", "BET-FI", "BET-NG", "BET-BK"]


def eur_year(year: int) -> dict | None:
    """Cursul EUR/RON BNR: ultimul curs din anul trecut față de ultimul curs publicat în anul curent."""
    s = eur_series(year)
    a = [k for k in s if k.startswith(str(year - 1))]
    b = [k for k in s if k.startswith(str(year))]
    if not a or not b:
        return None
    ka, kb = max(a), max(b)
    return {"from_date": ka, "from": s[ka], "to_date": kb, "to": s[kb], "pct": (s[kb] / s[ka] - 1) * 100}


def year_post(today: date) -> tuple[str, bytes | None] | None:
    """Bilanțul anului: evoluția indicilor BVB de la începutul anului (coloana „Anul curent” calculată de BVB)
    și a cursului EUR/RON BNR. Doar cifre din surse oficiale, fără nimic despre anul următor."""
    import grafice
    perf = indices_performance()
    rows = [(n, perf[n]["ytd"]) for n in YEAR_INDICES if n in perf and perf[n].get("ytd") is not None]
    if len(rows) < 3:
        return None
    eur = eur_year(today.year)
    y = today.year
    lines = [f"🎆 Bilanțul anului {y} la Bursa de Valori București", "",
             f"Evoluția indicilor BVB de la începutul anului {y}, la ultima închidere:", ""]
    for n, v in rows:
        lines.append(f"{'▲' if v > 0 else '▼' if v < 0 else '■'} {n}: {_ro(v)}%")
    if eur:
        d0 = date.fromisoformat(eur["from_date"]).strftime("%d.%m.%Y")
        d1 = date.fromisoformat(eur["to_date"]).strftime("%d.%m.%Y")
        lines += ["", f"💶 Cursul EUR/RON BNR: {_ro(eur['to'], 4, False)} lei ({d1}), față de "
                      f"{_ro(eur['from'], 4, False)} lei ({d0}) – {_ro(eur['pct'])}%."]
    lines += ["", "ℹ️ BET-TR include și dividendele reinvestite; BET măsoară doar prețurile.",
              "", "📰 Sursa: Bursa de Valori București – performanța indicilor (coloana „Anul curent”); "
              "cursul EUR: Banca Națională a României", "", "💬 Cum a fost anul bursier pentru tine? Spune-ne în comentarii.",
              "", f"#BVB #bilant{y} #bursa"]
    try:
        image = grafice.bars(f"Anul {y} la BVB", "Evoluția indicilor de la începutul anului",
                             sorted(rows, key=lambda r: -r[1]), "Sursa: Bursa de Valori București – performanța indicilor")
    except Exception:
        image = None
    return "\n".join(lines), image
