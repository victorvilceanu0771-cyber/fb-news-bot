"""Informații oficiale de la Bursa de Valori București (m.bvb.ro), citite din paginile publice:

- dividendele (Instrumente financiare → Acțiuni corporative → Info dividende);
- calendarul financiar al emitenților (Date selectate → Calendar financiar);
- rapoartele curente privind tranzacțiile conducerii (art. 19 din Regulamentul UE 596/2014, MAR).

Toate datele (sume, date, randamente) sunt preluate exact din aceste pagini; Gemini e folosit doar
pentru a citi formularele PDF ale tranzacțiilor conducerii, iar fiecare cifră extrasă trebuie să
apară în textul PDF-ului, altfel tranzacția se prezintă doar ca link la raport.
"""

from __future__ import annotations

import html as htmllib
import io
import json
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

BASE = "https://m.bvb.ro"
UA = {"User-Agent": "Mozilla/5.0 (fb-news-bot; +https://github.com/victorvilceanu0771-cyber/fb-news-bot)"}
INSIDER_FILE = Path(__file__).parent / "insider.json"
MONTHS_RO = ["ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august",
             "septembrie", "octombrie", "noiembrie", "decembrie"]
WD = ["Lun", "Mar", "Mie", "Joi", "Vin", "Sâm", "Dum"]


def get_html(path: str) -> str:
    r = requests.get(BASE + path, headers=UA, timeout=20)
    r.raise_for_status()
    return r.text


def _text(fragment: str) -> str:
    return re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


def _rows(page: str) -> list[list[str]]:
    """Celulele (HTML brut) ale primului tabel din pagină."""
    m = re.search(r"<table\b.*?</table>", page, flags=re.S | re.I)
    if not m:
        return []
    rows = []
    for tr in re.findall(r"<tr\b.*?</tr>", m.group(0), flags=re.S | re.I):
        rows.append(re.findall(r"<td\b[^>]*>(.*?)</td>", tr, flags=re.S | re.I))
    return [r for r in rows if r]


def _abs(href: str) -> str:
    href = htmllib.unescape(href)
    return href if href.startswith("http") else BASE + ("" if href.startswith("/") else "/") + href


def _num_ro(s: str) -> float | None:
    s = s.strip().replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def _date_ro(s: str) -> date | None:
    try:
        return datetime.strptime(s.strip()[:10], "%d.%m.%Y").date()
    except ValueError:
        return None


def fmt_lei(x: float, dec: int | None = None) -> str:
    if dec is None:
        dec = 2 if x >= 0.1 else 4
    s = f"{x:,.{dec}f}"
    if dec > 2:
        s = s.rstrip("0")
        if len(s.split(".")[1]) < 2:
            s += "0" * (2 - len(s.split(".")[1]))
    return s.replace(",", " ").replace(".", ",").replace(" ", ".")


def fmt_date(d: date, wd: bool = False) -> str:
    return (f"{WD[d.weekday()]} " if wd else "") + d.strftime("%d.%m")


# ---------------------------------------------------------------- zile de tranzacționare

def _orthodox_easter(y: int) -> date:
    a, b, c = y % 4, y % 7, y % 19
    d = (19 * c + 15) % 30
    e = (2 * a + 4 * b - d + 34) % 7
    month, day = divmod(d + e + 114, 31)
    return date(y, month, day + 1) + timedelta(days=13)  # calendarul iulian → gregorian


def ro_holidays(y: int) -> set[date]:
    """Sărbătorile legale din România (zile fără tranzacționare la BVB)."""
    e = _orthodox_easter(y)
    fixed = [(1, 1), (1, 2), (1, 6), (1, 7), (1, 24), (5, 1), (6, 1), (8, 15), (11, 30), (12, 1), (12, 25), (12, 26)]
    return {date(y, m, d) for m, d in fixed} | {e - timedelta(days=2), e, e + timedelta(days=1),
                                                e + timedelta(days=49), e + timedelta(days=50)}


def is_trading_day(d: date) -> bool:
    return d.weekday() < 5 and d not in ro_holidays(d.year)


def prev_trading_day(d: date) -> date:
    x = d - timedelta(days=1)
    while not is_trading_day(x):
        x -= timedelta(days=1)
    return x


# ---------------------------------------------------------------- maxime/minime pe 52 de săptămâni

