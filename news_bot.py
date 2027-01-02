"""
Bot de știri financiare pentru Pagina de Facebook „Victor Vîlceanu finanțe”.

La fiecare rulare:
  1. citește fluxurile RSS din feeds.json;
  2. păstrează doar știrile noi (nepublicate și mai recente de MAX_AGE_HOURS);
  3. grupează știrile pe subiect și le dă un scor de relevanță 0–100 (relevance.py,
     port al motorului FinAnalytix Pro); alege cea mai bună știre peste prag,
     cu reguli de diversitate; Gemini doar redactează postarea în română;
  4. publică pe Pagină prin Graph API (mesaj + link);
  5. salvează linkul în posted.json, ca să nu fie publicat de două ori.

Variabile de mediu:
  FB_PAGE_ID        ID-ul Paginii (implicit "me" = Pagina tokenului)
  FB_PAGE_TOKEN     token de Pagină SAU token de utilizator de lungă durată (SECRET)
  FB_PAGE_NAME      o parte din numele Paginii (implicit „finan”)
  GEMINI_API_KEY    cheia Gemini (SECRET)
  GEMINI_MODEL      implicit gemini-2.5-flash
  GRAPH_VERSION     implicit v24.0
  POSTS_PER_RUN     implicit 1
  MAX_AGE_HOURS     implicit 8
  MIN_SCORE         pragul minim de relevanță pentru publicare (implicit 70, din 23.12.2026)
  MAX_PER_DAY       maximum de postări pe zi (implicit 0 = fără limită; orice știre ≥ prag se publică)
  MIN_GAP_MIN       pauza minimă între două postări, în minute (implicit 10)
  URGENT_SCORE      scorul de la care o știre poate sări peste pauză (implicit 85)
  DRY_RUN           "1" = afișează postarea, nu publică nimic
"""

from __future__ import annotations

import calendar
import hashlib
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import json
import math
import os
import re
import sys
import time
from pathlib import Path

import feedparser
import requests

import alerts
import extras
import orar
import topbvb
import bvbdata
import bvbinfo
import bvbevents
import stiai
import citate
import grafice
import telegram_bot
import quiz
import titluri
import cifre
import rapoarte
import revista
import relevance

BASE = Path(__file__).resolve().parent
FEEDS_FILE = BASE / "feeds.json"
STATE_FILE = BASE / "posted.json"

PAGE_ID = os.getenv("FB_PAGE_ID", "me")  # cu un Page token, "me" = Pagina
PAGE_TOKEN = os.getenv("FB_PAGE_TOKEN", "")
PAGE_NAME = os.getenv("FB_PAGE_NAME", "finan")  # o parte din numele Paginii
GEMINI_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
# modele de rezervă, cu cote separate, folosite când modelul principal răspunde 429 (cotă epuizată)
GEMINI_FALLBACKS = [m for m in os.getenv("GEMINI_FALLBACKS", "").split(",") if m]  # opțional, altfel se descoperă automat
_DISCOVERED: list[str] | None = None


def _fallback_models() -> list[str]:
    """Modelele „flash” disponibile pe cheia curentă (cerute o singură dată pe rulare), cele „lite” primele."""
    global _DISCOVERED
    if GEMINI_FALLBACKS:
        return GEMINI_FALLBACKS
    if _DISCOVERED is None:
        _DISCOVERED = []
        try:
            r = requests.get("https://generativelanguage.googleapis.com/v1beta/models",
                             headers={"x-goog-api-key": GEMINI_KEY}, params={"pageSize": 200}, timeout=30)
            for m in r.json().get("models", []):
                name = m.get("name", "").split("/")[-1]
                methods = m.get("supportedGenerationMethods", [])
                if ("generateContent" in methods and "flash" in name and name != GEMINI_MODEL
                        and not re.search(r"image|tts|audio|live|embed|preview|exp|thinking", name)):
                    _DISCOVERED.append(name)
            _DISCOVERED.sort(key=lambda n: (0 if "lite" in n else 1, -len(n)))
            log(f"Gemini: modele de rezervă disponibile: {', '.join(_DISCOVERED[:5]) or 'niciunul'}")
        except Exception as exc:
            log(f"Gemini: nu am putut lista modelele ({exc}).")
    return _DISCOVERED[:3]
GEMINI_PAUSE_MIN = 60  # după epuizarea tuturor cotelor, botul nu mai cheamă Gemini o oră


class GeminiQuota(Exception):
    """Toate modelele Gemini au răspuns 429 (cotă epuizată)."""


def _gemini_call(prompt: str, temperature: float, extra_parts: list | None = None) -> dict:
    """Trimite promptul la Gemini; încearcă modelul principal, apoi modelele de rezervă.
    Întoarce obiectul JSON din răspuns. Ridică GeminiQuota dacă toate cotele sunt epuizate."""
    body = {"contents": [{"parts": (extra_parts or []) + [{"text": prompt}]}],
            "generationConfig": {"temperature": temperature, "responseMimeType": "application/json"}}
    quota_hits, last_exc = 0, None
    models = [GEMINI_MODEL]
    tried_fallbacks = False
    i = 0
    while i < len(models):
        model = models[i]
        i += 1
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        for attempt in range(2):
            try:
                r = requests.post(url, headers={"x-goog-api-key": GEMINI_KEY}, json=body, timeout=90)
                if r.status_code in (429, 404):
                    if r.status_code == 429:
                        quota_hits += 1
                        log(f"Gemini {model}: cotă epuizată (429).")
                    else:
                        log(f"Gemini {model}: model indisponibil (404).")
                    if not tried_fallbacks:
                        tried_fallbacks = True
                        models += [m for m in _fallback_models() if m not in models]
                    break  # trecem la modelul următor
                if r.status_code in (500, 502, 503, 504):
                    if attempt == 1:  # model supraîncărcat de două ori: trecem la modelele de rezervă
                        log(f"Gemini {model}: supraîncărcat (HTTP {r.status_code}); încerc alt model.")
                        last_exc = requests.HTTPError(f"HTTP {r.status_code}")
                        if not tried_fallbacks:
                            tried_fallbacks = True
                            models += [m for m in _fallback_models() if m not in models]
                        break
                    raise requests.HTTPError(f"HTTP {r.status_code}")
                r.raise_for_status()
                raw = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                data = json.loads(re.sub(r"^```(?:json)?|```$", "", raw.strip()).strip())
                if model != GEMINI_MODEL:
                    log(f"Gemini: am folosit modelul de rezervă {model}.")
                return data[0] if isinstance(data, list) else data
            except (requests.Timeout, requests.ConnectionError, requests.HTTPError, ValueError, KeyError) as exc:
                last_exc = exc
                log(f"Gemini {model} – încercarea {attempt + 1} eșuată ({exc}).")
                time.sleep(8 * (attempt + 1))
    if quota_hits:
        raise GeminiQuota(f"cota Gemini e epuizată (modele încercate: {', '.join(models)})")
    raise RuntimeError(f"Gemini nu a răspuns: {last_exc}")
GRAPH_VERSION = os.getenv("GRAPH_VERSION", "v24.0")
POSTS_PER_RUN = int(os.getenv("POSTS_PER_RUN", "1"))
MAX_AGE_HOURS = float(os.getenv("MAX_AGE_HOURS", "8"))
# dimineața (07:00–09:00) recuperăm și știrile apărute cât botul n-a publicat (22:00–07:00):
# fereastra crește la 11 ore, iar punctele pentru noutate rămân cele reale (o știre veche trece doar dacă e importantă)
MORNING_MAX_AGE_HOURS = float(os.getenv("MORNING_MAX_AGE_HOURS", "11"))


def max_age_hours(hour: int | None = None) -> float:
    h = ro_dt().hour if hour is None else hour
    return max(MAX_AGE_HOURS, MORNING_MAX_AGE_HOURS) if 7 <= h < 9 else MAX_AGE_HOURS
import testprag
# prag de publicare: 70 din 23.12.2026 (testul 9–22.12 a arătat +90% interacțiuni și +32% persoane atinse pe zi)
MIN_SCORE = int(os.getenv("MIN_SCORE") or testprag.min_score(70))
# cel mult atâtea știri individuale pe zi, împărțite pe intervalul 07:00–22:00 (știrile urgente trec oricum)
MAX_NEWS_PER_DAY = int(os.getenv("MAX_NEWS_PER_DAY", "12"))
MAX_PER_DAY = int(os.getenv("MAX_PER_DAY", "0"))  # 0 = fără limită zilnică
MIN_GAP_MIN = int(os.getenv("MIN_GAP_MIN", "10"))  # pauză minimă între postări (minute)
URGENT_SCORE = int(os.getenv("URGENT_SCORE", "85"))
ACTIVE_FROM, ACTIVE_TO = 7, 22  # publicăm doar între 07:00 și 22:00, ora României
RO_TZ = ZoneInfo("Europe/Bucharest")  # ora oficială a României, cu trecerea la ora de vară
POSTED_SIMILARITY = 0.45  # cât de asemănător cu o știre deja publicată (48h) ca să fie considerat același subiect
DRY_RUN = os.getenv("DRY_RUN", "0").strip().lower() not in ("0", "", "false", "no", "nu")  # orice altă valoare = test
STATE_KEEP = 2000  # câte linkuri publicate păstrăm în istoric
UA = "Mozilla/5.0 (compatible; VVFinanteNewsBot/1.0)"

DISCLAIMER = "ℹ️ Informație cu caracter general, nu reprezintă recomandare de investiții."
# AI Act (Reg. UE 2024/1689), art. 50 alin. (4): textul generat cu AI despre subiecte de interes public
# și publicat fără verificare umană prealabilă trebuie marcat ca atare
AI_NOTE = "🤖 Text redactat automat cu ajutorul inteligenței artificiale, pe baza surselor citate."


_SUMMARY_MARKERS = ("Publicat:", "RESPINS", "Sar peste", "EROARE", "Gemini", "[alertă]", "[revista", "[calendar]",
                    "[bnr]", "[bvb]", "[weekly]", "[raport", "Surse care nu au răspuns", "Niciun subiect", "Aștept",
                    "Știre urgentă", "[moderare]", "[lecție]", "[orar]", "[top BVB]",
                    "[arhivă BVB]", "[dividende]", "[conducere]", "[titluri]", "[cifre]", "[detalii]", "[test prag]",
                    "[evenimente BVB]", "[rezultate]", "[AGA]", "[oferte]", "[agenda]", "[stiai]", "[citat]", "[anul]")


def log(msg: str) -> None:
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary and any(m in msg for m in _SUMMARY_MARKERS):
        try:
            with open(summary, "a", encoding="utf-8") as f:
                f.write(f"- {time.strftime('%H:%M:%S')} {msg.splitlines()[0][:300]}\n")
                if "DRY RUN" in msg and len(msg.splitlines()) > 1:  # testele: textul complet al postării
                    body = "\n".join(msg.splitlines()[1:])[:6000].replace("`", "'")
                    f.write("\n```\n" + body + "\n```\n\n")
        except Exception:
            pass
    print(msg, flush=True)


# ---------- stare ----------

def load_state() -> list[str]:
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            log("posted.json corupt – pornesc cu istoric gol")
    return []


def save_state(keys: list[str]) -> None:
    durable = ("fh:", "tm:", "lc:", "an:")  # urmăritori, termeni, lecții, anunțuri deja publicate: nu se taie
    keep = [k for k in keys if k.startswith(durable)]
    rest = [k for k in keys if not k.startswith(durable)]
    STATE_FILE.write_text(json.dumps(keep + rest[-STATE_KEEP:], ensure_ascii=False, indent=0), encoding="utf-8")


