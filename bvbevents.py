"""Evenimentele emitenților BVB din rapoartele curente: rezultate financiare, convocări AGA, oferte publice.

Fluxul: collect() citește lista de rapoarte curente de pe m.bvb.ro și păstrează în bvb_evenimente.json
rapoartele relevante (doar acțiunile din BET-Plus pentru rezultate și AGA; toate ofertele publice).
next_post() alege un singur eveniment nepublicat, extrage cifrele din PDF cu Gemini și le VERIFICĂ în textul
PDF-ului (fiecare cifră și dată trebuie să apară în document); dacă o cifră nu se regăsește, evenimentul e sărit.
Textul postării e construit de cod, nu scris liber de AI, ca să rămână strict informativ.
"""
from __future__ import annotations

import json
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import requests

import bvbinfo
from bvbinfo import BASE, UA, _abs, _company, _parse_num, _rows, _text, number_in_text, pdf_text

FILE = Path(__file__).parent / "bvb_evenimente.json"
KEEP_DAYS = 60
MAX_PER_DAY = 8          # postări de evenimente pe zi (rezultate + AGA + oferte), ca Pagina să nu fie inundată
MAX_AGE_H = 72           # un raport mai vechi de atât nu se mai publică (ex. după o pauză a botului)
INDEX_REFRESH_DAYS = 7
MONTHS_RO = ["ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august", "septembrie",
             "octombrie", "noiembrie", "decembrie"]

RESULTS_RX = re.compile(r"rezultat\w* (financiar|preliminar|trimest|semestr|anual)|raport\w* (trimestrial|semestrial|anual)"
                        r"|situa[tț]ii\w* financiare|raportare\w* (financiar|preliminar|contabil)|\bT[1-4]\b|trimestrul|"
                        r"semestrul|9 luni|nou[aă] luni|preliminar", re.I)
NOT_RESULTS_RX = re.compile(r"calendar financiar|conferin[tț]|teleconferin|webcast|prezentare|invita[tț]ie|"
                            r"disponibilitat|ra[tț]ii de|rating|convoc", re.I)


# ---------------------------------------------------------------- stare

def load() -> dict:
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
    except Exception:
        d = {}
    d.setdefault("indici", {})
    d.setdefault("events", {})
    return d


def save(d: dict) -> None:
    cutoff = time.time() - KEEP_DAYS * 86400
    d["events"] = {k: v for k, v in d["events"].items() if v.get("ts", 0) >= cutoff or v.get("pending_reminder")}
    FILE.write_text(json.dumps(d, ensure_ascii=False, indent=0), encoding="utf-8")


# ---------------------------------------------------------------- componența indicilor

INDEX_PAGE = "/FinancialInstruments/Indices/IndicesProfiles.aspx"


def _index_symbols(page: str) -> list[str]:
    tables = re.findall(r"<table\b.*?</table>", page, flags=re.S | re.I)
    best: list[str] = []
    for t in tables:
        syms = [_text(c[0]) for c in (re.findall(r"<td\b[^>]*>(.*?)</td>", tr, flags=re.S | re.I)
                                       for tr in re.findall(r"<tr\b.*?</tr>", t, flags=re.S | re.I)) if c]
        syms = [s for s in syms if re.fullmatch(r"[A-Z0-9]{1,6}", s)]
        if len(syms) > len(best):
            best = syms
    return best


def fetch_index(code: str = "BETPlus") -> list[str]:
    """Simbolurile din indice (pagina BVB „Profile indici”; indicele se alege printr-un postback ASP.NET)."""
    s = requests.Session()
    r = s.get(BASE + INDEX_PAGE, headers=UA, timeout=20)
    r.raise_for_status()
    page = r.text
    if code == "BET":
        return _index_symbols(page)
    sel = re.search(r'<select[^>]*name="([^"]+ddIndices[^"]*)"', page)
    if not sel:
        raise RuntimeError("lista de indici nu a fost găsită pe pagina BVB")
    form = dict(re.findall(r'<input[^>]*type="hidden"[^>]*name="([^"]+)"[^>]*value="([^"]*)"', page))
    form[sel.group(1)] = code
    form["__EVENTTARGET"] = sel.group(1)
    r = s.post(BASE + INDEX_PAGE, data=form, headers=UA, timeout=20)
    r.raise_for_status()
    return _index_symbols(r.text)