def week52(symbol: str) -> tuple[float | None, float | None]:
    """„Max. 52 săptămâni” și „Min. 52 săptămâni” de pe pagina oficială a acțiunii (prețuri ajustate)."""
    page = get_html(f"/FinancialInstruments/Details/FinancialInstrumentsDetails.aspx?s={symbol}")
    txt = _text(page)
    mx = re.search(r"Max\.?\s*52\s*s[ăa]pt[ăa]m[âa]ni\s*([\d.,]+)", txt, flags=re.I)
    mn = re.search(r"Min\.?\s*52\s*s[ăa]pt[ăa]m[âa]ni\s*([\d.,]+)", txt, flags=re.I)
    time.sleep(0.3)
    return (_num_ro(mx.group(1)) if mx else None, _num_ro(mn.group(1)) if mn else None)


# ---------------------------------------------------------------- dividende

def dividends() -> list[dict]:
    rows = _rows(get_html("/FinancialInstruments/CorporateActions/InfoDividend"))
    out = []
    for c in rows:
        if len(c) < 8:
            continue
        sym = _text(re.search(r"<a\b[^>]*>(.*?)</a>", c[0], flags=re.S).group(1)) if "<a" in c[0] else _text(c[0])
        dtxt = _text(c[2])
        if "," in dtxt:
            whole, frac = dtxt.split(",", 1)
            frac = frac.rstrip("0")
            dtxt = f"{whole},{frac.ljust(2, '0')}"
        out.append({"symbol": sym, "company": _text(c[1]), "dividend": _num_ro(_text(c[2])),
                    "dividend_txt": dtxt, "divy": _num_ro(_text(c[3])) if _text(c[3]) else None,
                    "ex": _date_ro(_text(c[4])), "pay": _date_ro(_text(c[5])), "year": _text(c[6]),
                    "record": _date_ro(_text(c[7]))})
    return [x for x in out if x["symbol"] and x["dividend"] and x["ex"]]


def _company(name: str) -> str:
    n = re.sub(r"\s*\b(S\.?\s?A\.?|SA)\b\.?(\s+[A-ZĂÂÎȘȚ][a-zăâîșț]+)?\s*$", "", name.strip(), flags=re.I)
    return n.strip(" .-") or name


def _yield_line(x: dict, closes) -> str:
    lc = closes(x["symbol"]) if closes else None
    if lc and lc[1] > 0:
        y = x["dividend"] / lc[1] * 100
        return f"randament {y:.2f}% la închiderea din {date.fromisoformat(lc[0]).strftime('%d.%m')} ({fmt_lei(lc[1])} lei)".replace(".", ",", 1)
    if x.get("divy"):
        return f"randament {str(x['divy']).replace('.', ',')}% (calculat de BVB)"
    return ""


def dividend_week_post(today: date, closes=None) -> str | None:
    """Dividendele cu data ex în săptămâna curentă (luni–vineri)."""
    monday = today - timedelta(days=today.weekday())
    friday = monday + timedelta(days=4)
    items = sorted([x for x in dividends() if monday <= x["ex"] <= friday], key=lambda x: (x["ex"], x["symbol"]))
    if not items:
        return None
    lines = [f"💰 Dividende la BVB – săptămâna {monday.strftime('%d.%m')}–{friday.strftime('%d.%m.%Y')}", "",
             "Acțiunile care intră în perioada ex-dividend săptămâna aceasta (dividend brut pe acțiune):", ""]
    for x in items:
        y = _yield_line(x, closes)
        lines += [f"• {x['symbol']} ({_company(x['company'])}): {x['dividend_txt']} lei/acțiune"
                  + (f", {y}" if y else ""),
                  f"   ultima zi cu drept: {fmt_date(prev_trading_day(x['ex']), True)} · data ex: {fmt_date(x['ex'], True)}"
                  f" · înregistrare: {fmt_date(x['record'])}" + (f" · plata: {x['pay'].strftime('%d.%m.%Y')}" if x["pay"] else "")]
    lines += ["", "ℹ️ Pentru a primi dividendul, acțiunile trebuie cumpărate cel târziu în ultima zi cu drept "
              "(decontare T+2). În ziua ex, prețul se ajustează de obicei aproximativ cu valoarea dividendului.", "",
              "📰 Sursa: Bursa de Valori București (bvb.ro) – Info dividende", "", "#dividende #BVB"]
    return "\n".join(lines)