def _h(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def item_key(link: str, title: str) -> str:
    return _h((link or title).split("?")[0].strip().lower())


def title_key(title: str) -> str:
    return "t" + _h(re.sub(r"\W+", " ", title.lower()).strip()[:80])


# ---------- RSS ----------

def clean(text: str, limit: int = 600) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


FEED_STATS: dict = {"total": 0, "failed": []}


def _download(feed: dict):
    try:
        resp = requests.get(feed["url"], headers={"User-Agent": UA}, timeout=15)
        resp.raise_for_status()
        return feedparser.parse(resp.content), None
    except Exception as exc:  # o sursă căzută nu oprește botul
        return None, exc


def fetch_items(feeds: list[dict], seen: set[str]) -> list[dict]:
    from concurrent.futures import ThreadPoolExecutor
    now = time.time()
    items: list[dict] = []
    # sursele citite prin Google News: o dată la 30 de minute (altfel Google răspunde cu 429 – prea multe cereri);
    # știrile lor rămân oricum în fereastra de MAX_AGE_HOURS
    minute = ro_dt().minute
    if not DRY_RUN and minute % 30 >= 5:
        feeds = [f for f in feeds if "news.google.com" not in f["url"]]
    # sursele directe se descarcă în paralel; cele prin Google News una câte una, cu pauză,
    # pentru că 8 cereri simultane către news.google.com primesc 429 (Too Many Requests)
    gnews = [f for f in feeds if "news.google.com" in f["url"]]
    feeds = [f for f in feeds if "news.google.com" not in f["url"]] + gnews
    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(_download, feeds[:len(feeds) - len(gnews)]))
    for i, f in enumerate(gnews):
        if i:
            time.sleep(1.5)
        res = _download(f)
        if res[0] is None and "429" in str(res[1]):
            time.sleep(5)
            res = _download(f)  # o singură reîncercare
        results.append(res)
    ok, empty, failed = [], [], []
    for feed, (parsed, exc) in zip(feeds, results):
        if parsed is None or not parsed.entries:
            failed.append(f"{feed['name']} ({str(exc)[:60] if exc else 'flux gol/blocat'})")
            continue
        count = 0
        for e in parsed.entries[:30]:
            link = e.get("link", "")
            title = clean(e.get("title", ""), 300)
            if feed.get("strip_suffix"):
                title = re.sub(r"\s+[-–]\s+[^-–]{2,40}$", "", title).strip()  # titluri Google News: „… - Sursa”
            title = re.sub(r"^[\s\-–—|:·•]+", "", title).strip()
            if not title or not link or len(re.findall(r"[A-Za-zĂÂÎȘȚăâîșțşţ]{2,}", title)) < 4:
                continue  # titlu gol sau generic (ex. „- BNR”, „Comunicate de presă”)
            if not title or not link:
                continue
            ts_struct = e.get("published_parsed") or e.get("updated_parsed")
            ts = min(calendar.timegm(ts_struct), now) if ts_struct else now
            if now - ts > max_age_hours() * 3600:
                continue
            key = item_key(link, title)
            items.append({
                "key": key,
                "tkey": title_key(title),
                "seen": key in seen or title_key(title) in seen,
                "source": feed["name"],
                "region": "world" if feed.get("category") in ("int", "fx", "macro") and not feed.get("ro") else "ro",
                "title": title,
                "summary": clean(e.get("summary", "")),
                "link": link,
                "domain": feed.get("domain", ""),
                "publisher": feed.get("publisher", ""),
                "ts": ts,
            })
            count += 1
        (ok if count else empty).append(f"{feed['name']} {count}" if count else feed["name"])
    log(f"Surse cu știri noi ({len(ok)}): " + ", ".join(ok))
    if empty:
        log(f"Surse fără știri în ultimele {max_age_hours():g}h ({len(empty)}): " + ", ".join(empty))
    if failed:
        log(f"Surse care nu au răspuns ({len(failed)}): " + "; ".join(failed))
    FEED_STATS.update(total=len(feeds), failed=failed)
    return items


def recently_posted_titles(hours: float = 48) -> list[set[str]]:
    cutoff = time.time() - hours * 3600
    return [relevance._tokens(e["title"]) for e in extras.load_log()
            if e.get("kind") == "news" and e.get("ts", 0) >= cutoff and e.get("title")]


def already_covered(title: str, posted_tokens: list[set[str]]) -> bool:
    t = relevance._tokens(title)
    if not t:
        return False
    tp = {w[:5] for w in t}
    for p in posted_tokens:
        if not p:
            continue
        if len(t & p) / len(t | p) >= POSTED_SIMILARITY:
            return True
        # același subiect formulat altfel: cel puțin 3 cuvinte-cheie comune (comparate pe rădăcină)
        pp = {w[:5] for w in p}
        common = tp & pp
        if len(common) >= 3 and len(common) / len(tp | pp) >= 0.2:
            return True
    return False


_NUMS = re.compile(r"\d+(?:[.,]\d+)?\s*(?:%|lei|euro|EUR|USD|RON|mil|mld|miliard|milioan)", re.I)


def detail_score(m: dict) -> int:
    """Cât de detaliată e o sursă: lungimea textului propriu + bonus pentru cifre concrete."""
    summ = (m.get("summary") or "").strip()
    if summ.lower()[:60] == (m.get("title") or "").strip().lower()[:60]:
        summ = ""  # rezumatul doar repetă titlul
    return len(summ) + 40 * len(_NUMS.findall(summ))


FOLLOWUPS: list[dict] = []  # surse mai detaliate apărute după publicarea subiectului


def _covered_entry(title: str, entries: list[dict]) -> dict | None:
    sig = event_sig(title)
    for e in entries:
        if already_covered(title, [relevance._tokens(e["title"])]):
            return e
        age_h = (time.time() - e.get("ts", 0)) / 3600
        if age_h <= EVENT_WINDOW_H and same_event(sig, event_sig(e["title"]), age_h):
            return e
    return None


def pick_candidates(items: list[dict]) -> list[dict]:
    """Grupează pe subiect, elimină subiectele deja publicate și păstrează câte un reprezentant pe
    subiect: dintre sursele cu scor apropiat de cel mai bun, cea mai detaliată (scorul grupului rămâne
    cel mai bun). Sursele se ordonează după detaliu, ca Gemini să pornească de la cea mai completă."""
    relevance.cluster_items(items)
    cutoff = time.time() - 48 * 3600
    recent = [e for e in extras.load_log()
              if e.get("kind") == "news" and e.get("ts", 0) >= cutoff and e.get("title")]
    posted_tokens = [relevance._tokens(e["title"]) for e in recent]
    clusters: dict[int, list[dict]] = {}
    for it in items:
        clusters.setdefault(it["cluster_id"], []).append(it)
    reps = []
    FOLLOWUPS.clear()
    for members in clusters.values():
        if any(m["seen"] for m in members):
            continue  # subiect deja publicat sau respins
        if any(already_covered(m["title"], posted_tokens) or _covered_entry(m["title"], recent) for m in members):
            # subiect publicat deja: dacă a apărut o sursă mult mai detaliată, o adăugăm ca comentariu
            entry = next((e for e in (_covered_entry(m["title"], recent) for m in members) if e), None)
            if entry and entry.get("post_id"):
                cand = max(members, key=detail_score)
                if (cand.get("link") != entry.get("link") and detail_score(cand) >= 400
                        and detail_score(cand) >= 1.8 * entry.get("detail", 0)):
                    FOLLOWUPS.append({"entry": entry, "item": cand})
            continue
        for m in members:
            m.update(relevance.score_item(m))
        top = max(members, key=lambda m: (m["score"], len(m["summary"])))
        close = [m for m in members if m["score"] >= top["score"] - 15]
        direct = [m for m in close if not m.get("domain")]  # surse citite direct, nu prin Google News
        pool = direct or close
        # la egalitate de subiect, linkul postării e un articol text, nu un clip video
        best = max(pool, key=lambda m: (not relevance.is_video(m.get("link", "")), detail_score(m), m["score"]))
        best = dict(best, score=top["score"], level=top["level"])
        best["members"] = sorted(members, key=lambda m: (m.get("link") != best.get("link"), -detail_score(m)))
        reps.append(best)
    return sorted(reps, key=lambda r: r["score"], reverse=True)


def run_followups(posted: list[str]) -> None:
    """Comentariu „Mai multe detalii” la postarea existentă, o singură dată pe postare, în 12 ore."""
    for f in FOLLOWUPS[:2]:
        e, it = f["entry"], f["item"]
        key = f"dc:{e['post_id']}"
        if key in posted or time.time() - e.get("ts", 0) > 12 * 3600:
            continue
        src = re.sub(r"\s+[–-]\s+.*$", "", it.get("publisher") or it.get("source", "")).strip()
        msg = f"📎 Mai multe detalii despre acest subiect: {src} – {it['link']}"
        if DRY_RUN:
            log(f"[detalii] DRY RUN: comentariu la {e['post_id']}: {msg}")
            continue
        try:
            post_comment(e["post_id"], msg)
            posted.append(key)
            log(f"[detalii] am adăugat sursa mai detaliată ({src}) ca un comentariu la {e['post_id']}.")
        except Exception as exc:
            log(f"[detalii] comentariul nu a putut fi adăugat ({exc}).")


def ro_dt(ts: float | None = None) -> datetime:
    return datetime.fromtimestamp(time.time() if ts is None else ts, RO_TZ)


def ro_today() -> str:
    return ro_dt().strftime("%Y-%m-%d")


def posting_budget(posted: list[str]) -> tuple[int, float]:
    """Câte postări mai sunt permise azi și câte minute au trecut de la ultima."""
    stamps = [float(k[5:]) for k in posted if k.startswith("post:")]
    today = ro_today()
    today_count = sum(1 for t in stamps if ro_dt(t).strftime("%Y-%m-%d") == today)
    since_last = (time.time() - max(stamps)) / 60 if stamps else 1e9
    if MAX_PER_DAY <= 0:
        return 10**6, since_last  # fără limită zilnică
    return MAX_PER_DAY - today_count, since_last


def choose(reps: list[dict], posted: list[str], n: int) -> list[dict]:
    """Reguli peste scor: prag minim și fără două postări la rând din aceeași categorie."""
    eligible = [r for r in reps if r["score"] >= MIN_SCORE]
    if not eligible:
        return []
    last_cat = next((k[4:] for k in reversed(posted) if k.startswith("cat:")), None)
    chosen: list[dict] = []
    pool = eligible[:]
    for r in pool:
        if len(chosen) >= n:
            break
        if r["category"] == last_cat and r["category"] != "general" and any(
                x["category"] != last_cat for x in pool if x not in chosen and x is not r):
            continue  # diversitate: altă categorie disponibilă peste prag
        chosen.append(r)
        last_cat = r["category"]
    return chosen or eligible[:n]


# ---------- Gemini ----------

PROMPT = """Ești editorul Paginii de Facebook „Victor Vîlceanu finanțe”, a unui broker român cu 24 de ani de experiență pe piața de capital.
Scrie O postare în limba română despre știrea de mai jos (subiectul a fost deja ales de algoritmul de relevanță).

Reguli:
- primul rând: un titlu concret, cu un emoji potrivit (📈 📉 🏦 💶 🛢️ 🌍) la început: numește subiectul principal
  (compania, instituția sau țara) și faptul-cheie, ideal cu cifra principală (ex. „📉 Hidroelectrica: cheltuieli de personal
  de 191 mil. lei în T3, cu aproape 30% mai mici”). Evită titlurile vagi ca „Mișcări pe piața de capital” sau „Dinamica X”;
- 2–4 propoziții de rezumat, factuale, cu cifrele din știre, scrise cu cuvintele tale (nu copia textul sursei);
- dacă e relevant, o propoziție despre de ce contează pentru un investitor român (BVB, EUR/RON, dobânzi) – fără speculații;
- conținut STRICT informativ: NU face recomandări de investiții (cumpărare/vânzare/păstrare), NU folosi imperative
  adresate cititorului, NU da prețuri-țintă și NU face predicții de preț; fără formulări promoționale sau evaluative
  („atractiv”, „oportunitate”, „potențial de randament”, „subliniază atractivitatea”); NU prelua ținte sau
  prognoze de nivel/preț pentru acțiuni sau indici (ex. „ținta de 7.800 pentru S&P 500”); maximum 3 hashtag-uri;
- maximum 600 de caractere; titlul pe primul rând, urmat de un rând gol, apoi rezumatul;
- gramatică românească corectă: „Rezerva Federală” (nu „Rezervei Federală”/„Rezervele Federale”), acord corect
  între articol și substantiv;
- EXACTITATE: folosește EXCLUSIV faptele din textele de mai jos. Nu adăuga cifre, date, nume, procente,
  cauze sau context pe care nu le găsești acolo (nici din ce știi tu). Păstrează cifrele exact cum apar în sursă
  (fără rotunjiri sau conversii). Dacă sursa nu spune de ce contează știrea, nu inventa o explicație.

Răspunde STRICT în JSON: {{"text": "<postarea>"}}

Știrea (din mai multe surse, dacă există):
{items}
"""