def universe(d: dict, today: date, log=print) -> set[str]:
    """Acțiunile din BET-Plus (reîmprospătate săptămânal; la eroare rămâne lista salvată)."""
    ix = d["indici"]
    if not ix.get("betplus") or ix.get("date", "") < (today - timedelta(days=INDEX_REFRESH_DAYS)).isoformat():
        try:
            bp = fetch_index("BETPlus")
            if len(bp) >= 30:
                ix.update(betplus=bp, date=today.isoformat())
                try:
                    ix["bet"] = fetch_index("BET")
                except Exception:
                    pass
            else:
                log(f"[evenimente BVB] componența BET-Plus pare incompletă ({len(bp)} simboluri); păstrez lista veche.")
        except Exception as exc:
            log(f"[evenimente BVB] componența BET-Plus nu a putut fi citită ({exc}).")
    return set(ix.get("betplus", []))


# ---------------------------------------------------------------- colectarea rapoartelor

def classify(desc: str, category: str) -> str | None:
    cat = category.lower()
    if ("oferte publice" in cat or re.search(r"ofert[aă]? public", desc, re.I)) \
            and re.search(r"ofert|prospect|subscri", desc, re.I) \
            and not re.search(r"rezultat|reluare|suspend|notificare|raport", desc, re.I):
        return "oferta"
    if "adunarea general" in cat and re.search(r"convoc", desc, re.I):
        return "aga"
    if RESULTS_RX.search(desc) and not NOT_RESULTS_RX.search(desc):
        return "rezultate"
    return None


def parse_reports(page: str) -> list[dict]:
    out = []
    for c in _rows(page):
        if len(c) < 5:
            continue
        sym = _text(re.search(r"<b>(.*?)</b>", c[0], flags=re.S).group(1)) if "<b>" in c[0] else _text(c[0]).split(" ")[0]
        desc, when, category = _text(c[2]), _text(c[3]), _text(c[4])
        row = " ".join(c)
        link = re.search(r"""href=["']?([^"'\s>]*NewsItem[^"'\s>]*)""", row, flags=re.I)
        pdfs = list(dict.fromkeys(re.findall(r"""href=["']?([^"'\s>]+\.pdf)""", row, flags=re.I)))
        ro = [h for h in pdfs if re.search(r"(^|[/_-])RO[_-]|raport|comunicat", h.rsplit("/", 1)[-1], flags=re.I)]
        try:
            ts = datetime.strptime(when, "%d.%m.%Y %H:%M").timestamp()
        except ValueError:
            continue
        out.append({"symbol": sym, "company": _text(c[1]), "desc": desc, "category": category, "date": when[:10],
                    "ts": ts, "url": _abs(link.group(1)) if link else "",
                    "pdf": _abs((ro or pdfs)[0]) if pdfs else "",
                    "key": link.group(1) if link else f"{sym}|{when}|{desc[:60]}"})
    return out


NEW_RAW: list[dict] = []  # rapoartele curente apărute la ultima citire, care nu devin postare pe Pagină
SEEN_MAX = 600


def collect(log=print, today: date | None = None) -> int:
    today = today or date.today()
    d = load()
    members = universe(d, today, log)
    page = bvbinfo.get_html("/FinancialInstruments/SelectedData/CurrentReports")
    new = 0
    NEW_RAW.clear()
    first = "seen" not in d  # prima citire: doar marcăm rapoartele existente, fără notificări
    seen = d.setdefault("seen", [])
    seen_set = set(seen)
    for r in parse_reports(page):
        kind = classify(r["desc"], r["category"])
        if r["key"] not in seen_set:
            seen.append(r["key"])
            seen_set.add(r["key"])
            public = kind == "oferta" or (kind in ("rezultate", "aga") and r["symbol"] in members)
            if not first and not public:
                NEW_RAW.append(r)
        if not kind or r["key"] in d["events"]:
            continue
        if kind in ("rezultate", "aga") and r["symbol"] not in members:
            continue  # doar acțiunile din BET-Plus (obligațiunile și emitenții mici rămân pe dinafară)
        d["events"][r["key"]] = dict(r, kind=kind, status="nou")
        new += 1
    del seen[:-SEEN_MAX]
    save(d)
    if new:
        log(f"[evenimente BVB] {new} rapoarte noi (rezultate / AGA / oferte publice).")
    return new


