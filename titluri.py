"""Titluri de stat pentru populație (Fidelis, Tezaur): anunțul unei oferte noi și reamintirea
din ziua dinaintea închiderii subscrierilor.

Botul urmărește știrile pe care le citește oricum din fluxurile RSS. Când apare un articol despre o
ofertă nouă Fidelis sau Tezaur, descarcă articolul, extrage cu Gemini perioada, emisiunile, dobânzile
și scadențele și publică doar dacă FIECARE cifră și dată extrasă apare în textul articolului.
Ofertele se țin în titluri.json (pentru reamintire și ca să nu se publice de două ori).
"""

from __future__ import annotations

import html as htmllib
import json
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

FILE = Path(__file__).parent / "titluri.json"
UA = {"User-Agent": "Mozilla/5.0 (compatible; fb-news-bot)"}
OFFER_RX = re.compile(r"\b(fidelis|tezaur)\b", re.I)
ACTION_RX = re.compile(r"ofert|subscri|dobân|doban|lansea|emisiun|ediți|editi|\d+(?:[.,]\d+)?\s*%", re.I)
EXCLUDE_RX = re.compile(r"debutat la tranzac|au fost listate|a atras|au atras|rezultatele ofertei|a strâns|au subscris", re.I)

PROMPT = """Citește articolul de mai jos despre o ofertă de titluri de stat pentru populație din România
(programul Fidelis sau Tezaur) și extrage DOAR ce scrie explicit în el. Răspunde cu JSON:
{"program": "Fidelis" | "Tezaur",
 "este_oferta_noua": true dacă articolul anunță o ofertă de subscriere care urmează sau e în desfășurare, altfel false,
 "data_start": "ZZ.LL.AAAA" sau "",
 "data_sfarsit": "ZZ.LL.AAAA" sau "",
 "emisiuni": [{"moneda": "lei" | "euro", "scadenta": "ex. 2 ani", "dobanda": "ex. 6,55", "nota": "ex. tranșă pentru donatorii de sânge" sau ""}],
 "fragment_perioada": "fragmentul EXACT din articol care conține perioada ofertei"}
Copiază cifrele exact ca în text. Nu completa nimic din memorie. Dacă o informație lipsește, las-o goală.

ARTICOL:
"""


def load() -> dict:
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save(d: dict) -> None:
    cutoff = (date.today() - timedelta(days=120)).isoformat()
    d = {k: v for k, v in d.items() if v.get("end", "9999") >= cutoff}
    FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def candidates(items: list[dict]) -> list[dict]:
    out = []
    for it in items:
        txt = f"{it.get('title', '')} {it.get('summary', '')}"
        if OFFER_RX.search(txt) and ACTION_RX.search(txt) and not EXCLUDE_RX.search(it.get("title", "")):
            out.append(it)
    return out


def article_text(url: str) -> str:
    r = requests.get(url, headers=UA, timeout=30)
    r.raise_for_status()
    page = re.sub(r"(?is)<(script|style|noscript|header|footer|nav)\b.*?</\1>", " ", r.text)
    paras = re.findall(r"(?is)<(?:p|li|h1|h2|h3|td)\b[^>]*>(.*?)</(?:p|li|h1|h2|h3|td)>", page)
    text = "\n".join(re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", " ", p))).strip() for p in paras)
    return re.sub(r"\n{2,}", "\n", text).strip()


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.lower().replace(" ", " "))


def _rate_in(rate: str, text: str) -> bool:
    r = rate.strip().replace("%", "").strip()
    if not re.fullmatch(r"\d+([.,]\d+)?", r):
        return False
    alts = {r, r.replace(",", "."), r.replace(".", ",")}
    t = _norm(text)
    return any(re.search(rf"(?<![\d.,]){re.escape(a)}(?![\d])", t) for a in alts)


def _date_in(dstr: str, text: str, frag: str) -> bool:
    try:
        d = datetime.strptime(dstr, "%d.%m.%Y").date()
    except ValueError:
        return False
    t = _norm(text)
    months = ["ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august", "septembrie",
              "octombrie", "noiembrie", "decembrie"]
    forms = [d.strftime("%d.%m.%Y"), f"{d.day}.{d.month:02d}", f"{d.day:02d}.{d.month:02d}",
             f"{d.day} {months[d.month - 1]}", f"{d.day:02d} {months[d.month - 1]}"]
    if any(f in t for f in forms):
        return True
    # „5 – 12 decembrie”: ziua apare în fragmentul perioadei, iar luna apare și ea
    f = _norm(frag or "")
    return bool(f) and f in t and re.search(rf"(?<!\d){d.day}(?!\d)", f) and months[d.month - 1] in f