def source_text(item: dict) -> str:
    return "\n".join(f"- [{m['source']}] {m['title']} — {m['summary']}" for m in item.get("members", [item])[:5])


def ask_gemini(item: dict, strict: bool = False, fix_numbers: list[str] | None = None) -> str:
    listing = source_text(item)
    if fix_numbers:
        listing += ("\n\nATENȚIE: varianta anterioară conținea cifre care NU apar în sursă ("
                    + ", ".join(fix_numbers) + "). Folosește numai cifrele scrise exact în textele de mai sus.")
    if strict:
        listing += ("\n\nATENȚIE: varianta anterioară conținea formulări care pot fi citite ca recomandare de investiții. "
                    "Scrie strict informativ: fapte și cifre, fără verbe la imperativ, fără „oportunitate”, „potențial”, "
                    "„atractiv”, „merită”, „buy/sell”, fără prețuri-țintă și fără aprecieri despre evoluția viitoare a prețului.")
    data = _gemini_call(PROMPT.format(items=listing), 0.1)
    text = (data.get("text") or "").strip()
    if not text:
        raise ValueError("Gemini a întors un text gol")
    return tidy_post(text)


_FIXES = [(r"\bRezervei Federală\b", "Rezerva Federală"), (r"\bRezervele Federale\b", "Rezerva Federală"),
          (r"\bca Rezervei Federale să\b", "ca Rezerva Federală să"), (r"\bo astfel a\b", "o astfel de"),
          (r"[ \t]{2,}", " ")]


def tidy_post(text: str) -> str:
    """Titlul pe un rând separat (Gemini scrie uneori totul într-un paragraf) și corecturi recurente."""
    for a, b in _FIXES:
        text = re.sub(a, b, text)
    lines = text.split("\n")
    first = lines[0]
    if len(first) > 140:
        m = re.search(r"(?<=[.!?])\s+(?=[A-ZĂÂÎȘŞȚŢ])|\s+[—–]\s+", first[40:])
        if m:
            cut = 40 + m.start()
            head, rest = first[:cut].rstrip(" .—–"), first[40 + m.end():].lstrip()
            lines = [head, "", rest] + lines[1:]
    elif len(lines) > 1 and lines[1].strip():
        lines.insert(1, "")
    return "\n".join(lines).strip()


# Formulări care pot transforma o postare informativă într-o recomandare de investiții.
FORBIDDEN_IN_POST = [
    "cumpărați", "cumparati", "cumpără acum", "cumpara acum", "vindeți", "vindeti", "vinde acum",
    "recomand", "recomandăm", "recomandam", "merită cumpărat", "merita cumparat", "merită investit",
    "oportunitate", "ocazie de cumpărare", "ocazie de cumparare", "potențial de creștere", "potential de crestere",
    "potențial de randament", "potential de randament", "preț țintă", "pret tinta", "țintă de preț",
    "investiți", "investiti", "să investești", "sa investesti", "de cumpărat", "de cumparat", "atractiv",
    "subevaluat", "supraevaluat", "intrați", "intrati", "poziționați-vă", "pozitionati-va", "buy", "sell",
]


def gemini_text(prompt: str) -> str:
    """Apel Gemini generic, cu răspuns JSON {"text": ...}."""
    if not GEMINI_KEY:
        return "(rezumat indisponibil – lipsește cheia Gemini)"
    return gemini_json(prompt, temperature=0.3).get("text", "").strip()


def gemini_json(prompt: str, temperature: float = 0.1) -> dict:
    """Apel Gemini care întoarce obiectul JSON din răspuns."""
    if not GEMINI_KEY:
        return {}
    return _gemini_call(prompt, temperature)


def gemini_pdf_json(pdf: bytes, prompt: str) -> dict:
    """Gemini citește un PDF (trimis integral) și întoarce JSON."""
    import base64
    if not GEMINI_KEY:
        return {}
    part = {"inline_data": {"mime_type": "application/pdf", "data": base64.b64encode(pdf).decode()}}
    return _gemini_call(prompt, 0.0, [part])


_NUM_RE = re.compile(r"\d+(?:[.,]\d+)*")


def _canon(num: str) -> str:
    """3,9 / 3.9 / 3.90 -> 3.9 ; 1.500 / 1,500 -> 1500 (separator de mii)."""
    parts = re.split(r"[.,]", num)
    if len(parts) > 1 and all(len(p) == 3 for p in parts[1:]):
        return "".join(parts)
    if len(parts) > 2:
        return "".join(parts)
    n = parts[0].lstrip("0") or "0"
    if len(parts) == 2:
        dec = parts[1].rstrip("0")
        return f"{n}.{dec}" if dec else n
    return n


def unverified_numbers(post: str, source: str) -> list[str]:
    """Cifrele din postare care nu apar în textul sursă (exceptând numerele mici, ex. „10 luni”)."""
    src = {_canon(x) for x in _NUM_RE.findall(source)}
    bad = []
    for m in _NUM_RE.finditer(post):
        raw, c = m.group(0), _canon(m.group(0))
        pct = post[m.end():m.end() + 2].lstrip().startswith("%")
        if c in src or (c.isdigit() and int(c) <= 12 and not pct):
            continue
        if raw not in bad:
            bad.append(raw)
    return bad


# prognoze de preț/nivel pentru acțiuni sau indici atribuite unor analiști (MAR art. 20: recomandări ale terților)
_MARKET_SUBJ = re.compile(r"\b(indic\w*|acțiun\w*|actiun\w*|bursa|bursele|s&p|nasdaq|dow|bet|kospi|nikkei|dax|"
                          r"stoxx|ftse|titlurile)\b", re.I)
_FORECAST = re.compile(r"(țint\w*|tint\w*)\s+(de\s+|la\s+|pentru\s+)?[\d.,]+|(țint\w*|tint\w*)\s+pentru\s+(indic|acțiun|actiun|bursa)"
                       r"|(prognozeaz\w*|anticipeaz\w*|prevede|estimeaz\w*|se așteaptă|se asteapta|va atinge|vor atinge|"
                       r"ar putea (urca|scădea|scadea|crește|creste|atinge))[^.]{0,80}?\d+(?:[.,]\d+)?\s*(de\s+)?(%|puncte|la sută)"
                       r"|(reduce|ridică|ridica|majorează|majoreaza|coboară|coboara)\w*\s+ținta|(reduce|ridica)\w*\s+tinta", re.I)
_INVEST_WORDS = re.compile(r"\b(acțiun\w*|actiun\w*|cumpăr\w*|cumpar\w*|vânz\w*|vanz\w*|investitor\w*|portofoli\w*|"
                           r"plasament\w*|dețin\w*|detin\w*)\b", re.I)


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]


def violates_no_advice(text: str) -> list[str]:
    low = text.lower()
    whole = {"buy", "sell", "investiți", "investiti", "intrați", "intrati"}  # doar ca cuvânt întreg (nu „buyback”)
    found = [w for w in FORBIDDEN_IN_POST
             if re.search(rf"(?<![\w]){re.escape(w)}" + (r"(?![\w])" if w in whole else ""), low)]
    if any(w.startswith("recomand") for w in found):
        # „Moody's recomandă consolidarea fiscală” e o știre, nu un sfat de investiții: interzis doar lângă
        # termeni de investiții, în aceeași propoziție
        if not any("recomand" in s.lower() and _INVEST_WORDS.search(s) for s in _sentences(text)):
            found = [w for w in found if not w.startswith("recomand")]
    for s in _sentences(text):
        m = _FORECAST.search(s)
        if m and _MARKET_SUBJ.search(s):
            found.append(f"prognoză de preț: „{m.group(0)[:40]}”")
            break
    return found


def fallback_text(it: dict) -> str:
    """Doar pentru DRY_RUN fără cheie Gemini."""
    return f"📰 {it['title']}\n\nSursa: {it['source']}"


def source_line(p: dict) -> str:
    """Atribuirea sursei, obligatorie în fiecare postare: publicația, site-ul și linkul articolului."""
    primary = next((m for m in p.get("members", []) if m.get("link") == p["link"]), p)
    name = primary.get("publisher") or primary.get("source") or p.get("source", "")
    name = re.sub(r"\s+[–-]\s+.*$", "", name).strip()  # „Bursa.ro – Titlurile zilei” -> „Bursa.ro”
    site = primary.get("domain") or relevance.domain_of(p["link"])
    label = name if site.split(".")[0].lower() in name.lower().replace(" ", "").replace("-", "") else f"{name} ({site})"
    line = f"📰 Sursa: {label}\n🔗 {p['link']}"
    others = []
    for m in p.get("members", []):
        n = re.sub(r"\s+[–-]\s+.*$", "", m.get("publisher") or m.get("source", "")).strip()
        if n and n != name and n not in others:
            others.append(n)
    if others:
        line += "\nSubiect relatat și de: " + ", ".join(others[:4])
    return line


# subiecte recurente: cel mult o postare despre fiecare la ENTITY_GAP_H ore
TOPIC_KEYS = {"opec": "OPEC", "fed": "Fed", "rezerva federală": "Fed", "rezerva federala": "Fed",
              "federal reserve": "Fed", "fomc": "Fed", "banca centrală europeană": "BCE", "european central bank": "BCE",
              "bce": "BCE", "ecb": "BCE", "lagarde": "BCE", "bnr": "BNR", "anaf": "ANAF", "fmi": "FMI", "imf": "FMI",
              "s&p": "rating", "fitch": "rating", "moody": "rating", "deficit": "deficit", "inflați": "inflație",
              "inflati": "inflație", "inflation": "inflație", "trump": "Trump", "nvidia": "NVDA", "spacex": "SpaceX"}
ENTITY_GAP_H = 4
# subiecte macro recurente: cel mult TOPIC_DAILY_CAP știri pe zi despre fiecare (știrile urgente trec oricum)
CAPPED_TOPICS = {"Fed", "BCE", "BNR", "NVDA", "Trump", "inflație", "SP500", "OPEC", "FMI"}
TOPIC_DAILY_CAP = 3


def entities(p: dict) -> set[str]:
    """Emitenții și subiectele recurente din titlul știrii (ex. {'H2O'}, {'OPEC'})."""
    t = relevance._norm(p.get("title", ""))
    ents = set(relevance.extract_tickers(t))
    # „S&P 500” e un indice, nu agenția de rating S&P
    tf = re.sub(r"s&p\s*(500|futures|index)", " indicele sp500 ", relevance._fold(t))
    if "sp500" in tf:
        ents.add("SP500")
    for k, v in TOPIC_KEYS.items():
        if re.search(r"(?<![a-z])" + re.escape(relevance._fold(k)) + r"(?![a-z])", tf):
            ents.add(v)
    return ents


EVENT_WINDOW_H = 36
_WEEKDAYS = {"luni": 0, "marti": 1, "miercuri": 2, "joi": 3, "vineri": 4, "monday": 0, "tuesday": 1,
             "wednesday": 2, "thursday": 3, "friday": 4}


# cuvinte prea comune ca să identifice un eveniment (rădăcini de 5 litere, fără diacritice)
_GENERIC_ROOTS = {"euro", "milio", "milia", "mld", "mil", "lei", "dolar", "pana", "peste", "acest", "treia", "anul",
                  "dupa", "catre", "unor", "prin", "fata", "noua", "luni", "bursa", "burse", "actiu", "compa", "grupu",
                  "romania", "roman", "sua", "pentr", "dintr", "intr", "unei", "unui", "este", "fost", "vor", "will",
                  "says", "after", "billi", "milli", "stock", "share", "year", "first", "new", "into", "amid"}


def _event_numbers(title: str) -> set[str]:
    out = set()
    for n in re.findall(r"\d+(?:[.,]\d+)?", title):
        v = n.replace(",", ".")
        try:
            x = float(v)
        except ValueError:
            continue
        if 1990 <= x <= 2035 or (x <= 10 and "." not in v):  # anii și numerele mici întregi nu identifică evenimentul
            continue
        out.add(v.rstrip("0").rstrip(".") if "." in v else v)
    return out