# ---------------------------------------------------------------- verificarea în PDF

def _date_forms(x: date) -> list[str]:
    m = MONTHS_RO[x.month - 1]
    return [x.strftime("%d.%m.%Y"), f"{x.day}.{x.month:02d}.{x.year}", f"{x.day}.{x.month}.{x.year}",
            x.strftime("%d/%m/%Y"), x.strftime("%d-%m-%Y"), f"{x.day} {m} {x.year}", f"{x.day:02d} {m} {x.year}",
            x.strftime("%Y-%m-%d"), f"{x.day} {m[:3]}"]


def parse_date(s) -> date | None:
    try:
        return datetime.strptime(str(s).strip()[:10], "%d.%m.%Y").date()
    except ValueError:
        return None


def date_in_text(x: date | None, text: str) -> bool:
    if not x:
        return False
    flat = re.sub(r"\s+", " ", text).lower()
    return any(f.lower() in flat for f in _date_forms(x))


def text_supported(s: str, text: str, share: float = 0.7) -> bool:
    """Un câmp text e acceptat doar dacă majoritatea cuvintelor lui (≥ 4 litere) apar în PDF."""
    import relevance
    words = [w for w in re.findall(r"[^\W\d_]{4,}", relevance._fold(s or ""))]
    if not words:
        return True
    flat = relevance._fold(text)
    return sum(w in flat for w in words) / len(words) >= share


def _download_pdf(url: str) -> tuple[bytes, str]:
    r = requests.get(url, headers=UA, timeout=60)
    r.raise_for_status()
    return r.content, pdf_text(r.content)


def _num(x) -> float | None:
    if x in (None, ""):
        return None
    s = str(x).strip()
    neg = s.startswith("-") or s.startswith("(") or s.startswith("−")
    p = _parse_num(re.sub(r"[^\d.,\s]", "", s).strip())
    if not p:
        return None
    return -p[0] if neg else p[0]


def _fmt_num(x) -> str:
    """Numărul exact cum l-a extras Gemini (verificat în PDF), fără semnul minus scris ca paranteză."""
    s = str(x).strip().strip("()").replace("−", "-")
    return s


def _tags(*tags: str) -> str:
    return " ".join(dict.fromkeys(f"#{t}" for t in tags if t))


def _short(s: str, n: int = 140) -> str:
    """Taie la granița unui cuvânt, cu „…”, nu în mijlocul lui."""
    s = re.sub(r"\s+", " ", s or "").strip()
    if len(s) <= n:
        return s
    return s[:n].rsplit(" ", 1)[0].rstrip(" ,;:-") + "…"


def _with_unit(value: str, unit: str) -> str:
    """Adaugă moneda doar dacă nu e deja în text (ex. „18,50 lei/acțiune”)."""
    v = _fmt_num(value)
    return v if not unit or re.search(r"\b(lei|ron|euro?|eur|usd|dolari)\b", v, re.I) else f"{v} {unit}"


def _var(cur, prev) -> str:
    a, b = _num(cur), _num(prev)
    if a is None or b is None or b == 0:
        return ""
    v = (a - b) / abs(b) * 100
    return f", {v:+.1f}%".replace(".", ",")


# ---------------------------------------------------------------- rezultate financiare

RESULTS_PROMPT = """Citește raportul financiar de mai jos, publicat de o companie listată la Bursa de Valori București.
Extrage EXCLUSIV cifre care apar scrise în text, exact cum apar (aceleași cifre, separatori și zecimale). Nu calcula,
nu rotunji, nu converti. Preferă cifrele consolidate (grup), dacă există; altfel cele individuale.
Răspunde STRICT în JSON:
{{"perioada": "ex. T3 2026 / 9 luni 2026 / anul 2026 (preliminar)",
  "nivel": "consolidat" | "individual",
  "unitate": "lei" | "mii lei" | "mil. lei" | "euro" | "mii euro",
  "venituri": "<cifra de afaceri sau veniturile totale din perioada curentă>",
  "venituri_anterior": "<aceeași măsură, perioada comparabilă a anului trecut>",
  "eticheta_venituri": "Cifra de afaceri" | "Venituri totale" | "Venituri operaționale",
  "profit_net": "<profitul net (pierderea cu minus) din perioada curentă>",
  "profit_net_anterior": "<profitul net din perioada comparabilă>",
  "ebitda": "<EBITDA perioada curentă sau gol>", "ebitda_anterior": "<sau gol>"}}
Dacă o valoare nu apare în text, pune "" (șir gol).

Textul raportului (posibil trunchiat):
{text}
"""


