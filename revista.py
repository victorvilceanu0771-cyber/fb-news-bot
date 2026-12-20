"""Revista presei: de 3 ori pe zi (orele vin din orar.py / schedule.json), o singură postare cu cele mai relevante subiecte care NU au trecut
pragul de publicare individuală (scor 40–59), fiecare cu sursa trecută. Linkurile către articolele
originale sunt puse în primul comentariu al postării.
"""

from __future__ import annotations

import re
from datetime import datetime
from zoneinfo import ZoneInfo

import orar
import relevance

RO = ZoneInfo("Europe/Bucharest")
SLOT_WINDOW_MIN = 40                # cât timp după ora fixă se mai poate publica revista
MIN_ITEMS, MAX_ITEMS = 5, 10
MIN_SCORE = 40
MAX_PER_CATEGORY = 4


def due_slot(posted: list[str], force: bool = False) -> str | None:
    """Întoarce cheia slotului curent (ex. „09”) dacă revista e scadentă și nepublicată."""
    now = datetime.now(RO)
    today = now.strftime("%Y-%m-%d")
    slots = [(h, 0) for h in orar.revista_hours()]  # ora României, învățate din statistici
    for h, m in slots:
        start = now.replace(hour=h, minute=m, second=0, microsecond=0)
        delta = (now - start).total_seconds() / 60
        key = f"x:revista-{h:02d}:{today}"
        if (force or 0 <= delta < SLOT_WINDOW_MIN) and key not in posted:
            if force:
                return f"{h:02d}" if 0 <= delta < 600 else f"{slots[0][0]:02d}"
            return f"{h:02d}"
    return None


def _clean_title(t: str, n: int = 150) -> str:
    t = re.sub(r"\s+", " ", t or "").strip()
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0] + "…"


def _publisher(m: dict) -> str:
    name = m.get("publisher") or m.get("source", "")
    return re.sub(r"\s+[–-]\s+.*$", "", name).strip()


# subiecte care nu țin de economie: sport, declarații de partid, armată, divertisment
OFF_TOPIC = re.compile(
    r"\b(fifa|fiba|uefa|eurobasket|meci|campionat|fotbal|baschet|handbal|tenis|olimpic|gol(?:ul|uri)?|"
    r"armat[aă]|militar|r[aă]zboi|box office|film|vedet[aă]|horoscop|"
    r"sentenced|condamnat\w*|arestat\w*|crim[aă]|murder|trial|proces penal|rubio|vance|"
    r"\((?:pnl|psd|usr|aur|udmr|sos|pot|reper)\))", re.I)
NON_TOPIC_CATEGORIES = {"general"}


def eligible(r: dict) -> bool:
    if OFF_TOPIC.search(r.get("title", "")):
        return False
    if "/videos/" in (r.get("link") or "") or "/video/" in (r.get("link") or ""):
        return False
    # subiectele fără categorie de piață intră doar dacă au scor mai mare
    return r.get("category") not in NON_TOPIC_CATEGORIES or r["score"] >= 50


def select(reps: list[dict], max_score: int) -> list[dict]:
    """Subiectele pentru revistă: scor între MIN_SCORE și pragul individual, diversificate pe categorii."""
    pool = [r for r in reps if MIN_SCORE <= r["score"] < max_score and eligible(r)]
    picked, per_cat = [], {}
    for r in sorted(pool, key=lambda x: x["score"], reverse=True):
        toks = {w[:5] for w in relevance._tokens(r.get("title", ""))}
        if any(len(toks & {w[:5] for w in relevance._tokens(p["title"])}) >= 3 for p in picked):
            continue  # același subiect, din altă sursă (ex. Economica.net și The Guardian despre aceeași demisie)
        c = r.get("category", "general")
        if per_cat.get(c, 0) >= MAX_PER_CATEGORY:
            continue
        per_cat[c] = per_cat.get(c, 0) + 1
        picked.append(r)
        if len(picked) >= MAX_ITEMS:
            break
    return picked


def translate_titles(items: list[dict], gemini_json, unverified_numbers, log) -> list[str]:
    """Titlurile în română. Cele străine sunt traduse de Gemini, fidel; dacă traducerea are cifre
    care nu apar în original, se păstrează titlul original."""
    titles = [_clean_title(r["title"]) for r in items]
    foreign = [i for i, r in enumerate(items) if r.get("region") != "ro"
               and not re.search(r"[ăâîșțşţ]", r["title"].lower())]
    if not foreign or not gemini_json:
        return titles
    listing = "\n".join(f"{n}. {titles[i]}" for n, i in enumerate(foreign, 1))
    prompt = ("Tradu în română, fidel și concis, fiecare titlu de știre de mai jos. Nu adăuga și nu scoate "
              "informații, păstrează cifrele exact, numele proprii neschimbate. Răspunde STRICT în JSON: "
              '{"titles": ["...", "..."]} în aceeași ordine.\n\n' + listing)
    try:
        out = (gemini_json(prompt) or {}).get("titles", [])
    except Exception as exc:
        log(f"[revista] traducerea titlurilor a eșuat ({exc}); păstrez originalele.")
        return titles
    for n, i in enumerate(foreign):
        if n < len(out) and isinstance(out[n], str) and out[n].strip():
            tr = _clean_title(out[n])
            if not unverified_numbers(tr, items[i]["title"]):
                titles[i] = tr
    return titles


def build(items: list[dict], titles: list[str], slot: str) -> tuple[str, str]:
    """(textul postării, textul comentariului cu linkuri)."""
    date = datetime.now(RO).strftime("%d.%m.%Y")
    lines = [f"🗞️ Revista presei economice – {date}, ora {slot}:00", "",
             "Alte subiecte din ultimele ore:", ""]
    for n, (r, t) in enumerate(zip(items, titles), 1):
        lines.append(f"{n}. {t} (sursa: {_publisher(r)})")
    lines += ["", "🔗 Linkurile către articolele originale sunt în primul comentariu.",
              "#RevistaPresei #Economie #PiețeFinanciare"]
    comment = ["Sursele articolelor:"]
    for n, r in enumerate(items, 1):
        comment.append(f"{n}. {_publisher(r)} – {r['link']}")
    return "\n".join(lines), "\n".join(comment)