# cuvinte cu majusculă care nu sunt nume de entități (început de titlu, instituții generice, agenții de presă)
_GENERIC_CAPS = {relevance._fold(w) for w in """bursa bursei bursele valori bucuresti bucurești ministerul ministerului
finantelor finanțelor guvernul guvernului statul statului romania românia romaniei româniei romanii românii banca bancii
băncii bancile băncile compania companiei grupul grupului societatea consiliul consiliului autoritatea comisia comisiei
europeana europeană uniunea statele unite americanii chinezi anunt anunț exclusiv ultima update breaking jurnal bursier
interviu interviuri urmariti urmăriți reuters cnbc euronews mediafax agerpres europa china rusia ucraina germania franta
franța italia pilonul fondul fondurile fondurilor agentia agenția presedintele președintele premierul ministrul directorul
seful șeful deschiderea astazi astăzi mesajul raport raportul analiza analiză piata piața pietele piețele economia
economiei capital decizia eșecul esecul platforma angajatii angajații angajaţii cheltuiala impactul produc producatorii
producătorii fabrici sprint investitie investiție investitia investiția investitii investiții proiectul
proiecte proiectului comunicat comunicatul afacerea afacerile acordul contractul tranzactia tranzacția oferta oferte
lista profit pierderi venituri dobanda dobânda inflatia inflația bugetul bugetului""".split()}


def _proper_names(title: str) -> tuple[set[str], set[str]]:
    """Nume proprii din titlurile românești: (în interiorul titlului, inclusiv primul cuvânt).
    Titlurile englezești (Title Case) nu au nume proprii deductibile din majuscule."""
    words = re.findall(r"\b[\w&]{3,}", title)
    if words and sum(w[0].isupper() for w in words) / len(words) > 0.5:
        return set(), set()
    mid, first = set(), set()
    for m in re.finditer(r"\b([A-ZĂÂÎȘŞȚŢ][a-zăâîșşțţ]{4,})\b", title):
        f = relevance._fold(m.group(1))
        if f in _GENERIC_CAPS:
            continue
        before = title[:m.start()].rstrip()
        (first if not before or before[-1] in ".!?:„\"" else mid).add(f[:6])
    return mid, mid | first


def event_sig(title: str) -> dict:
    """Amprenta evenimentului: emitenți/subiecte, nume proprii, cifre, rădăcini de cuvinte, ziua săptămânii."""
    tf = relevance._fold(title)
    mid, allp = _proper_names(title)
    return {"ents": entities({"title": title}), "nums": _event_numbers(title),
            "roots": {w[:5] for w in relevance._tokens(title)}, "pmid": mid, "pall": allp,
            "days": {v for k, v in _WEEKDAYS.items() if re.search(rf"\b{k}\b", tf)}}


def same_event(a: dict, b: dict, hours_apart: float = 99) -> bool:
    """Aceeași știre spusă altfel (ex. „Electrica: împrumuturi de 355 mil. euro” azi și mâine, din altă sursă):
    același emitent/subiect/nume propriu ȘI (aceeași cifră SAU cuvinte-cheie comune, în afară de nume:
    3 pentru emitenți și subiecte, 2 pentru nume proprii fără cod bursier)."""
    shared = a["ents"] & b["ents"]
    names_p = (a.get("pmid", set()) & b.get("pall", set())) | (a.get("pall", set()) & b.get("pmid", set()))
    if not shared and not names_p:
        return False
    if a["days"] and b["days"] and not (a["days"] & b["days"]):
        return False  # ex. închiderea bursei de joi vs cea de vineri
    if a["nums"] & b["nums"]:
        return True
    names = {relevance._fold(n)[:5] for s in shared for n in [s] + relevance.TICKERS.get(s, [])} | names_p
    common = {w for w in a["roots"] & b["roots"] - _GENERIC_ROOTS
              if not w.isdigit() and not any(w.startswith(n[:4]) or n.startswith(w[:4]) for n in names)}
    need = 2 if names_p and not shared else 3
    return len(common) >= need


def news_quota() -> tuple[int, int]:
    """(știri publicate azi, câte sunt permise până acum): cota zilnică se deschide treptat între 07:00 și 22:00,
    ca locurile să nu se consume dimineața și știrile importante de după-amiază să mai aibă loc."""
    now = ro_dt()
    today = now.strftime("%Y-%m-%d")
    done = sum(1 for e in extras.load_log()
               if e.get("kind") == "news" and ro_dt(e.get("ts", 0)).strftime("%Y-%m-%d") == today)
    frac = min(1.0, max(0.0, (now.hour + now.minute / 60 - 7) / 15))
    return done, min(MAX_NEWS_PER_DAY, 2 + math.ceil(frac * (MAX_NEWS_PER_DAY - 2)))


def topics_at_cap() -> set[str]:
    """Subiectele macro care au atins azi plafonul de TOPIC_DAILY_CAP postări."""
    today, cnt = ro_today(), {}
    for e in extras.load_log():
        if e.get("kind") == "news" and ro_dt(e.get("ts", 0)).strftime("%Y-%m-%d") == today:
            for t in entities(e) & CAPPED_TOPICS:
                cnt[t] = cnt.get(t, 0) + 1
    return {t for t, n in cnt.items() if n >= TOPIC_DAILY_CAP}


def recent_entities(posted: list[str] | None = None, hours: float = ENTITY_GAP_H) -> set[str]:
    """Emitenții și subiectele știrilor publicate în ultimele `hours` ore (din jurnalul postărilor)."""
    cutoff = time.time() - hours * 3600
    out: set[str] = set()
    for e in extras.load_log():
        if e.get("kind") == "news" and e.get("ts", 0) >= cutoff:
            out |= entities(e)
    return out


def gemini_paused(posted: list[str]) -> float:
    """Minutele de pauză rămase după epuizarea cotei Gemini (0 = fără pauză)."""
    ts = [float(k[3:]) for k in posted if k.startswith("gq:")]
    if not ts:
        return 0
    left = GEMINI_PAUSE_MIN - (time.time() - max(ts)) / 60
    return max(0, left)


def source_substance(p: dict) -> int:
    """Câte caractere de conținut real (titlu + rezumat, fără repetiții) au sursele știrii."""
    seen, total = set(), 0
    for m in p.get("members", [p]):
        for part in (m.get("title", ""), m.get("summary", "")):
            k = part.strip().lower()[:80]
            if k and k not in seen:
                seen.add(k)
                total += len(part.strip())
    return total


_ARTIFACT_RX = re.compile(
    r"\b(wait|actually|hmm+|oops|let me|i mean|correction|scratch that|stai puțin|de fapt nu|mă corectez|ma corectez)\b"
    r"|\.\.\.\s*(de fapt|adică|adica|nu,)"
    r"|\d(?!(?:mld|mil|lei|ron|eur|usd|bps|pp|mw|gw|kwh|mwh|tw|km|kg|ha)\b)[a-zăâîșț]{4,}", re.I)


def model_artifacts(text: str) -> list[str]:
    """Urme ale „gândirii” modelului rămase în text (ex. „de la 7500anterior... wait, de la 10000”)."""
    body = re.sub(r"https?://\S+|#\w+", " ", text)
    return [m.group(0) for m in _ARTIFACT_RX.finditer(body)][:3]


def write_post(p: dict) -> tuple[str, str]:
    """Redactează postarea cu Gemini și o verifică. Întoarce (text, problemă); problemă goală = se poate publica."""
    if source_substance(p) < 120:
        return "", "sursa nu are conținut suficient (doar un titlu scurt)"
    text = ask_gemini(p)
    bad = violates_no_advice(text)
    if bad:
        log(f"Textul conține formulări de tip recomandare ({', '.join(bad)}); îl regenerez.")
        text = ask_gemini(p, strict=True)
        bad = violates_no_advice(text)
        if bad:
            return text, f"formulări de tip recomandare ({', '.join(bad)})"
    src = source_text(p)
    wrong = unverified_numbers(text, src)
    if wrong:
        log(f"Cifre care nu apar în sursă ({', '.join(wrong)}); regenerez.")
        text = ask_gemini(p, fix_numbers=wrong)
        wrong = unverified_numbers(text, src) or violates_no_advice(text)
        if wrong:
            return text, f"textul nu se potrivește cu sursa ({', '.join(wrong)})"
    junk = model_artifacts(text)
    if junk:
        log(f"Textul conține resturi de redactare ({', '.join(junk)}); îl regenerez.")
        text = ask_gemini(p, strict=True)
        junk = model_artifacts(text) or unverified_numbers(text, src) or violates_no_advice(text)
        if junk:
            return text, f"text neîngrijit sau neverificat ({', '.join(junk)})"
    if len(text) > 900:
        return text, "text prea lung"
    if len(re.sub(r"#\w+", "", text).strip()) < 120:
        return text, "textul generat nu are conținut informativ"
    return text, ""


# ---------- Facebook ----------

_KNOWN_SYMS: set[str] | None = None


def known_bvb_symbols() -> set[str]:
    """Simbolurile acțiunilor BVB: lista din filtre + tot ce s-a tranzacționat în ultimele zile + BET-Plus."""
    global _KNOWN_SYMS
    if _KNOWN_SYMS is None:
        syms = set(relevance.BVB_SYMBOLS)
        try:
            days = bvbdata.load().get("days", {})
            for k in sorted(days)[-10:]:
                syms.update(row[0] for row in days[k] if row and isinstance(row[0], str))
        except Exception:
            pass
        try:
            syms.update(bvbevents.load().get("indici", {}).get("betplus", []))
        except Exception:
            pass
        _KNOWN_SYMS = {x.upper() for x in syms if x}
    return _KNOWN_SYMS


_SYM_TAG = re.compile(r"#([A-Z][A-Z0-9]{0,7})\b")
_SYM_BULLET = re.compile(r"(?:^|\n)\s*(?:[•\-–]\s+(?:[^\n]*?–\s+)?)?([A-Z][A-Z0-9]{0,7})\s+\(")
_SYM_HEAD = re.compile(r"^\W*\s*([A-Z][A-Z0-9]{0,7})\s+\(")


def post_symbols(message: str) -> set[str]:
    """Emitenții BVB dintr-o postare: hashtag-uri (#TLV) și rânduri de forma „• TLV (Banca…)”."""
    # #BVB e hashtag-ul general al postărilor despre bursă, nu simbolul acțiunii Bursei (BVB)
    found = (set(_SYM_TAG.findall(message)) - {"BVB"}) | set(_SYM_BULLET.findall(message))
    m = _SYM_HEAD.search(message.split("\n", 1)[0][4:] if message else "")
    if m:
        found.add(m.group(1))
    return found & known_bvb_symbols()


def _telegram(cat, message: str, image: bytes | None = None, syms=None) -> None:
    """Trimite postarea abonaților Telegram care au bifat categoria ei sau urmăresc emitenții din ea."""
    symbols = set(syms or ()) | post_symbols(message)
    if not cat and not symbols:
        return
    try:
        telegram_bot.notify(cat, message, log, image=image, symbols=symbols)
    except Exception as exc:
        log(f"[telegram] eroare la trimitere: {exc}")


def publish(message: str, link: str, tg: str | None = "edu", syms=None) -> str:
    """Publică pe Pagină. `tg`: categoria Telegram a postării („ro”, „world”, „edu” sau None)."""
    url = f"https://graph.facebook.com/{GRAPH_VERSION}/{PAGE_ID}/feed"
    data = {"message": message, "access_token": PAGE_TOKEN}
    if link:
        data["link"] = link
    resp = requests.post(url, data=data, timeout=30)
    data = resp.json()
    if resp.status_code != 200 or "id" not in data:
        raise RuntimeError(f"Graph API {resp.status_code}: {data.get('error', data)}")
    _telegram(tg, message, syms=syms)
    return data["id"]


def publish_photo(image: bytes, caption: str, tg: str | None = "edu", syms=None) -> str:
    url = f"https://graph.facebook.com/{GRAPH_VERSION}/{PAGE_ID}/photos"
    resp = requests.post(url, data={"caption": caption, "access_token": PAGE_TOKEN},
                         files={"source": ("cifrele-lunii.png", image, "image/png")}, timeout=60)
    data = resp.json()
    if resp.status_code != 200 or not (data.get("post_id") or data.get("id")):
        raise RuntimeError(f"Graph API {resp.status_code}: {data.get('error', data)}")
    _telegram(tg, caption, image, syms=syms)
    return data.get("post_id") or data["id"]