def results_post(ev: dict, gemini_json, log=print) -> str | None:
    if not ev.get("pdf"):
        log(f"[rezultate] {ev['symbol']}: raport fără PDF; sar.")
        return None
    _, text = _download_pdf(ev["pdf"])
    if len(text) < 300:
        log(f"[rezultate] {ev['symbol']}: PDF fără text (scanat); cifrele nu se pot verifica.")
        return None
    res = gemini_json(RESULTS_PROMPT.format(text=text[:60000])) or {}
    rows = []
    for label, cur, prev in [(res.get("eticheta_venituri") or "Venituri", "venituri", "venituri_anterior"),
                             ("Profit net", "profit_net", "profit_net_anterior"), ("EBITDA", "ebitda", "ebitda_anterior")]:
        c, p = res.get(cur), res.get(prev)
        if not c:
            continue
        if not number_in_text(_fmt_num(c).lstrip("-"), text) or (p and not number_in_text(_fmt_num(p).lstrip("-"), text)):
            log(f"[rezultate] {ev['symbol']}: {label} {c}/{p} nu apare în PDF; nu public.")
            return None
        rows.append((label, c, p))
    unit = res.get("unitate") or ""
    period = res.get("perioada") or ""
    if len(rows) < 2 or unit not in ("lei", "mii lei", "mil. lei", "euro", "mii euro") or not period \
            or not text_supported(period, text, 0.5):
        log(f"[rezultate] {ev['symbol']}: date insuficiente sau neverificabile în raport; nu public.")
        return None
    lvl = " (consolidat)" if res.get("nivel") == "consolidat" else ""
    # cifrele verificate rămân în stare, pentru tabelul zilnic al sezonului de raportări
    ev["rez"] = {"perioada": period, "unitate": unit, "nivel": res.get("nivel") or "",
                 "randuri": [[label, c, p] for label, c, p in rows]}
    lines = [f"📊 {ev['symbol']} ({_company(ev['company'])}): rezultatele financiare – {period}{lvl}", ""]
    for label, c, p in rows:
        val = _fmt_num(c)
        neg = (_num(c) or 0) < 0
        name = "Pierdere netă" if label == "Profit net" and neg else label
        line = f"• {name}: {val.lstrip('-')} {unit}"
        if p:
            line += f" (perioada comparabilă: {_fmt_num(p)} {unit}{_var(c, p)})"
        lines.append(line)
    lines += ["", f"📰 Sursa: raportul publicat la Bursa de Valori București – {ev['pdf']}", "",
              "🤖 Cifrele au fost extrase automat cu ajutorul inteligenței artificiale din raportul oficial și verificate "
              "în textul documentului.", _tags(ev["symbol"], "BVB", "rezultate")]
    return "\n".join(lines)


# ---------------------------------------------------------------- convocări AGA

AGA_PROMPT = """Citește convocatorul de mai jos al adunării generale a acționarilor unei companii listate la BVB.
Extrage EXCLUSIV informații scrise în text. Cifrele și datele exact cum apar (date în format ZZ.LL.AAAA).
Răspunde STRICT în JSON:
{{"tip": "AGOA" | "AGEA" | "AGOA și AGEA",
  "data_aga": "ZZ.LL.AAAA (prima convocare)",
  "data_referinta": "ZZ.LL.AAAA (data de referință pentru vot)",
  "puncte": [ {{"tip": "dividend" | "majorare_capital" | "rascumparare" | "fuziune" | "delistare" | "divizare" | "altul",
               "descriere": "<o propoziție scurtă, cu cuvintele din document>",
               "valoare": "<suma sau numărul din document, de ex. dividendul brut pe acțiune, sau gol>",
               "data_inregistrare": "ZZ.LL.AAAA sau gol", "data_ex": "ZZ.LL.AAAA sau gol",
               "data_plata": "ZZ.LL.AAAA sau gol"}} ]}}
Include în „puncte” DOAR: distribuirea de dividende, majorări de capital, programe de răscumpărare de acțiuni,
fuziuni/divizări, delistare. Ignoră aprobările de rutină (situații financiare, auditor, administratori, buget).

Textul convocatorului (posibil trunchiat):
{text}
"""
IMPORTANT = {"dividend": "Dividend", "majorare_capital": "Majorare de capital", "rascumparare": "Răscumpărare de acțiuni",
             "fuziune": "Fuziune", "delistare": "Delistare", "divizare": "Divizare"}