def last_cum_post(today: date, closes=None) -> str | None:
    """Dacă azi este ultima zi cu drept la dividend pentru unele acțiuni (data ex = următoarea zi de tranzacționare)."""
    if not is_trading_day(today):
        return None
    items = sorted([x for x in dividends() if prev_trading_day(x["ex"]) == today], key=lambda x: x["symbol"])
    if not items:
        return None
    lines = [f"⏰ Azi, {today.strftime('%d.%m.%Y')}, este ultima zi cu drept la dividend pentru:", ""]
    for x in items:
        y = _yield_line(x, closes)
        lines.append(f"• {x['symbol']} ({_company(x['company'])}): dividend brut {x['dividend_txt']} lei/acțiune"
                     + (f", {y}" if y else "") + (f"; plata pe {x['pay'].strftime('%d.%m.%Y')}" if x["pay"] else ""))
    lines += ["", f"De mâine ({fmt_date(items[0]['ex'], True)}), acțiunile se tranzacționează fără dreptul la acest dividend "
              "(data ex-dividend), iar data de înregistrare este "
              f"{items[0]['record'].strftime('%d.%m.%Y') if len({i['record'] for i in items}) == 1 else 'cea comunicată de fiecare emitent'}.",
              "", "📰 Sursa: Bursa de Valori București (bvb.ro) – Info dividende", "", "#dividende #BVB"]
    return "\n".join(lines)


# ---------------------------------------------------------------- calendarul financiar al emitenților

def financial_calendar() -> list[dict]:
    page = get_html("/FinancialInstruments/SelectedData/FinancialCalendar")
    out = []
    for c in _rows(page):
        cell = c[0]
        dm = re.search(r"evDate[^>]*>(.*?)<", cell, flags=re.S)
        sm = re.search(r"<strong>(.*?)</strong>", cell, flags=re.S)
        em = re.search(r"<p>(.*?)</p>", cell, flags=re.S)
        if not (dm and sm and em):
            continue
        parts = _text(dm.group(1)).split()
        try:
            d = date(int(parts[2]), [m.lower() for m in MONTHS_RO].index(parts[1].lower()) + 1, int(parts[0]))
        except (ValueError, IndexError):
            continue
        after = re.search(r"</a>\s*-\s*(.*?)<p>", cell, flags=re.S)
        out.append({"date": d, "symbol": _text(sm.group(1)), "company": _text(after.group(1)) if after else "",
                    "event": _text(em.group(1))})
    return out


def calendar_section(monday: date) -> list[str]:
    """Liniile pentru „Calendarul săptămânii”: evenimentele emitenților BVB din săptămâna monday..duminică."""
    sunday = monday + timedelta(days=6)
    ev = sorted([e for e in financial_calendar() if monday <= e["date"] <= sunday], key=lambda e: (e["date"], e["symbol"]))
    if not ev:
        return []
    lines = ["🏢 Emitenții BVB (calendarul financiar publicat la BVB):"]
    for e in ev[:20]:
        lines.append(f"• {fmt_date(e['date'], True)} – {e['symbol']} ({_company(e['company'])}): {e['event']}")
    if len(ev) > 20:
        lines.append(f"• … și încă {len(ev) - 20} evenimente (lista completă pe bvb.ro)")
    lines.append("Sursa: Bursa de Valori București (bvb.ro) – Calendar financiar")
    return lines


# ---------------------------------------------------------------- tranzacțiile conducerii (art. 19 MAR)