def _debug(token: str) -> dict:
    return requests.get(
        f"https://graph.facebook.com/{GRAPH_VERSION}/debug_token",
        params={"input_token": token, "access_token": token}, timeout=20,
    ).json().get("data", {})


def _fmt_exp(exp) -> str:
    if exp == 0:
        return "nu expiră"
    if not exp:
        return "necunoscut"
    days = (exp - time.time()) / 86400
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(exp)) + f" (peste {days:.0f} zile)"


def resolve_page_token() -> str:
    """Acceptă fie un token de Pagină, fie un token de utilizator de lungă durată.
    Din tokenul de utilizator obține tokenul Paginii (care, derivat dintr-un token lung, nu expiră)."""
    global PAGE_TOKEN
    try:
        info = _debug(PAGE_TOKEN)
    except Exception as exc:
        log(f"Nu am putut verifica tokenul: {exc}")
        return PAGE_TOKEN
    log(f"Token din secret: tip={info.get('type')}, valid={info.get('is_valid')}, expiră: {_fmt_exp(info.get('expires_at'))}")
    if not info.get("is_valid"):
        alerts.raise_alert(alerts.TOKEN_BAD,
                           "Tokenul Facebook din secretul FB_PAGE_TOKEN nu mai este valid, deci botul nu poate publica.\n\n"
                           f"Detalii Meta: {info.get('error', {}).get('message', 'necunoscute')}\n\n"
                           "Generează un token nou în Graph API Explorer și pune-l în secretul FB_PAGE_TOKEN.",
                           log, DRY_RUN)
    else:
        alerts.resolve_alert(alerts.TOKEN_BAD, log=log, dry_run=DRY_RUN)
    exp = info.get("expires_at") or 0
    if exp and exp - time.time() < 7 * 86400:
        log("ATENȚIE: tokenul expiră în mai puțin de 7 zile – generează unul nou.")
        alerts.raise_alert(alerts.TOKEN_EXPIRING, f"Tokenul Facebook expiră la {_fmt_exp(exp)}. "
                           "Generează unul nou și actualizează secretul FB_PAGE_TOKEN.", log, DRY_RUN)
    else:
        alerts.resolve_alert(alerts.TOKEN_EXPIRING, log=log, dry_run=DRY_RUN)
    if info.get("type") != "USER":
        return PAGE_TOKEN
    resp = requests.get(
        f"https://graph.facebook.com/{GRAPH_VERSION}/me/accounts",
        params={"fields": "id,name,access_token", "access_token": PAGE_TOKEN}, timeout=20,
    ).json()
    pages = resp.get("data", [])
    wanted = PAGE_NAME.lower()
    for pg in pages:
        if wanted in pg.get("name", "").lower():
            log(f"Folosesc tokenul Paginii „{pg['name']}”.")
            PAGE_TOKEN = pg["access_token"]
            return PAGE_TOKEN
    raise RuntimeError(f"Pagina care conține „{PAGE_NAME}” nu a fost găsită: {[p.get('name') for p in pages] or resp}")


def post_comment(post_id: str, message: str) -> None:
    r = requests.post(f"https://graph.facebook.com/{GRAPH_VERSION}/{post_id}/comments",
                      data={"message": message, "access_token": PAGE_TOKEN}, timeout=30)
    if r.status_code != 200:
        raise RuntimeError(f"Graph API {r.status_code}: {r.json().get('error', r.text)}")


def run_revista(reps: list[dict], posted: list[str], slot: str) -> None:
    items = revista.select(reps, MIN_SCORE)
    if len(items) < revista.MIN_ITEMS:
        log(f"[revista {slot}:00] doar {len(items)} subiecte între {revista.MIN_SCORE} și {MIN_SCORE}; mai aștept.")
        return
    titles = revista.translate_titles(items, gemini_json if GEMINI_KEY else None, unverified_numbers, log)
    text, comment = revista.build(items, titles, slot)
    bad = violates_no_advice(text)
    if bad:
        log(f"[revista] conține formulări de tip recomandare ({', '.join(bad)}); nu public.")
        return
    note = ("🤖 Titlurile din sursele străine sunt traduse automat cu ajutorul inteligenței artificiale.\n"
            if any(i.get("region") != "ro" for i in items) else "")
    message = f"{text}\n\n{note}{DISCLAIMER}"
    if DRY_RUN:
        log(f"----- DRY RUN revista {slot}:00 -----\n{message}\n--- primul comentariu ---\n{comment}\n-------------------")
        return
    post_id = publish(message, None)
    log(f"[revista {slot}:00] publicată: {post_id} ({len(items)} subiecte)")
    try:
        post_comment(post_id, comment)
    except Exception as exc:
        log(f"[revista] comentariul cu linkuri a eșuat ({exc}); îl pun în postare.")
        try:
            requests.post(f"https://graph.facebook.com/{GRAPH_VERSION}/{post_id}",
                          data={"message": f"{message}\n\n{comment}", "access_token": PAGE_TOKEN}, timeout=30)
        except Exception:
            pass
    for r in items:
        for m in r["members"]:
            posted.extend([m["key"], m["tkey"]])
    posted.append(f"x:revista-{slot}:{ro_today()}")
    extras.append_log({"ts": time.time(), "kind": "revista", "title": text.splitlines()[0], "post_id": post_id,
                       "items": [{"title": r["title"], "source": r.get("publisher") or r.get("source"),
                                  "link": r["link"]} for r in items]})


LECTII_FILE = Path(__file__).parent / "lectii.json"
LESSONS_WARN = 14  # cu câte lecții rămase înainte de final trimitem alerta


def lectie_text(posted: list[str]) -> tuple[str, str, int, int] | None:
    """Următoarea lecție nepublicată, în ordinea din lectii.json: (id, text, număr, câte rămân după ea)."""
    lessons = json.loads(LECTII_FILE.read_text(encoding="utf-8"))
    done = {k[3:] for k in posted if k.startswith("lc:")}
    left = [x for x in lessons if x["id"] not in done]
    if not left:
        return None
    x = left[0]
    nr = len(done) + 1
    parts = [f"💡 Educație financiară pentru investitori | Lecția {nr}: {x['titlu']}", "",
             f"📌 Pe scurt: {x['scurt']}", "",
             "🧠 Explicat simplu:", x["explicat"], "",
             f"✅ De reținut: {x['retine']}", "",
             f"🤔 Întrebarea zilei: {x['intrebare']}", "💬 Scrie răspunsul tău în comentarii.", "",
             f"📚 Sursa: {x['sursa']}", "",
             "#educatiefinanciara #investitii"]
    return x["id"], "\n".join(parts), nr, len(left) - 1


def run_lectie(posted: list[str], key: str) -> None:
    try:
        got = lectie_text(posted)
        if not got:
            log("[lecție] nu mai sunt lecții nepublicate în lectii.json.")
            alerts.raise_alert(alerts.LESSONS_LOW, "Toate lecțiile din lectii.json au fost publicate. Cere-i lui "
                               "Claude următorul pachet de lecții.", log, DRY_RUN)
            return
        lid, text, nr, remaining = got
        bad = violates_no_advice(text)
        if bad:
            log(f"[lecție] conține formulări de tip recomandare ({', '.join(bad)}); nu public.")
            return
        message = f"{text}\n\n{DISCLAIMER}"
        if DRY_RUN:
            log(f"[lecție] DRY RUN (lecția {nr}, {lid}; mai rămân {remaining}):\n{message}")
            return
        pid = publish(message, None)
        posted += [key, f"lc:{lid}"]
        extras.append_log({"ts": time.time(), "kind": "lectie", "title": text.splitlines()[0],
                           "source": "lecții scrise manual, surse oficiale", "post_id": pid})
        log(f"[lecție] publicată: {pid} (lecția {nr}, {lid}; mai rămân {remaining})")
        if remaining <= LESSONS_WARN:
            alerts.raise_alert(alerts.LESSONS_LOW, f"Mai sunt {remaining} lecții nepublicate în lectii.json "
                               f"(aproximativ {remaining} zile). Cere-i lui Claude următorul pachet de lecții.",
                               log, DRY_RUN)
        else:
            alerts.resolve_alert(alerts.LESSONS_LOW, log=log, dry_run=DRY_RUN)
    except Exception as exc:
        log(f"[lecție] nu am publicat: {exc}")


def _simple_post(posted: list[str], key: str, tag: str, build, empty_msg: str) -> None:
    """Construiește textul cu build(); None = nimic de publicat azi (se marchează ca făcut)."""
    try:
        text = build()
    except Exception as exc:
        log(f"[{tag}] datele nu au putut fi citite ({exc}); reîncerc la rularea următoare.")
        return
    if not text:
        log(f"[{tag}] {empty_msg}; nu public.")
        posted.append(key)
        return
    bad = violates_no_advice(text)
    if bad:
        log(f"[{tag}] conține formulări de tip recomandare ({', '.join(bad)}); nu public.")
        posted.append(key)
        return
    message = f"{text}\n\n{DISCLAIMER}"
    if DRY_RUN:
        log(f"[{tag}] DRY RUN:\n{message}")
        return
    try:
        pid = publish(message, None)
    except Exception as exc:
        log(f"[{tag}] nu am publicat: {exc}")
        return
    posted.append(key)
    extras.append_log({"ts": time.time(), "kind": tag, "title": text.splitlines()[0], "source": "bvb.ro", "text": text,
                       "post_id": pid})
    log(f"[{tag}] publicat: {pid}")


def run_cifre(posted: list[str], key: str, now: datetime) -> None:
    try:
        got = cifre.build(now.date())
    except Exception as exc:
        log(f"[cifre] datele nu au putut fi citite ({exc}); reîncerc la rularea următoare.")
        return
    if not got:
        log("[cifre] performanța indicilor BVB nu este disponibilă; reîncerc.")
        return
    img, text = got
    bad = violates_no_advice(text)
    if bad:
        log(f"[cifre] formulări de tip recomandare ({', '.join(bad)}); nu public.")
        posted.append(key)
        return
    message = f"{text}\n\n{DISCLAIMER}"
    if DRY_RUN:
        Path("cifrele-lunii.png").write_bytes(img)
        log(f"[cifre] DRY RUN (imagine {len(img) // 1024} KB):\n{message}")
        return
    try:
        pid = publish_photo(img, message)
    except Exception as exc:
        log(f"[cifre] nu am publicat: {exc}")
        return
    posted.append(key)
    extras.append_log({"ts": time.time(), "kind": "cifre", "title": text.splitlines()[0], "source": "bvb.ro; bnr.ro", "post_id": pid})
    log(f"[cifre] publicat: {pid}")


def run_topbvb(posted: list[str], key: str, now: datetime) -> None:
    try:
        got = topbvb.build(now.date())
    except Exception as exc:
        log(f"[top BVB] datele BVB nu au putut fi citite ({exc}); reîncerc la rularea următoare.")
        return
    if not got:
        log("[top BVB] nu sunt destule date de tranzacționare pentru săptămâna trecută; nu public.")
        posted.append(key)
        return
    text, meta = got
    bad = violates_no_advice(text)
    if bad:
        log(f"[top BVB] conține formulări de tip recomandare ({', '.join(bad)}); nu public.")
        return
    message = f"{text}\n\n{DISCLAIMER}"
    fmt = lambda lst: ", ".join(f"{x['symbol']} {x['pct']:+.2f}%" for x in lst)
    log(f"[top BVB] {meta['days']} zile, {meta['liquid']} din {meta['shares']} acțiuni peste pragul de rulaj; "
        f"creșteri: {fmt(meta['up'])}; scăderi: {fmt(meta['down'])}")
    if DRY_RUN:
        log(f"[top BVB] DRY RUN:\n{message}")
        return
    try:
        image = grafice.bars("Topul săptămânii la BVB", meta.get("period", ""),
                             [(x["symbol"], x["pct"]) for x in meta["up"]] +
                             [(x["symbol"], x["pct"]) for x in meta["down"][::-1]],
                             "Sursa: Bursa de Valori București – sumarul zilnic de tranzacționare")
    except Exception as exc:
        log(f"[top BVB] graficul nu a putut fi desenat ({exc}); public doar textul.")
        image = None
    try:
        pid = publish_photo(image, message) if image else publish(message, None)
    except Exception as exc:
        log(f"[top BVB] nu am publicat: {exc}")
        return
    posted.append(key)
    extras.append_log({"ts": time.time(), "kind": "topbvb", "title": text.splitlines()[0],
                       "source": "Bursa de Valori București (bvb.ro)", "post_id": pid})
    log(f"[top BVB] publicat: {pid}")