def aga_details(ev: dict, gemini_json, log=print) -> dict | None:
    if not ev.get("pdf"):
        log(f"[AGA] {ev['symbol']}: convocator fără PDF; sar.")
        return None
    _, text = _download_pdf(ev["pdf"])
    if len(text) < 300:
        log(f"[AGA] {ev['symbol']}: convocator fără text (scanat); sar.")
        return None
    res = gemini_json(AGA_PROMPT.format(text=text[:60000])) or {}
    d_aga, d_ref = parse_date(res.get("data_aga")), parse_date(res.get("data_referinta"))
    if not date_in_text(d_aga, text):
        log(f"[AGA] {ev['symbol']}: data AGA ({res.get('data_aga')}) nu apare în convocator; nu public.")
        return None
    items = []
    for p in (res.get("puncte") or [])[:5]:
        if p.get("tip") not in IMPORTANT:
            continue
        if p.get("valoare") and not number_in_text(_fmt_num(p["valoare"]), text):
            log(f"[AGA] {ev['symbol']}: valoarea {p['valoare']} nu apare în convocator; nu public.")
            return None
        for k in ("data_inregistrare", "data_ex", "data_plata"):
            if p.get(k) and not date_in_text(parse_date(p[k]), text):
                p[k] = ""  # data nu se regăsește: nu o afișăm
        if not text_supported(p.get("descriere", ""), text):
            p["descriere"] = ""
        items.append(p)
    if not items:
        log(f"[AGA] {ev['symbol']}: AGA din {d_aga:%d.%m.%Y} fără puncte importante (doar aprobări de rutină); nu public.")
        return {"skip": True}
    return {"tip": res.get("tip") or "AGA", "data_aga": d_aga.isoformat(),
            "data_referinta": d_ref.isoformat() if date_in_text(d_ref, text) else "", "puncte": items}


def _aga_lines(det: dict) -> list[str]:
    out, prev_dates = [], None
    for p in det["puncte"]:
        line = f"• {IMPORTANT[p['tip']]}"
        if p.get("valoare"):
            line += f": {_fmt_num(p['valoare'])}" + (" lei/acțiune (brut)" if p["tip"] == "dividend" else "")
        elif p.get("descriere"):
            line += f": {_short(p['descriere'])}"
        dates = []
        if p.get("data_inregistrare"):
            dates.append(f"înregistrare {parse_date(p['data_inregistrare']).strftime('%d.%m.%Y')}")
        if p.get("data_ex"):
            ex = parse_date(p["data_ex"])
            dates.append(f"data ex {ex.strftime('%d.%m.%Y')}")
            dates.append(f"ultima zi cu drept {bvbinfo.prev_trading_day(ex).strftime('%d.%m.%Y')}")
        if p.get("data_plata"):
            dates.append(f"plata {parse_date(p['data_plata']).strftime('%d.%m.%Y')}")
        if dates and dates != prev_dates:  # aceleași date la mai multe puncte: le scriem o singură dată
            line += " (" + ", ".join(dates) + ")"
        prev_dates = dates or prev_dates
        out.append(line)
    return out


def aga_post(ev: dict, det: dict, reminder: bool = False) -> str:
    d_aga = date.fromisoformat(det["data_aga"])
    head = (f"⏰ Peste două zile, pe {d_aga.strftime('%d.%m.%Y')}: AGA {ev['symbol']} ({_company(ev['company'])})"
            if reminder else f"🗳️ {ev['symbol']} ({_company(ev['company'])}): {det['tip']} convocată pentru "
            f"{d_aga.strftime('%d.%m.%Y')}")
    lines = [head, "", "Puncte importante pe ordinea de zi:"] + _aga_lines(det)
    if det.get("data_referinta"):
        lines += ["", f"Pot vota acționarii înregistrați la data de referință "
                      f"{date.fromisoformat(det['data_referinta']).strftime('%d.%m.%Y')}."]
    if any(p.get("data_ex") for p in det["puncte"]):
        lines.append("ℹ️ Propunerile devin valabile doar dacă sunt aprobate de AGA. Decontarea la BVB se face în T+2.")
    lines += ["", f"📰 Sursa: convocatorul publicat la Bursa de Valori București – {ev['pdf'] or ev['url']}", "",
              "🤖 Informațiile au fost extrase automat cu ajutorul inteligenței artificiale din convocator; cifrele "
              "și datele au fost verificate în textul documentului.", _tags(ev["symbol"], "BVB", "AGA")]
    return "\n".join(lines)