def load_insider() -> dict:
    try:
        return json.loads(INSIDER_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_insider(d: dict) -> None:
    cutoff = time.time() - 40 * 86400
    d = {k: v for k, v in d.items() if v.get("ts", 0) >= cutoff}
    INSIDER_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def collect_insider(log=print) -> int:
    """Adaugă în insider.json rapoartele curente noi despre tranzacțiile conducerii."""
    page = get_html("/FinancialInstruments/SelectedData/CurrentReports")
    d = load_insider()
    new = 0
    for c in _rows(page):
        if len(c) < 6:
            continue
        desc = _text(c[2])
        if not re.search(r"art\.?\s*19|tranzac\w* (management|conducere|persoan)|PDMR|persoane (cu|care exercit)", desc, flags=re.I):
            continue
        row = " ".join(c)
        link = re.search(r"""href=["']?([^"'\s>]*NewsItem[^"'\s>]*)""", row, flags=re.I)
        key = link.group(1) if link else f"{_text(c[0])}|{_text(c[3])}|{desc}"
        if key in d:
            continue
        sym = _text(re.search(r"<b>(.*?)</b>", c[0], flags=re.S).group(1)) if "<b>" in c[0] else _text(c[0])[:6]
        hrefs = re.findall(r"""href=["']?([^"'\s>]+\.pdf)""", row, flags=re.I)
        pdfs = [(h.rsplit("/", 1)[-1], h) for h in dict.fromkeys(hrefs)]
        ro = [h for t, h in pdfs if re.search(r"(^|[_-])RO[_-]|raport", t, flags=re.I)]
        dt = _text(c[3])
        try:
            ts = datetime.strptime(dt, "%d.%m.%Y %H:%M").timestamp()
        except ValueError:
            ts = time.time()
        d[key] = {"symbol": sym, "company": _text(c[1]), "desc": desc, "date": dt[:10], "ts": ts,
                  "pdf": _abs(ro[0] if ro else pdfs[0][1]) if pdfs else "",
                  "url": _abs(link.group(1)) if link else ""}
        new += 1
    if new:
        save_insider(d)
        log(f"[conducere] {new} rapoarte noi despre tranzacțiile conducerii.")
    return new


_NUM = re.compile(r"\d+(?:[.,\s]\d{3})*(?:[.,]\d+)?")


def _parse_num(core: str) -> tuple[float, int] | None:
    """(valoare, nr. zecimale) pentru 10.000 / 10,000 / 10 000 / 0,85 / 0.85 / 2,500.50."""
    c = core.replace(" ", "").replace("\u00a0", "")
    seps = [i for i, ch in enumerate(c) if ch in ".,"]
    if not seps:
        return (float(c), 0) if c.isdigit() else None
    last = seps[-1]
    tail = c[last + 1:]
    # un singur separator urmat de exact 3 cifre = separator de mii (10.000), altfel zecimal
    if len(seps) == 1 and len(tail) == 3 and c[last] == "." and len(c[:last]) <= 3 and c[:last] != "0":
        return float(c.replace(".", "")), 0
    if len(seps) > 1 and len({c[i] for i in seps}) == 1:
        return float(c.replace(c[last], "")), 0  # 1.000.000
    intpart = re.sub(r"[.,]", "", c[:last])
    try:
        return float(f"{intpart}.{tail}"), len(tail)
    except ValueError:
        return None


def _digits_variants(x) -> set[str]:
    """Formele în care un număr poate apărea în PDF, cu cel puțin aceleași zecimale ca originalul."""
    core = re.sub(r"[^\d.,\s]", "", str(x)).strip()
    p = _parse_num(core) if core else None
    if not p:
        return set()
    v, dec0 = p
    out = set()
    for dec in range(dec0, dec0 + 5):
        t = f"{v:,.{dec}f}"
        out |= {t, t.replace(",", ""), t.replace(",", " "), t.replace(",", "#").replace(".", ",").replace("#", "."),
                t.replace(",", "").replace(".", ","), t.replace(",", " ").replace(".", ",")}
    return out


def number_in_text(x, text: str) -> bool:
    flat = re.sub(r"[ \u00a0]+", " ", text)
    return any(re.search(rf"(?<![\d.,]){re.escape(v)}(?![\d])", flat) for v in _digits_variants(x) if v)


def pdf_text(data: bytes) -> str:
    try:
        from pypdf import PdfReader
        return "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages)
    except Exception:
        return ""


INSIDER_PROMPT = """Ești un asistent care citește formulare oficiale de notificare a tranzacțiilor efectuate de persoane cu
responsabilități de conducere (art. 19 MAR) la o companie listată la Bursa de Valori București.
Extrage DOAR ce scrie în document, fără să deduci nimic. Răspunde cu JSON:
{"tranzactii": [{"functie": "funcția persoanei, în română, ex. membru CA, director general, persoană strâns legată de un membru CA",
                 "tip": "cumpărare" | "vânzare" | "altele",
                 "instrument": "acțiuni" | "obligațiuni" | "altele",
                 "cantitate": "numărul de instrumente exact cum apare în document",
                 "pret": "prețul unitar exact cum apare în document (fără monedă)",
                 "moneda": "RON" | "EUR" | ...,
                 "data": "data tranzacției, ZZ.LL.AAAA"}]}
Dacă sunt mai multe tranzacții agregate, folosește volumul agregat și prețul mediu din secțiunea de informații agregate.
Dacă documentul nu conține o tranzacție, întoarce {"tranzactii": []}. Nu include numele persoanelor."""


def role_label(raw: str) -> str:
    """Funcția, redusă la o categorie standard (fără nume de persoane sau firme)."""
    r = (raw or "").lower()
    if re.search(r"strâns|strans|legat|asociat|apropiat|closely", r):
        return "persoană strâns legată de un membru al conducerii"
    if re.search(r"președinte|presedinte|chairman", r) and re.search(r"consiliu|ca\b|board|supraveghere", r):
        return "președintele Consiliului" + (" de Supraveghere" if "supraveghere" in r else " de Administrație")
    if re.search(r"director general|ceo|chief executive|director executiv", r):
        return "director general"
    if re.search(r"financiar|cfo", r):
        return "director financiar"
    if re.search(r"supraveghere", r):
        return "membru al Consiliului de Supraveghere"
    if re.search(r"administrator|consiliu|membru ca|board", r):
        return "membru al Consiliului de Administrație"
    if re.search(r"director|manager|directorat", r):
        return "director"
    return "persoană cu funcție de conducere"


def insider_details(item: dict, gemini_pdf, log=print) -> list[dict] | None:
    """Tranzacțiile din PDF, cu cantitatea și prețul verificate în textul PDF-ului. None = nu se pot verifica."""
    if not item.get("pdf") or not gemini_pdf:
        return None
    try:
        r = requests.get(item["pdf"], headers=UA, timeout=60)
        r.raise_for_status()
        data = r.content
    except Exception as exc:
        log(f"[conducere] {item['symbol']}: PDF-ul nu a putut fi descărcat ({exc}).")
        return None
    text = pdf_text(data)
    if len(text) < 200:
        log(f"[conducere] {item['symbol']}: PDF fără text (scanat), cifrele nu se pot verifica.")
        return None
    try:
        res = gemini_pdf(data, INSIDER_PROMPT)
    except Exception as exc:
        log(f"[conducere] {item['symbol']}: Gemini nu a citit PDF-ul ({exc}).")
        return None
    out = []
    for t in (res or {}).get("tranzactii", [])[:6]:
        if not (t.get("cantitate") and t.get("pret")):
            continue
        if not (number_in_text(t["cantitate"], text) and number_in_text(t["pret"], text)):
            log(f"[conducere] {item['symbol']}: cantitatea {t['cantitate']} sau prețul {t['pret']} nu apar în PDF.")
            return None  # o cifră nu se regăsește în document: nu riscăm
        if t.get("tip") not in ("cumpărare", "vânzare", "altele"):
            t["tip"] = "altele"
        out.append(t)
    return out


def insider_week_post(today: date, gemini_pdf=None, log=print) -> str | None:
    """Rezumatul săptămânii trecute (luni–duminică) al tranzacțiilor raportate de conducere."""
    end = today - timedelta(days=today.weekday() + 1) if today.weekday() != 6 else today
    start = end - timedelta(days=6)
    d = load_insider()
    items = [v for v in d.values() if start <= (_date_ro(v["date"]) or date.min) <= end]
    if not items:
        return None
    # un raport cu mai multe instrumente (ex. acțiuni + obligațiuni) apare de mai multe ori: îl păstrăm o dată
    seen, uniq = set(), []
    items = list({(v["company"], v["date"], v.get("pdf", "").rsplit("_", 1)[-1] or v["ts"]): v for v in items}.values())
    for v in sorted(items, key=lambda v: (v["company"], v["ts"])):
        k = v.get("pdf") or v.get("url") or f"{v['symbol']}|{v['date']}|{v['desc']}|{v['ts']}"
        if k in seen:
            continue
        seen.add(k)
        uniq.append(v)
    lines = [f"👔 Tranzacțiile conducerii la companiile de pe BVB – {start.strftime('%d.%m')}–{end.strftime('%d.%m.%Y')}", "",
             "Ce au raportat persoanele cu funcții de conducere (și persoanele strâns legate de ele), conform art. 19 "
             "din Regulamentul (UE) 596/2014:", ""]
    verified = 0
    for v in uniq[:15]:
        det = insider_details(v, gemini_pdf, log)
        head = f"• {v['symbol']} ({_company(v['company'])}), raport din {v['date'][:5]}"
        if det:
            verified += 1
            parts = []
            for t in det:
                qty, price = t["cantitate"], t["pret"]
                parts.append(f"{role_label(t.get('functie', ''))}: {t['tip']} {qty} "
                             f"{t.get('instrument') or 'instrumente'} la {price} {t.get('moneda') or 'RON'}"
                             + (f" ({t['data']})" if t.get("data") else ""))
            lines.append(head + ":\n   " + "\n   ".join(parts))
        else:
            lines.append(head + f" – detalii în raport: {v.get('pdf') or v.get('url') or BASE + '/FinancialInstruments/SelectedData/CurrentReports'}")
    if len(uniq) > 15:
        lines.append(f"• … și încă {len(uniq) - 15} rapoarte (lista completă pe bvb.ro → Rapoarte curente)")
    log(f"[conducere] {len(uniq)} rapoarte, {verified} cu detalii verificate în PDF.")
    lines += ["", "ℹ️ Tranzacțiile conducerii sunt informații publice obligatorii. Ele nu indică, singure, "
              "evoluția viitoare a prețului.", "",
              "📰 Sursa: Bursa de Valori București (bvb.ro) – rapoarte curente ale emitenților", "",
              "#BVB #tranzactiiconducere"]
    return "\n".join(lines)


# ---------------------------------------------------------------- agenda emitenților (duminică seara)

def week_agenda_post(monday: date, extra_events: list[dict] | None = None) -> str | None:
    """Agenda emitenților BVB pentru săptămâna care începe luni: calendarul financiar publicat la BVB,
    datele ex-dividend și plățile de dividende, plus AGA-urile convocate (din rapoartele curente)."""
    sunday = monday + timedelta(days=6)
    ev = [dict(e, src="cal") for e in financial_calendar() if monday <= e["date"] <= sunday]
    for x in dividends():
        if monday <= x["ex"] <= sunday:
            ev.append({"date": prev_trading_day(x["ex"]), "symbol": x["symbol"], "company": x["company"],
                       "event": f"ultima zi cu drept la dividend ({x['dividend_txt']} lei brut/acțiune; data ex "
                                f"{x['ex'].strftime('%d.%m')})", "src": "div"})
        if x.get("pay") and monday <= x["pay"] <= sunday:
            ev.append({"date": x["pay"], "symbol": x["symbol"], "company": x["company"],
                       "event": f"plata dividendului ({x['dividend_txt']} lei brut/acțiune)", "src": "div"})
    for e in extra_events or []:
        if monday <= e["date"] <= sunday:
            ev.append(dict(e, src="aga"))
    seen, uniq = set(), []
    for e in sorted(ev, key=lambda e: (e["date"], e["symbol"], e["event"])):
        k = (e["date"], e["symbol"], e["event"][:40].lower())
        if k not in seen and monday <= e["date"] <= sunday:
            seen.add(k)
            uniq.append(e)
    if not uniq:
        return None
    lines = [f"🗓️ Agenda emitenților BVB – săptămâna {monday.strftime('%d.%m')}–{(monday + timedelta(days=4)).strftime('%d.%m.%Y')}",
             "", "Rezultate financiare, adunări generale și dividende anunțate pentru săptămâna care vine:", ""]
    cur = None
    for e in uniq[:30]:
        if e["date"] != cur:
            cur = e["date"]
            lines.append(f"📌 {['Luni', 'Marți', 'Miercuri', 'Joi', 'Vineri', 'Sâmbătă', 'Duminică'][cur.weekday()]}, "
                         f"{cur.strftime('%d.%m')}")
        lines.append(f"• {e['symbol']} ({_company(e['company'])}): {e['event']}")
    if len(uniq) > 30:
        lines.append(f"• … și încă {len(uniq) - 30} evenimente (lista completă pe bvb.ro)")
    lines += ["", "📰 Sursa: Bursa de Valori București (bvb.ro) – calendarul financiar, info dividende și rapoartele "
              "curente ale emitenților", "", "#BVB #calendar #dividende"]
    return "\n".join(lines)