def _due(posted: list[str], key: str, cond: bool, force: list[str], name: str) -> bool:
    return (name in force) or (cond and key not in posted)


def run_anul(posted: list[str], key: str, now: datetime) -> None:
    try:
        got = cifre.year_post(now.date())
    except Exception as exc:
        log(f"[anul] datele nu au putut fi citite ({exc}); reîncerc la rularea următoare.")
        return
    if not got:
        log("[anul] datele BVB pentru bilanțul anului nu sunt disponibile; reîncerc.")
        return
    text, image = got
    bad = violates_no_advice(text)
    if bad:
        log(f"[anul] formulări de tip recomandare ({', '.join(bad)}); nu public.")
        return
    message = f"{text}\n\n{DISCLAIMER}"
    if DRY_RUN:
        log(f"[anul] DRY RUN (cu imagine: {bool(image)}):\n{message}")
        return
    try:
        pid = publish_photo(image, message) if image else publish(message, None)
    except Exception as exc:
        log(f"[anul] nu am publicat: {exc}")
        return
    posted.append(key)
    extras.append_log({"ts": time.time(), "kind": "anul", "title": text.splitlines()[0], "source": "bvb.ro, bnr.ro",
                       "text": text, "post_id": pid})
    log(f"[anul] publicat: {pid}")


def run_citat(posted: list[str], key: str) -> None:
    """Citatul zilei: prima dată creează postarea (care se evidențiază manual pe Pagină), apoi îi schimbă textul
    în fiecare dimineață, ca ea să rămână în secțiunea „Evidențiate”."""
    text = citate.post_text(ro_dt().date())
    st = citate.load()
    if DRY_RUN:
        log(f"[citat] DRY RUN ({'editare ' + st['post_id'] if st.get('post_id') else 'postare nouă'}):\n{text}")
        return
    pid = st.get("post_id")
    if pid:
        r = requests.post(f"https://graph.facebook.com/{GRAPH_VERSION}/{pid}",
                          data={"message": text, "access_token": PAGE_TOKEN}, timeout=30)
        if r.status_code == 200 and r.json().get("success", True):
            st["date"] = ro_today()
            citate.save(st)
            posted.append(key)
            log(f"[citat] textul postării evidențiate {pid} a fost schimbat.")
            return
        log(f"[citat] nu am putut edita postarea {pid} ({r.status_code}: {r.text[:200]}); o creez din nou.")
        alerts.raise_alert("CITAT", "Postarea „Citatul zilei” n-a putut fi editată; botul a creat una nouă, "
                                    "care trebuie evidențiată din nou pe Pagină.", log)
    try:
        pid = publish(text, None, tg=None)
    except Exception as exc:
        log(f"[citat] nu am publicat: {exc}")
        return
    citate.save({"post_id": pid, "date": ro_today(), "created": ro_today()})
    posted.append(key)
    log(f"[citat] postare nouă {pid} – de evidențiat pe Pagină.")


EVENT_GAP_MIN = 20  # minute între două postări despre evenimentele emitenților


def run_bvb_events(posted: list[str]) -> None:
    """O postare pe rulare despre un raport nou al unui emitent din BET-Plus (cifrele verificate în PDF)."""
    if not GEMINI_KEY or gemini_paused(posted):
        return
    last = max((e.get("ts", 0) for e in extras.load_log() if str(e.get("kind", "")).startswith("bvb-")), default=0)
    if (time.time() - last) / 60 < EVENT_GAP_MIN and not DRY_RUN:
        return
    try:
        nxt = bvbevents.next_post(gemini_json, log, ro_dt().date(), dry_run=DRY_RUN)
    except GeminiQuota as exc:
        log(f"[evenimente BVB] {exc}; reîncerc după pauză.")
        posted[:] = [k for k in posted if not k.startswith("gq:")] + [f"gq:{time.time():.0f}"]
        return
    except Exception as exc:
        log(f"[evenimente BVB] eroare: {exc}")
        return
    if not nxt:
        return
    key, kind, text = nxt
    bad = violates_no_advice(text)
    if bad:
        log(f"[evenimente BVB] {kind}: formulări de tip recomandare ({', '.join(bad)}); nu public.")
        if not DRY_RUN:
            bvbevents.mark(key, kind, False)
        return
    message = f"{text}\n\n{DISCLAIMER}"
    if DRY_RUN:
        log(f"[evenimente BVB] DRY RUN ({kind}):\n{message}")
        return
    try:
        pid = publish(message, None, tg="ro")
    except Exception as exc:
        log(f"[evenimente BVB] nu am publicat: {exc}")
        bvbevents.mark(key, kind, False)
        return
    bvbevents.mark(key, kind, True)
    extras.append_log({"ts": time.time(), "kind": f"bvb-{kind}", "title": text.splitlines()[0], "source": "bvb.ro",
                       "text": text, "post_id": pid})
    log(f"[evenimente BVB] publicat ({kind}): {pid}")