# ---------------------------------------------------------------- oferte publice

OFFER_PROMPT = """Citește documentul de mai jos despre o ofertă publică anunțată la Bursa de Valori București.
Extrage EXCLUSIV informații scrise în text, cifrele și datele exact cum apar (date ZZ.LL.AAAA).
Răspunde STRICT în JSON:
{{"tip": "ofertă publică de vânzare acțiuni" | "ofertă publică de obligațiuni" | "ofertă publică de cumpărare" |
         "ofertă publică de preluare" | "altul",
  "emitent": "<numele emitentului/ofertantului, cum apare>", "instrument": "<ce se oferă, cum apare în text>",
  "inceput": "ZZ.LL.AAAA sau gol", "sfarsit": "ZZ.LL.AAAA sau gol",
  "pret": "<prețul pe acțiune/titlu, cum apare, sau gol>", "dobanda": "<dobânda anuală %, cum apare, sau gol>",
  "valoare": "<valoarea totală a ofertei, cum apare, sau gol>", "moneda": "lei" | "euro" | "",
  "intermediar": "<intermediarul ofertei, cum apare, sau gol>"}}

Textul documentului (posibil trunchiat):
{text}
"""


def offer_details(ev: dict, gemini_json, log=print) -> dict | None:
    if not ev.get("pdf"):
        log(f"[oferte] {ev['symbol']}: anunț fără PDF; sar.")
        return None
    _, text = _download_pdf(ev["pdf"])
    if len(text) < 300:
        log(f"[oferte] {ev['symbol']}: PDF fără text (scanat); sar.")
        return None
    res = gemini_json(OFFER_PROMPT.format(text=text[:60000])) or {}
    start, end = parse_date(res.get("inceput")), parse_date(res.get("sfarsit"))
    if not (date_in_text(end, text) and (not start or date_in_text(start, text))):
        log(f"[oferte] {ev['symbol']}: perioada ofertei nu se regăsește în document; nu public.")
        return None
    for k in ("pret", "dobanda", "valoare"):
        if res.get(k) and not number_in_text(_fmt_num(res[k]).rstrip("%").strip(), text):
            log(f"[oferte] {ev['symbol']}: {k} {res[k]} nu apare în document; nu public.")
            return None
    for k in ("emitent", "instrument", "intermediar"):
        if res.get(k) and not text_supported(res[k], text):
            res[k] = ""
    if res.get("tip") not in ("ofertă publică de vânzare acțiuni", "ofertă publică de obligațiuni",
                              "ofertă publică de cumpărare", "ofertă publică de preluare"):
        res["tip"] = "ofertă publică"
    return {k: res.get(k, "") for k in ("tip", "emitent", "instrument", "pret", "dobanda", "valoare", "moneda",
                                        "intermediar")} | {"inceput": start.isoformat() if start else "",
                                                           "sfarsit": end.isoformat()}


def offer_post(ev: dict, det: dict, reminder: bool = False) -> str:
    who = det.get("emitent") or _company(ev["company"])
    end = date.fromisoformat(det["sfarsit"])
    head = (f"⏰ Mâine, {end.strftime('%d.%m.%Y')}, se încheie {det['tip']} – {who}" if reminder
            else f"📣 {det['tip'][0].upper() + det['tip'][1:]} – {who}")
    lines = [head, ""]
    if det.get("instrument"):
        lines.append(f"• Instrument: {_short(det['instrument'])}")
    if det.get("inceput"):
        lines.append(f"• Perioada: {date.fromisoformat(det['inceput']).strftime('%d.%m.%Y')} – {end.strftime('%d.%m.%Y')}")
    else:
        lines.append(f"• Se încheie pe: {end.strftime('%d.%m.%Y')}")
    if det.get("pret"):
        lines.append(f"• Preț: {_with_unit(det['pret'], det.get('moneda') or '')}")
    if det.get("dobanda"):
        lines.append(f"• Dobândă: {_fmt_num(det['dobanda']).rstrip('%')}% pe an")
    if det.get("valoare"):
        lines.append(f"• Valoarea ofertei: {_with_unit(det['valoare'], det.get('moneda') or '')}")
    if det.get("intermediar"):
        lines.append(f"• Intermediar: {_short(det['intermediar'], 100)}")
    lines += ["", "ℹ️ Condițiile complete (cine poate subscrie, alocarea, riscurile) sunt în documentul ofertei.", "",
              f"📰 Sursa: anunțul publicat la Bursa de Valori București – {ev['pdf'] or ev['url']}", "",
              "🤖 Informațiile au fost extrase automat cu ajutorul inteligenței artificiale din document; cifrele și "
              "datele au fost verificate în textul documentului.", "#BVB #oferta"]
    return "\n".join(lines)