def extract(it: dict, gemini_json, log=print) -> dict | None:
    try:
        text = article_text(it["link"])
    except Exception as exc:
        log(f"[titluri] nu am putut citi articolul ({exc}).")
        return None
    if len(text) < 300 or not OFFER_RX.search(text):
        return None
    res = gemini_json(PROMPT + text[:12000])
    if not res or not res.get("este_oferta_noua"):
        return None
    ds, de = res.get("data_start", ""), res.get("data_sfarsit", "")
    if not (ds and de and _date_in(ds, text, res.get("fragment_perioada", ""))
            and _date_in(de, text, res.get("fragment_perioada", ""))):
        log("[titluri] perioada ofertei nu se regăsește exact în articol; nu public.")
        return None
    em = [e for e in res.get("emisiuni", []) if e.get("dobanda")]
    if not em or not all(_rate_in(e["dobanda"], text) for e in em):
        log("[titluri] o dobândă extrasă nu se regăsește în articol; nu public.")
        return None
    for e in em:
        if e.get("scadenta") and not re.search(r"\d", e["scadenta"]):
            e["scadenta"] = ""
        sc = re.search(r"\d+", e.get("scadenta") or "")
        if sc and sc.group(0) not in text:
            e["scadenta"] = ""
    res["emisiuni"] = em
    res["text_len"] = len(text)
    return res


def offer_post(o: dict, source: str, domain: str, link: str) -> str:
    lines = [f"🏛️ Titluri de stat {o['program']}: ofertă nouă pentru populație", "",
             f"Perioada de subscriere: {o['data_start']} – {o['data_sfarsit']}", ""]
    for cur in ("lei", "euro"):
        em = [e for e in o["emisiuni"] if (e.get("moneda") or "").lower().startswith(cur[:2])]
        if em:
            lines.append(f"Emisiuni în {cur}:")
            for e in em:
                lines.append(f"• {e['dobanda'].replace('.', ',').rstrip('%')}% pe an"
                             + (f", scadență {e['scadenta']}" if e.get("scadenta") else "")
                             + (f" ({e['nota']})" if e.get("nota") else ""))
            lines.append("")
    lines += ["Condițiile complete (valoarea minimă, modul de subscriere, regimul fiscal) sunt în prospectul "
              "ofertei publicat de Ministerul Finanțelor.", "",
              f"📰 Sursa: {source} ({domain}), pe baza anunțului Ministerului Finanțelor", f"🔗 {link}", "",
              "#titluridestat #" + o["program"].lower()]
    return "\n".join(lines)


def reminder_post(o: dict) -> str:
    rates = sorted({e["dobanda"].replace(".", ",").rstrip("%") + "%" for e in o["emisiuni"]})
    return "\n".join([
        f"⏰ Mâine, {o['data_sfarsit']}, se închide subscrierea la titlurile de stat {o['program']}.", "",
        f"Oferta a început pe {o['data_start']}. Dobânzile anunțate: {', '.join(rates)} pe an, în funcție de "
        "monedă și scadență (detaliile în postarea despre ofertă și în prospect).", "",
        f"📰 Sursa: {o['source']} ({o['domain']}), pe baza anunțului Ministerului Finanțelor", f"🔗 {o['link']}", "",
        "#titluridestat #" + o["program"].lower()])


def run(items: list[dict], posted: list[str], publish, gemini_json, violates, disclaimer: str,
        log=print, dry_run=False, now: datetime | None = None) -> None:
    now = now or datetime.now()
    d = load()
    changed = False
    # 1) ofertă nouă
    for it in candidates(items)[:3]:
        if f"tsc:{it['key']}" in posted:
            continue
        posted.append(f"tsc:{it['key']}")  # articolul a fost analizat
        o = extract(it, gemini_json, log)
        if not o:
            continue
        try:
            end = datetime.strptime(o["data_sfarsit"], "%d.%m.%Y").date()
            start = datetime.strptime(o["data_start"], "%d.%m.%Y").date()
        except ValueError:
            continue
        key = f"{o['program'].lower()}:{start.isoformat()}"
        if key in d or end < now.date():
            continue
        src = it.get("publisher") or it.get("source", "")
        dom = it.get("domain") or re.sub(r"^www\.", "", re.sub(r"^https?://([^/]+).*$", r"\1", it["link"]))
        text = offer_post(o, src, dom, it["link"])
        bad = violates(text)
        if bad:
            log(f"[titluri] formulări de tip recomandare ({', '.join(bad)}); nu public.")
            continue
        if dry_run:
            log(f"[titluri] DRY RUN ofertă:\n{text}")
            continue
        pid = publish(f"{text}\n\n{disclaimer}", None)
        d[key] = {**o, "end": end.isoformat(), "source": src, "domain": dom, "link": it["link"], "post_id": pid}
        changed = True
        log(f"[titluri] publicat anunțul ofertei {o['program']} ({o['data_start']}–{o['data_sfarsit']}): {pid}")
    # 2) reamintire: în ziua dinaintea închiderii, după 10:00
    for key, o in d.items():
        end = date.fromisoformat(o["end"])
        rk = f"x:titluri-rem:{key}"
        if rk in posted or now.date() != end - timedelta(days=1) or now.hour < 10:
            continue
        text = reminder_post(o)
        if dry_run:
            log(f"[titluri] DRY RUN reamintire:\n{text}")
            continue
        pid = publish(f"{text}\n\n{disclaimer}", None)
        posted.append(rk)
        log(f"[titluri] publicată reamintirea pentru {key}: {pid}")
    if changed:
        save(d)