def run_anunturi(posted: list[str]) -> None:
    """Publică o singură dată fiecare anunț din anunturi.json (textul e aprobat în prealabil de administrator)."""
    try:
        items = json.loads(Path(__file__).with_name("anunturi.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    for a in items:
        key = f"an:{a.get('id')}"
        if not a.get("id") or not a.get("text") or key in posted:
            continue
        bad = violates_no_advice(a["text"])
        if bad:
            log(f"[anunț] {a['id']}: formulări de tip recomandare ({', '.join(bad)}); nu public.")
            continue
        if DRY_RUN:
            log(f"[anunț] DRY RUN {a['id']}:\n{a['text']}")
            continue
        if a.get("edit"):  # actualizarea textului unei postări existente (aprobată de administrator)
            try:
                r = requests.post(f"https://graph.facebook.com/{GRAPH_VERSION}/{a['edit']}",
                                  data={"message": a["text"], "access_token": PAGE_TOKEN}, timeout=30)
                ok = r.ok and r.json().get("success", False)
            except Exception as exc:
                ok = False
                log(f"[anunț] {a['id']}: editarea a eșuat ({exc})")
            if not ok:
                log(f"[anunț] {a['id']}: editarea postării {a['edit']} nu a reușit; reîncerc la rularea următoare.")
                continue
            posted.append(key)
            log(f"[anunț] postarea {a['edit']} a fost actualizată ({a['id']}).")
            return
        try:
            pid = publish(a["text"], a.get("link"), tg=None)
        except Exception as exc:
            log(f"[anunț] {a['id']} nu a fost publicat: {exc}")
            continue
        posted.append(key)
        extras.append_log({"ts": time.time(), "kind": "anunt", "title": a["text"].splitlines()[0],
                           "source": "", "text": a["text"], "post_id": pid})
        log(f"[anunț] publicat {a['id']}: {pid}")
        return  # cel mult un anunț pe rulare


def notify_raw_reports() -> None:
    """Rapoartele curente noi de la BVB (cele care nu devin postare pe Pagină), doar pentru cei care urmăresc emitentul."""
    raw = list(bvbevents.NEW_RAW)
    if not raw or DRY_RUN:
        return
    followed = telegram_bot.followed_symbols(log)
    items: dict[str, list[str]] = {}
    for r in raw:
        if r["symbol"] not in followed:
            continue
        link = r.get("url") or r.get("pdf") or "https://m.bvb.ro/FinancialInstruments/SelectedData/CurrentReports"
        items.setdefault(r["symbol"], []).append(f"• {r['symbol']} – {r['desc'][:180]} ({r['date']})\n  {link}")
    if items:
        telegram_bot.send_to_followers(
            items, "📄 Rapoarte curente noi la BVB, pentru emitenții tăi",
            "📰 Sursa: Bursa de Valori București – rapoarte curente. Informație, nu recomandare de investiții.", log)


def next_trading_day(d):
    x = d + timedelta(days=1)
    while not bvbinfo.is_trading_day(x):
        x += timedelta(days=1)
    return x


def reminder_items(today, divs=None, agas=None, cal=None) -> dict[str, list[str]]:
    """Rândurile de reamintire pe emitent: ultima zi cu drept la dividend (azi / următoarea zi de
    tranzacționare), AGA în următoarele zile și rezultatele anunțate în calendarul financiar BVB."""
    nxt = next_trading_day(today)
    items: dict[str, list[str]] = {}
    for x in (divs if divs is not None else bvbinfo.dividends()):
        cum = bvbinfo.prev_trading_day(x["ex"])
        when = "azi" if cum == today else (f"în următoarea zi de tranzacționare, {bvbinfo.fmt_date(cum, True)}"
                                           if cum == nxt else None)
        if when:
            items.setdefault(x["symbol"], []).append(
                f"• {x['symbol']}: {when} este ultima zi cu drept la dividendul de {x['dividend_txt']} lei brut/acțiune "
                f"(data ex: {bvbinfo.fmt_date(x['ex'], True)}).")
    for a in (agas if agas is not None else bvbevents.upcoming(today, days=4)):
        items.setdefault(a["symbol"], []).append(
            f"• {a['symbol']}: adunarea acționarilor are loc pe {bvbinfo.fmt_date(a['date'], True)} – {a['event']}.")
    for e in (cal if cal is not None else bvbinfo.financial_calendar()):
        if today <= e["date"] <= nxt and re.search(r"rezultat|raport", e["event"], re.I):
            items.setdefault(e["symbol"], []).append(
                f"• {e['symbol']}: {bvbinfo.fmt_date(e['date'], True)} – {e['event']} (calendarul financiar BVB).")
    return items


def run_personal_reminders(posted: list[str], now) -> None:
    key = f"tg:rem:{now.strftime('%Y-%m-%d')}"
    hm = now.hour * 60 + now.minute
    if key in posted or not (8 * 60 <= hm < 11 * 60) or not bvbinfo.is_trading_day(now.date()):
        return
    followed = telegram_bot.followed_symbols(log)
    if not followed:
        return
    try:
        items = {k: v for k, v in reminder_items(now.date()).items() if k in followed}
    except Exception as exc:
        log(f"[reamintiri] datele BVB nu au putut fi citite ({exc}); reîncerc la rularea următoare.")
        return
    if DRY_RUN:
        log(f"[reamintiri] DRY RUN: {items}")
        return
    telegram_bot.send_to_followers(
        items, "🔔 Reamintiri pentru emitenții tăi",
        "📰 Sursa: Bursa de Valori București (dividende, rapoarte curente, calendar financiar). "
        "Informație, nu recomandare de investiții.", log)
    posted.append(key)


def run_sezon(posted: list[str], now, force) -> None:
    """Tabelul zilei în sezonul de raportări: 19:30–22:00, doar dacă azi au raportat cel puțin 2 emitenți."""
    today = now.strftime("%Y-%m-%d")
    key = f"x:sezon:{today}"
    hm = now.hour * 60 + now.minute
    if not _due(posted, key, bvbinfo.is_trading_day(now.date()) and 19 * 60 + 30 <= hm < 22 * 60, force, "sezon"):
        return
    res = bvbevents.season_post(now.date())
    if not res:
        return  # nu marcăm: pot apărea rezultate noi până la 22:00
    text, chart, syms = res
    bad = violates_no_advice(text)
    if bad:
        log(f"[sezon] formulări de tip recomandare ({', '.join(bad)}); nu public.")
        posted.append(key)
        return
    message = f"{text}\n\n{DISCLAIMER}"
    if DRY_RUN:
        log(f"[sezon] DRY RUN:\n{message}")
        return
    try:
        if len(chart) >= 2:
            img = grafice.bars("Profit net: variație anuală", f"Rezultatele publicate azi la BVB · {now.strftime('%d.%m.%Y')}",
                               sorted(chart, key=lambda kv: -kv[1])[:12], "Sursa: rapoartele emitenților, BVB")
            pid = publish_photo(img, message, tg="ro", syms=syms)
        else:
            pid = publish(message, None, tg="ro", syms=syms)
    except Exception as exc:
        log(f"[sezon] nu am publicat: {exc}")
        return
    posted.append(key)
    extras.append_log({"ts": time.time(), "kind": "sezon", "title": text.splitlines()[0], "source": "BVB",
                       "text": text, "post_id": pid})
    log(f"[sezon] publicat: {pid}")


def current_quiz(today=None) -> dict | None:
    """Ultimul quiz publicat (săptămâna aceasta sau cea trecută), pentru răspunsurile trimise pe Telegram."""
    today = today or ro_dt().date()
    try:
        posted = set(load_state())
    except Exception:
        return None
    for d in (today, today - timedelta(days=7)):
        if f"x:quiz-q:{quiz.week_id(d)}" in posted:
            return quiz.pick(d)
    return None


def run_quiz_poll(posted: list[str], now) -> None:
    """Pe Telegram, întrebarea publicată pe Pagină vine ca sondaj-quiz cu variante de bifat (o dată pe săptămână)."""
    wid = quiz.week_id(now.date())
    key = f"tg:quiz-poll:{wid}"
    if key in posted or f"x:quiz-q:{wid}" not in posted or DRY_RUN:
        return
    try:
        telegram_bot.send_quiz_poll(quiz.pick(now.date()), log)
    except Exception as exc:
        log(f"[telegram] quiz: {exc}")
        return
    posted.append(key)


def run_quiz(posted: list[str], now, force) -> None:
    """Sâmbătă 12:00–15:00 întrebarea săptămânii, duminică 12:00–15:00 răspunsul explicat."""
    wid = quiz.week_id(now.date())
    hm = now.hour * 60 + now.minute
    window = 12 * 60 <= hm < 15 * 60
    for kind, day, key, build in (("intrebare", 5, f"x:quiz-q:{wid}", quiz.question_post),
                                  ("raspuns", 6, f"x:quiz-a:{wid}", quiz.answer_post)):
        if kind == "raspuns" and f"x:quiz-q:{wid}" not in posted and "quiz" not in force:
            continue  # fără întrebare publicată, nu publicăm răspunsul
        if not _due(posted, key, now.weekday() == day and window, force, "quiz"):
            continue
        text = build(now.date())
        bad = violates_no_advice(text)
        if bad:
            log(f"[quiz] formulări de tip recomandare ({', '.join(bad)}); nu public.")
            posted.append(key)
            continue
        if DRY_RUN:
            log(f"[quiz] DRY RUN ({kind}):\n{text}")
            continue
        try:
            # pe Telegram, întrebarea vine cu instrucțiunea de răspuns în privat
            pid = publish(text, None, tg=None)
            if kind == "raspuns":
                _telegram("edu", text)
        except Exception as exc:
            log(f"[quiz] nu am publicat: {exc}")
            continue
        posted.append(key)
        extras.append_log({"ts": time.time(), "kind": f"quiz-{kind}", "title": text.splitlines()[0], "source": "",
                           "text": text, "post_id": pid})
        log(f"[quiz] publicat ({kind}): {pid}")


def run_reports(posted: list[str], force: list[str]) -> None:
    now = ro_dt()
    today = now.strftime("%Y-%m-%d")
    hm = now.hour * 60 + now.minute
    # calendarul săptămânii: luni, 08:00–11:00
    key = f"x:calendar:{today}"
    if _due(posted, key, now.weekday() == 0 and 8 * 60 <= hm < 11 * 60, force, "calendar"):
        try:
            text = rapoarte.calendar_post(now)
            message = f"{text}\n\n{DISCLAIMER}"
            if DRY_RUN:
                log(f"[calendar] DRY RUN:\n{message}")
            else:
                pid = publish(message, None)
                posted.append(key)
                extras.append_log({"ts": time.time(), "kind": "calendar", "title": text.splitlines()[0],
                                   "source": "calendare oficiale", "post_id": pid})
                log(f"[calendar] publicat: {pid}")
        except Exception as exc:
            log(f"[calendar] nu am publicat: {exc}")
    # completarea calendarului (BNR / INS) – o alertă, verificată o dată pe zi
    gaps = rapoarte.calendar_gaps(now)
    if gaps:
        alerts.raise_alert(alerts.CALENDAR_GAP, "Calendarul economic (calendar.json) se termină curând pentru:\n\n- "
                           + "\n- ".join(gaps) + "\n\nCere-i lui Claude să adauge datele noi după ce instituțiile "
                           "își publică calendarele.", log, DRY_RUN)
    else:
        alerts.resolve_alert(alerts.CALENDAR_GAP, log=log, dry_run=DRY_RUN)
    # lecția zilnică de educație financiară, la ora învățată (3 ore fereastră)
    key = f"x:lectie:{today}"
    lh = orar.lectie_hour() * 60
    if _due(posted, key, lh <= hm < lh + 180, force, "lectie"):
        run_lectie(posted, key)
    closes = lambda sym: bvbdata.last_close(bvbdata.load(), sym)
    # dividendele săptămânii: luni 09:30–12:00
    key = f"x:div-week:{today}"
    if _due(posted, key, now.weekday() == 0 and 9 * 60 + 30 <= hm < 12 * 60, force, "dividende"):
        _simple_post(posted, key, "dividende", lambda: bvbinfo.dividend_week_post(now.date(), closes),
                     "nicio acțiune nu intră în perioada ex-dividend săptămâna aceasta")
    # ultima zi cu drept la dividend: în fiecare zi de tranzacționare, 09:00–12:00
    key = f"x:div-cum:{today}"
    if _due(posted, key, 9 * 60 <= hm < 12 * 60, force, "ultimazi"):
        _simple_post(posted, key, "dividende", lambda: bvbinfo.last_cum_post(now.date(), closes),
                     "azi nu este ultima zi cu drept la dividend pentru nicio acțiune")
    # tranzacțiile conducerii: duminică 11:00–14:00 (săptămâna luni–duminică)
    key = f"x:insider:{today}"
    if _due(posted, key, now.weekday() == 6 and 11 * 60 <= hm < 14 * 60, force, "conducere"):
        _simple_post(posted, key, "conducere", lambda: bvbinfo.insider_week_post(now.date(), gemini_pdf_json, log),
                     "nu au fost raportate tranzacții ale conducerii săptămâna aceasta")
    # cifrele lunii: prima zi de tranzacționare a lunii, 09:30–12:00
    key = f"x:cifre:{now:%Y-%m}"
    if _due(posted, key, cifre.first_trading_day_of_month(now.date()) and 9 * 60 + 30 <= hm < 12 * 60, force, "cifre"):
        run_cifre(posted, key, now)
    # bilanțul anului la BVB (indicii, cursul EUR/RON): 31 decembrie, 15:00–21:00
    key = f"x:anul:{now.year}"
    if _due(posted, key, now.month == 12 and now.day == 31 and 15 * 60 <= hm < 21 * 60, force, "anul"):
        run_anul(posted, key, now)
    # citatul zilei (postarea evidențiată primește textul nou): zilnic 07:00–10:00
    key = f"x:citat:{today}"
    if _due(posted, key, 7 * 60 <= hm < 10 * 60, force, "citat"):
        run_citat(posted, key)
    # agenda emitenților BVB pentru săptămâna care vine: duminică 18:00–21:00
    key = f"x:agenda:{today}"
    if _due(posted, key, now.weekday() == 6 and 18 * 60 <= hm < 21 * 60, force, "agenda"):
        monday = now.date() + timedelta(days=7 - now.weekday())
        _simple_post(posted, key, "agenda", lambda: bvbinfo.week_agenda_post(monday, bvbevents.upcoming(now.date(), 8)),
                     "nu sunt evenimente anunțate pentru săptămâna care vine")
    # „Știai că?” cu cifre din ședințele recente: miercuri 12:00–15:00
    key = f"x:stiai:{today}"
    if _due(posted, key, now.weekday() == 2 and 12 * 60 <= hm < 15 * 60, force, "stiai"):
        _simple_post(posted, key, "stiai", lambda: stiai.build(bvbdata.load(), now.date()),
                     "arhiva BVB nu are încă destule ședințe")
    # rezultate financiare, convocări AGA, oferte publice: la publicarea raportului, 08:00–21:00
    if 8 * 60 <= hm < 21 * 60 or "evenimente" in force:
        run_bvb_events(posted)
    # anunțuri unice aprobate de administrator (anunturi.json): fiecare publicat o singură dată
    run_anunturi(posted)
    # Telegram: reamintiri personale pentru emitenții urmăriți (zilnic, 08:00–11:00)
    run_personal_reminders(posted, now)
    # sezonul de raportări: tabelul zilei (19:30–22:00, dacă au raportat cel puțin 2 emitenți)
    run_sezon(posted, now, force)
    # quiz-ul săptămânii (sâmbătă întrebarea, duminică răspunsul); pe Telegram, ca sondaj cu variante de bifat
    run_quiz(posted, now, force)
    run_quiz_poll(posted, now)
    # topul săptămânal BVB (creșteri/scăderi): sâmbătă 10:00–13:00
    week = f"{now.isocalendar().year}-W{now.isocalendar().week:02d}"
    key = f"x:topbvb:{week}"
    if _due(posted, key, now.weekday() == 5 and 10 * 60 <= hm < 13 * 60, force, "topbvb"):
        run_topbvb(posted, key, now)
    # testul pragului de publicare (prag.json): urmăritorii la start, raportul și revenirea la final
    try:
        testprag.maybe_finish(extras.load_log(), PAGE_TOKEN, GRAPH_VERSION, rapoarte.engagement,
                              rapoarte.page_followers, alerts.post_report, log, DRY_RUN)
    except Exception as exc:
        log(f"[test prag] eroare: {exc}")
    # orele de postare: recalculate duminica dimineață din interacțiuni
    if PAGE_TOKEN and ("orar" in force or orar.due_learning(now)):
        try:
            old = orar.load()
            new, body = orar.learn(extras.load_log(), PAGE_TOKEN, GRAPH_VERSION, log)
            log(f"[orar] revista {new['revista']}, rezumat vineri {new['weekly']}:00, lecția zilnică "
                f"{new['lectie']}:00 (din {new['samples']} postări)")
            if orar.changed(old, new) or "orar" in force:
                alerts.post_report(f"🕒 Orele de postare – {now:%d.%m.%Y}", body, log, DRY_RUN)
        except Exception as exc:
            log(f"[orar] analiza a eșuat: {exc}")
    # rezumatul zilei: 21:30–22:00
    key = f"x:zilnic:{today}"
    if _due(posted, key, 21 * 60 + 30 <= hm < 22 * 60, force, "zilnic"):
        entries = extras.load_log()
        body = rapoarte.daily_summary([e for e in entries if e.get("post_id")],
                                      [e for e in entries if e.get("kind") == "rejected"],
                                      FEED_STATS, PAGE_TOKEN, GRAPH_VERSION)
        alerts.post_report(f"📊 Rezumatul zilei – {now:%d.%m.%Y}", body, log, DRY_RUN)
        if not DRY_RUN:
            posted.append(key)
    # raportul lunar: pe 1 ale lunii, 09:00–12:00
    key = f"x:lunar:{now:%Y-%m}"
    if _due(posted, key, now.day == 1 and 9 * 60 <= hm < 12 * 60, force, "lunar"):
        hist = {k[3:10]: int(k[11:]) for k in posted if k.startswith("fh:")}
        body, hist = rapoarte.monthly_report(extras.load_log(), PAGE_TOKEN, GRAPH_VERSION, hist)
        alerts.post_report(f"📈 Raportul lunar al Paginii – {now:%m.%Y}", body, log, DRY_RUN)
        if not DRY_RUN:
            posted[:] = [k for k in posted if not k.startswith("fh:")] + [f"fh:{m}:{v}" for m, v in hist.items()]
            posted.append(key)
    if not DRY_RUN:
        save_state(posted)


# ---------- main ----------

def main() -> int:
    rc = _main()
    if rc == 0:
        alerts.resolve_alert(alerts.RUN_FAIL, log=log, dry_run=DRY_RUN)
    return rc


def recent_news_messages(cats: set[str], n: int) -> list[str]:
    """Ultimele `n` știri publicate pe Pagină din categoriile date („ro”/„world”), cu textul integral."""
    out = []
    entries = extras.load_log()
    for e in reversed(entries):
        if e.get("kind") != "news" or not e.get("post_id") or not e.get("text"):
            continue
        if ("ro" if e.get("region") == "ro" else "world") not in cats:
            continue
        msg = e.get("message") or (f"{e['text']}\n\n📰 Sursa: {e.get('source', '')}\n🔗 {e.get('link', '')}"
                                   f"\n\n{AI_NOTE}\n{DISCLAIMER}")
        out.append(msg)
        if len(out) >= n:
            break
    return out[::-1]


def _main() -> int:
    if not DRY_RUN and not PAGE_TOKEN:
        log("Lipsește FB_PAGE_TOKEN (sau rulează cu DRY_RUN=1).")
        return 1

    if PAGE_TOKEN:
        resolve_page_token()

    try:
        telegram_bot.process_updates(log, DRY_RUN, recent=recent_news_messages, known=known_bvb_symbols(),
                                     quiz=current_quiz())
    except Exception as exc:
        log(f"[telegram] eroare la citirea mesajelor: {exc}")

    hour_ro = ro_dt().hour
    if not (ACTIVE_FROM <= hour_ro < ACTIVE_TO) and not DRY_RUN:
        log(f"În afara intervalului de publicare ({ACTIVE_FROM}:00–{ACTIVE_TO}:00, ora României). Ies.")
        return 0

    posted = load_state()
    force = [t for t in os.getenv("EXTRAS_FORCE", "").split(",") if t.strip()]
    extras_force = [t for t in force if t not in ("revista", "calendar", "zilnic", "lunar", "lectie", "orar", "topbvb", "dividende",
                                               "ultimazi", "conducere", "cifre", "titluri", "agenda", "stiai",
                                               "evenimente", "citat", "anul")]
    now0 = ro_dt()
    try:
        bvbdata.update(now0.date(), now0.hour * 60 + now0.minute, log)
    except Exception as exc:
        log(f"[arhivă BVB] nu am putut actualiza arhiva ({exc}).")
    if now0.minute % 30 < 5 or DRY_RUN:
        try:
            bvbinfo.collect_insider(log)
        except Exception as exc:
            log(f"[conducere] nu am putut citi rapoartele curente ({exc}).")
        try:
            bvbevents.collect(log, now0.date())
            notify_raw_reports()
        except Exception as exc:
            log(f"[evenimente BVB] nu am putut citi rapoartele curente ({exc}).")
    extras.run(posted, publish, gemini_text, violates_no_advice, PAGE_TOKEN, GRAPH_VERSION, log,
               DRY_RUN, force=extras_force if force else None, publish_photo=publish_photo)
    if not DRY_RUN:
        save_state(posted)

    feeds = json.loads(FEEDS_FILE.read_text(encoding="utf-8"))
    left, since_last = posting_budget(posted)
    if left <= 0 and not DRY_RUN:
        log(f"Limita de {MAX_PER_DAY} postări pe zi a fost atinsă. Ies.")
        return 0
    items = fetch_items(feeds, set(posted))
    reps = pick_candidates(items)
    run_followups(posted)
    try:
        titluri.run(items, posted, publish, gemini_json, violates_no_advice, DISCLAIMER, log, DRY_RUN, ro_dt())
    except Exception as exc:
        log(f"[titluri] eroare: {exc}")
    log(f"Subiecte noi: {len(reps)} (din {len(items)} articole); prag de publicare: {MIN_SCORE}")
    # --- revista presei (09:00, 14:00, 19:00) ---
    slot = revista.due_slot(posted, force="revista" in force)
    if slot:
        run_revista(reps, posted, slot)
        if not DRY_RUN:
            save_state(posted)

    # --- calendarul săptămânii, rezumatul zilei, raportul lunar ---
    run_reports(posted, force)

    for r in reps[:8]:
        extra = f" +{len(r['members']) - 1} surse" if len(r["members"]) > 1 else ""
        log(f"  [{r['score']:>3} {r['level']:<7}] {r['category']:<7} {r['region']:<6} {r['title'][:90]} ({r['source']}{extra})")
    for r in reps[:3]:
        log(f"Motive [{r['score']}] {r['title'][:60]}:\n    - " + "\n    - ".join(r["reasons"]))

    # --- sănătatea botului ---
    if FEED_STATS["total"] and len(FEED_STATS["failed"]) / FEED_STATS["total"] > 0.4:
        alerts.raise_alert(alerts.SOURCES_DOWN,
                           f"{len(FEED_STATS['failed'])} din {FEED_STATS['total']} surse RSS nu au răspuns:\n\n- "
                           + "\n- ".join(FEED_STATS["failed"]), log, DRY_RUN)
    else:
        alerts.resolve_alert(alerts.SOURCES_DOWN, log=log, dry_run=DRY_RUN)
    if since_last > 6 * 60 and 10 <= ro_dt().hour < 21 and since_last < 1e8:
        best = reps[0]["score"] if reps else 0
        alerts.raise_alert(alerts.NO_POSTS,
                           f"Nu s-a publicat nicio știre de {since_last / 60:.0f} ore. Cel mai bun subiect disponibil acum "
                           f"are scorul {best} (pragul e {MIN_SCORE}). Dacă scorul e sub prag, e doar o perioadă fără știri "
                           "importante; altfel verifică ultimele rulări din GitHub Actions.", log, DRY_RUN)

    chosen = choose(reps, posted, min(POSTS_PER_RUN, max(left, 1) if DRY_RUN else left))
    if not chosen:
        log(f"Niciun subiect nu atinge pragul de {MIN_SCORE}. Nu public nimic la această rulare.")
        return 0
    if since_last < MIN_GAP_MIN and not DRY_RUN:
        urgent = [c for c in chosen if c["score"] >= URGENT_SCORE]
        if not urgent:
            log(f"Ultima postare a fost acum {since_last:.0f} min (pauză minimă {MIN_GAP_MIN} min); "
                f"cel mai bun subiect are {chosen[0]['score']} < {URGENT_SCORE}. Aștept.")
            return 0
        log(f"Știre urgentă (scor {urgent[0]['score']} ≥ {URGENT_SCORE}) – sar peste pauza de {MIN_GAP_MIN} min.")
        chosen = urgent[:1]
        backups_ok = False
    else:
        backups_ok = True

    errors = published = 0
    floor = MIN_SCORE if backups_ok else URGENT_SCORE
    attempts = chosen + [r for r in reps if r["score"] >= floor and r not in chosen][:6]
    paused = gemini_paused(posted)
    if paused:
        log(f"Gemini e în pauză după epuizarea cotei (mai sunt {paused:.0f} min); nu public știri la această rulare.")
        return 0
    recent_ents = recent_entities(posted)
    capped = topics_at_cap()
    news_done, news_allowed = news_quota()
    for p in attempts:
        if published >= len(chosen):
            break
        # fără conținut suficient la sursă: nu cheltuim un apel Gemini; poate reapare mai complet din altă sursă
        if source_substance(p) < 120:
            log(f"Sar peste [{p['score']}] {p['title'][:70]} – sursa are doar titlul.")
            continue
        # același emitent / subiect publicat în ultimele ore: evităm șirurile de postări despre același lucru
        if news_done >= news_allowed and p["score"] < URGENT_SCORE:
            log(f"Sar peste [{p['score']}] {p['title'][:70]} – cota de știri e atinsă ({news_done} publicate azi, "
                f"{news_allowed} permise până acum, maximum {MAX_NEWS_PER_DAY} pe zi).")
            continue
        full = entities(p) & capped
        if full and p["score"] < URGENT_SCORE:
            log(f"Sar peste [{p['score']}] {p['title'][:70]} – am publicat deja azi {TOPIC_DAILY_CAP} știri despre "
                f"{', '.join(sorted(full))}.")
            continue
        clash = entities(p) & recent_ents
        if clash:
            log(f"Sar peste [{p['score']}] {p['title'][:70]} – am publicat de curând despre {', '.join(sorted(clash))}.")
            continue
        if GEMINI_KEY:
            try:
                text, problem = write_post(p)
            except GeminiQuota as exc:
                posted[:] = [k for k in posted if not k.startswith("gq:")] + [f"gq:{time.time():.0f}"]
                log(f"Gemini: {exc}. Pauză {GEMINI_PAUSE_MIN} min, fără eroare de rulare.")
                alerts.raise_alert(alerts.GEMINI_QUOTA,
                                   "Cota gratuită Gemini (inclusiv modelele de rezervă) s-a epuizat, deci botul nu poate scrie "
                                   f"postări noi. Reîncearcă automat la fiecare {GEMINI_PAUSE_MIN} de minute; cota zilnică se "
                                   "resetează în jurul orei 10:00 (ora României). Alerta se închide singură când Gemini "
                                   "răspunde din nou.", log, DRY_RUN)
                if not DRY_RUN:
                    save_state(posted)
                return 0
            except Exception as exc:
                log(f"Gemini a eșuat ({exc}); nu public nimic la această rulare.")
                fails = int(next((k[3:] for k in posted if k.startswith("gf:")), "0")) + 1
                posted[:] = [k for k in posted if not k.startswith("gf:")] + [f"gf:{fails}"]
                if fails >= 3:
                    alerts.raise_alert(alerts.GEMINI_DOWN, f"Gemini a eșuat la {fails} rulări consecutive. "
                                       f"Ultima eroare: {str(exc)[:300]}\n\nVerifică cheia GEMINI_API_KEY și cota.",
                                       log, DRY_RUN)
                if not DRY_RUN:
                    save_state(posted)
                # eroare temporară a serviciului Gemini: nu marcăm rularea ca eșuată (fără e-mailuri „Run failed”);
                # după 3 eșecuri la rând alerta de mai sus anunță problema
                return 0
            if any(k.startswith(("gf:", "gq:")) for k in posted):
                posted[:] = [k for k in posted if not k.startswith(("gf:", "gq:"))]
                alerts.resolve_alert(alerts.GEMINI_DOWN, log=log, dry_run=DRY_RUN)
                alerts.resolve_alert(alerts.GEMINI_QUOTA, log=log, dry_run=DRY_RUN)
            if problem:
                log(f"RESPINS [{p['score']}] {p['title'][:80]} – {problem}. Nu îl mai încerc; trec la următorul.")
                if not DRY_RUN:
                    extras.append_log({"ts": time.time(), "kind": "rejected", "title": p["title"],
                                       "score": p["score"], "reason": problem})
                if not DRY_RUN:
                    for m in p["members"]:
                        posted.extend([m["key"], m["tkey"]])
                    posted.append(f"rej:{time.time():.0f}")
                continue
        elif DRY_RUN:
            text = fallback_text(p)
        else:
            log("Lipsește GEMINI_API_KEY – nu public.")
            return 1
        message = f"{text}\n\n{source_line(p)}\n\n{AI_NOTE}\n{DISCLAIMER}"
        if DRY_RUN:
            log(f"----- DRY RUN (scor {p['score']}, {p['level']}) -----\n{message}\n-------------------")
            published += 1
            continue
        try:
            post_id = publish(message, p["link"], tg="ro" if p["region"] == "ro" else "world",
                              syms=set(p.get("tickers") or []) & known_bvb_symbols())
            published += 1
            alerts.resolve_alert(alerts.NO_POSTS, log=log)
            alerts.resolve_alert(alerts.PUBLISH_FAIL, log=log)
            log(f"Publicat: {post_id} ← [{p['score']}] {p['title']}")
            recent_ents |= entities(p)
            for m in p["members"]:
                posted.extend([m["key"], m["tkey"]])
            posted.append(f"cat:{p['category']}")
            posted.append(f"post:{time.time():.0f}")
            extras.append_log({"ts": time.time(), "kind": "news", "title": p["title"],
                               "source": re.sub(r"\s+[–-]\s+.*$", "", p.get("publisher") or p.get("source", "")).strip(),
                               "headline": text.splitlines()[0].strip(), "score": p["score"],
                               "category": p["category"], "region": p["region"], "link": p["link"],
                               "detail": max(detail_score(m) for m in p.get("members", [p])),
                               "text": text, "message": message, "post_id": post_id})
        except Exception as exc:
            errors += 1
            log(f"EROARE la publicare: {exc}")

    if errors and not published:
        alerts.raise_alert(alerts.PUBLISH_FAIL, "Publicarea pe Pagină a eșuat. Ultima eroare e în jurnalul rulării "
                           "din GitHub Actions (pasul „Rulează botul”).", log, DRY_RUN)
    if not DRY_RUN:
        save_state(posted)
    return 1 if errors and not published else 0


if __name__ == "__main__":
    sys.exit(main())