# ---------------------------------------------------------------- alegerea evenimentului de publicat

def posted_today(d: dict, today: date) -> int:
    return sum(1 for v in d["events"].values() for t in v.get("posted_at", []) if date.fromtimestamp(t) == today)


def next_post(gemini_json, log=print, today: date | None = None, now_ts: float | None = None,
              dry_run: bool = False) -> tuple[str, str, str] | None:
    """Următoarea postare de eveniment: (cheie, tip, text). Marchează în stare ce s-a încercat
    (în modul de test nu salvează nimic, ca evenimentele să rămână de publicat)."""
    today = today or date.today()
    now_ts = now_ts or time.time()
    d = load()
    _save = (lambda _d: None) if dry_run else save
    if posted_today(d, today) >= MAX_PER_DAY:
        return None
    bet = set(d["indici"].get("bet", []))
    # 1) reamintiri (AGA cu 2 zile înainte; oferte cu o zi înainte de închidere)
    for k, v in d["events"].items():
        det = v.get("details") or {}
        if v.get("status") != "publicat" or v.get("reminded"):
            continue
        if v["kind"] == "aga" and det.get("data_aga") and \
                bvbinfo.prev_trading_day(bvbinfo.prev_trading_day(date.fromisoformat(det["data_aga"]))) == today:
            return k, "reamintire", aga_post(v, det, reminder=True)
        if v["kind"] == "oferta" and det.get("sfarsit") and \
                date.fromisoformat(det["sfarsit"]) - timedelta(days=1) == today:
            return k, "reamintire", offer_post(v, det, reminder=True)
    # 2) evenimente noi, cele din BET primele, apoi în ordinea publicării
    fresh = [(k, v) for k, v in d["events"].items() if v.get("status") == "nou"]
    for k, v in fresh:
        if classify(v["desc"], v["category"]) != v["kind"]:
            v["status"] = "sarit"  # clasificat altfel de o versiune mai veche a regulilor
            continue
        if now_ts - v["ts"] > MAX_AGE_H * 3600:
            v["status"] = "expirat"
            log(f"[evenimente BVB] {v['symbol']}: „{v['desc'][:50]}” e mai vechi de {MAX_AGE_H}h; nu îl mai public.")
    fresh = [(k, v) for k, v in fresh if v["status"] == "nou"]
    fresh.sort(key=lambda kv: (kv[1]["symbol"] not in bet, kv[1]["ts"]))
    for k, v in fresh[:3]:  # cel mult 3 PDF-uri citite pe rulare
        try:
            if v["kind"] == "rezultate":
                text = results_post(v, gemini_json, log)
                v["status"] = "pregatit" if text else "sarit"
                if text:
                    _save(d)
                    return k, "rezultate", text
            elif v["kind"] == "aga":
                det = aga_details(v, gemini_json, log)
                if det and not det.get("skip"):
                    v["details"], v["status"] = det, "pregatit"
                    _save(d)
                    return k, "aga", aga_post(v, det)
                v["status"] = "sarit"
            elif v["kind"] == "oferta":
                det = offer_details(v, gemini_json, log)
                if det:
                    v["details"], v["status"] = det, "pregatit"
                    _save(d)
                    return k, "oferta", offer_post(v, det)
                v["status"] = "sarit"
        except Exception as exc:
            if "quota" in str(exc).lower() or "cota" in str(exc).lower():
                _save(d)
                raise
            log(f"[evenimente BVB] {v['symbol']}: eroare la citirea raportului ({exc}); reîncerc data viitoare.")
            v["tries"] = v.get("tries", 0) + 1
            if v["tries"] >= 3:
                v["status"] = "sarit"
    _save(d)
    return None


def mark(key: str, kind: str, published: bool) -> None:
    d = load()
    v = d["events"].get(key)
    if not v:
        return
    if kind == "reamintire":
        if published:
            v["reminded"], v["pending_reminder"] = True, False
    elif published:
        v["status"] = "publicat"
    else:  # publicarea a eșuat: îl reîncercăm la rularea următoare (de cel mult 3 ori)
        v["tries"] = v.get("tries", 0) + 1
        v["status"] = "nou" if v["tries"] < 3 else "sarit"
    if published:
        v.setdefault("posted_at", []).append(time.time())
        if v["kind"] in ("aga", "oferta") and kind != "reamintire":
            v["pending_reminder"] = True
    save(d)


def upcoming(today: date, days: int = 7) -> list[dict]:
    """AGA-urile convocate în următoarele zile (pentru agenda de duminică)."""
    end = today + timedelta(days=days)
    out = []
    for v in load()["events"].values():
        det = v.get("details") or {}
        if v.get("kind") == "aga" and v.get("status") == "publicat" and det.get("data_aga"):
            x = date.fromisoformat(det["data_aga"])
            if today < x <= end:
                out.append({"date": x, "symbol": v["symbol"], "company": v["company"],
                            "event": f"{det.get('tip', 'AGA')}: " + ", ".join(IMPORTANT[p["tip"]] for p in det["puncte"])})
    return out


# ---------------------------------------------------------------- sezonul de raportări

def _chg(cur, prev) -> float | None:
    a, b = _num(cur), _num(prev)
    if a is None or b is None or b <= 0 or a < 0:
        return None  # la pierderi sau bază zero, procentul ar induce în eroare
    return (a - b) / b * 100


def _pct_ro(v: float) -> str:
    return f"{v:+.1f}%".replace(".", ",").replace("-", "−")


def season_rows(today: date) -> list[dict]:
    """Rezultatele publicate azi pe Pagină, cu cifrele verificate în PDF."""
    out = []
    for v in load()["events"].values():
        rez = v.get("rez")
        if v.get("kind") != "rezultate" or v.get("status") != "publicat" or not rez:
            continue
        if not any(date.fromtimestamp(t) == today for t in v.get("posted_at", [])):
            continue
        out.append({"symbol": v["symbol"], "company": v["company"], "pdf": v.get("pdf", ""), **rez})
    return sorted(out, key=lambda x: x["symbol"])


def season_post(today: date, min_rows: int = 2) -> tuple[str, list[tuple[str, float]], list[str]] | None:
    """(text, valori pentru grafic, simboluri) sau None dacă azi au raportat prea puțini emitenți."""
    rows = season_rows(today)
    if len(rows) < min_rows:
        return None
    lines = [f"📊 Sezonul de raportări – rezultatele publicate azi la BVB ({today.strftime('%d.%m.%Y')})", ""]
    chart = []
    for r in rows:
        parts = []
        for label, c, p in r["randuri"]:
            if label == "EBITDA":
                continue
            name = "profit net" if label == "Profit net" else label.lower()
            ch = _chg(c, p) if p else None
            if ch is not None:
                parts.append(f"{name} {_pct_ro(ch)}")
            elif p:
                parts.append(f"{name}: {_fmt_num(c)} față de {_fmt_num(p)} {r['unitate']}")
            else:
                parts.append(f"{name}: {_fmt_num(c)} {r['unitate']}")
            if label == "Profit net" and ch is not None:
                chart.append((r["symbol"], ch))
        lines.append(f"• {r['symbol']} ({_company(r['company'])}) – {r['perioada']}: " + "; ".join(parts))
    lines += ["", "Variațiile sunt față de perioada comparabilă a anului anterior și sunt calculate din cifrele "
              "din rapoartele oficiale (verificate în textul documentelor). Detaliile și linkurile spre rapoarte "
              "sunt în postările individuale de azi.", "",
              "📰 Sursa: rapoartele emitenților publicate la Bursa de Valori București",
              _tags("BVB", "rezultate", "SezonulDeRaportari")]
    return "\n".join(lines), chart, [r["symbol"] for r in rows]
