"""Calendarul săptămânii, rezumatul zilnic, raportul lunar și arhiva CSV a postărilor."""

from __future__ import annotations

import csv
import json
import time
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

RO = ZoneInfo("Europe/Bucharest")
BASE = Path(__file__).parent
CALENDAR_FILE = BASE / "calendar.json"
CSV_FILE = BASE / "posts_log.csv"
REPO_RAW = "https://raw.githubusercontent.com/victorvilceanu0771-cyber/fb-news-bot/main/posts_log.csv"

ZILE = ["luni", "marți", "miercuri", "joi", "vineri", "sâmbătă", "duminică"]
LUNI = ["", "ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august",
        "septembrie", "octombrie", "noiembrie", "decembrie"]


# ------------------------------------------------------------------ calendarul săptămânii

def _event_ro_time(e: dict) -> datetime | None:
    if not e.get("time"):
        return None
    y, m, d = map(int, e["date"].split("-"))
    hh, mm = map(int, e["time"].split(":"))
    return datetime(y, m, d, hh, mm, tzinfo=ZoneInfo(e["tz"])).astimezone(RO)


def load_calendar() -> list[dict]:
    try:
        return json.loads(CALENDAR_FILE.read_text(encoding="utf-8"))["evenimente"]
    except Exception:
        return []


def week_events(start: datetime) -> list[dict]:
    """Evenimentele din săptămâna care începe la `start` (luni), în ora României."""
    end = start + timedelta(days=7)
    out = []
    for e in load_calendar():
        ro = _event_ro_time(e)
        day = ro.date() if ro else datetime.strptime(e["date"], "%Y-%m-%d").date()
        if start.date() <= day < end.date():
            out.append(dict(e, ro_dt=ro, day=day))
    return sorted(out, key=lambda x: (x["day"], x["ro_dt"] or datetime.combine(x["day"], datetime.min.time(), RO)))


def calendar_post(now: datetime | None = None) -> str:
    now = now or datetime.now(RO)
    monday = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    events = week_events(monday)
    if not events:
        raise RuntimeError("niciun eveniment oficial în calendar pentru săptămâna aceasta")
    sunday = monday + timedelta(days=6)
    lines = [f"📅 Calendarul săptămânii {monday.day} {LUNI[monday.month]} – {sunday.day} {LUNI[sunday.month]} {sunday.year}",
             "", "Evenimente economice programate (ora României):", ""]
    current = None
    for e in events:
        if e["day"] != current:
            current = e["day"]
            lines.append(f"🗓️ {ZILE[current.weekday()].capitalize()}, {current.day} {LUNI[current.month]}")
        ora = f"ora {e['ro_dt']:%H:%M} – " if e["ro_dt"] else ""
        lines.append(f"• {ora}{e['title']} (sursa: {e['source']})")
    lines += ["", "Datele provin din calendarele oficiale publicate de instituții și pot fi modificate de acestea.",
              "#CalendarEconomic #BNR #BCE #Fed"]
    return "\n".join(lines)


def calendar_gaps(today: datetime | None = None) -> list[str]:
    """Surse (BNR, INS) pentru care calendarul se termină în mai puțin de 3 săptămâni."""
    today = (today or datetime.now(RO)).date()
    last: dict[str, str] = {}
    for e in load_calendar():
        for key in ("Banca Națională a României", "Institutul Național de Statistică"):
            if e["source"] == key:
                last[key] = max(last.get(key, ""), e["date"])
    out = []
    for src, d in last.items():
        if datetime.strptime(d, "%Y-%m-%d").date() - today < timedelta(days=21):
            out.append(f"{src}: ultimul eveniment cunoscut e pe {d}")
    return out


# ------------------------------------------------------------------ arhiva CSV

CSV_FIELDS = ["data", "ora", "tip", "titlu", "sursa", "scor", "categorie", "link_articol", "link_postare"]


def csv_append(entry: dict) -> None:
    """Adaugă o postare în arhiva CSV (nu se șterge nimic, spre deosebire de posts_log.json)."""
    dt = datetime.fromtimestamp(entry.get("ts", time.time()), RO)
    pid = entry.get("post_id", "")
    post_link = f"https://www.facebook.com/{pid.replace('_', '/posts/')}" if pid and "_" in pid else ""
    row = {"data": dt.strftime("%Y-%m-%d"), "ora": dt.strftime("%H:%M"), "tip": entry.get("kind", "news"),
           "titlu": entry.get("headline") or entry.get("title", ""), "sursa": entry.get("source", ""),
           "scor": entry.get("score", ""), "categorie": entry.get("category", ""),
           "link_articol": entry.get("link", ""), "link_postare": post_link}
    new = not CSV_FILE.exists()
    with CSV_FILE.open("a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        if new:
            w.writeheader()
        w.writerow(row)


# ------------------------------------------------------------------ interacțiuni

def engagement(post_id: str, page_token: str, graph_version: str) -> tuple[int, int, int]:
    try:
        d = requests.get(f"https://graph.facebook.com/{graph_version}/{post_id}",
                         params={"fields": "reactions.summary(true).limit(0),comments.summary(true).limit(0),shares",
                                 "access_token": page_token}, timeout=20).json()
        return (d.get("reactions", {}).get("summary", {}).get("total_count", 0),
                d.get("comments", {}).get("summary", {}).get("total_count", 0),
                d.get("shares", {}).get("count", 0))
    except Exception:
        return 0, 0, 0


def page_followers(page_token: str, graph_version: str) -> int | None:
    try:
        d = requests.get(f"https://graph.facebook.com/{graph_version}/me",
                         params={"fields": "followers_count,fan_count", "access_token": page_token}, timeout=20).json()
        return d.get("followers_count") or d.get("fan_count")
    except Exception:
        return None


# ------------------------------------------------------------------ rezumatul zilei

def daily_summary(log_entries: list[dict], rejected: list[dict], feed_stats: dict, page_token: str,
                  graph_version: str) -> str:
    today = datetime.now(RO).strftime("%Y-%m-%d")
    todays = [e for e in log_entries if datetime.fromtimestamp(e.get("ts", 0), RO).strftime("%Y-%m-%d") == today]
    md = [f"## Rezumatul zilei – {datetime.now(RO):%d.%m.%Y}", ""]
    if todays:
        md += [f"**Postări publicate: {len(todays)}**", "", "| Ora | Tip | Titlu | Sursa | Reacții | Coment. | Distrib. |",
               "|---|---|---|---|---:|---:|---:|"]
        for e in sorted(todays, key=lambda x: x["ts"]):
            rx, cm, sh = engagement(e.get("post_id", ""), page_token, graph_version) if e.get("post_id") else (0, 0, 0)
            t = (e.get("headline") or e.get("title", "")).replace("|", "/")[:90]
            md.append(f"| {datetime.fromtimestamp(e['ts'], RO):%H:%M} | {e.get('kind', 'news')} | {t} | "
                      f"{e.get('source', '')} | {rx} | {cm} | {sh} |")
    else:
        md.append("**Nicio postare azi.**")
    rej = [r for r in rejected if datetime.fromtimestamp(r["ts"], RO).strftime("%Y-%m-%d") == today]
    md += ["", f"**Știri respinse de verificări: {len(rej)}**"]
    for r in rej[-15:]:
        md.append(f"- [{r.get('score')}] {r['title'][:90]} – {r['reason']}")
    failed = feed_stats.get("failed") or []
    md += ["", f"**Surse care nu au răspuns la ultima verificare: {len(failed)}** din {feed_stats.get('total', '?')}"]
    md += [f"- {f}" for f in failed]
    followers = page_followers(page_token, graph_version)
    if followers is not None:
        md += ["", f"**Urmăritori acum:** {followers}"]
    md += ["", "_Rezumat generat automat; alerta se închide singură._"]
    return "\n".join(md)


# ------------------------------------------------------------------ raportul lunar

def monthly_report(log_entries: list[dict], page_token: str, graph_version: str,
                   followers_history: dict) -> tuple[str, dict]:
    now = datetime.now(RO)
    first_this = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    first_prev = (first_this - timedelta(days=1)).replace(day=1)
    label = f"{LUNI[first_prev.month]} {first_prev.year}"
    month = [e for e in log_entries if first_prev.timestamp() <= e.get("ts", 0) < first_this.timestamp()
             and e.get("post_id")]
    rows, by_cat, by_hour, by_kind = [], defaultdict(list), defaultdict(list), defaultdict(int)
    for e in month:
        rx, cm, sh = engagement(e["post_id"], page_token, graph_version)
        total = rx + 2 * cm + 3 * sh
        rows.append((total, e))
        by_cat[e.get("category", e.get("kind", "?"))].append(total)
        by_hour[datetime.fromtimestamp(e["ts"], RO).hour].append(total)
        by_kind[e.get("kind", "news")] += 1
    rows.sort(key=lambda r: r[0], reverse=True)
    followers = page_followers(page_token, graph_version)
    prev = followers_history.get(first_prev.strftime("%Y-%m"))
    md = [f"## Raportul lunar al Paginii – {label}", ""]
    if followers is not None:
        md.append(f"**Urmăritori:** {followers}" + (f" ({followers - prev:+d} față de începutul lunii)" if prev else ""))
    md += [f"**Postări:** {len(month)} (" + ", ".join(f"{k}: {v}" for k, v in sorted(by_kind.items())) + ")", "",
           "### Cele mai bune 10 postări", "", "| Interacțiune* | Data | Titlu |", "|---:|---|---|"]
    for total, e in rows[:10]:
        md.append(f"| {total} | {datetime.fromtimestamp(e['ts'], RO):%d.%m %H:%M} | "
                  f"{(e.get('headline') or e.get('title', '')).replace('|', '/')[:90]} |")
    md += ["", "### Pe categorii (interacțiune medie)", ""]
    for c, v in sorted(by_cat.items(), key=lambda kv: -sum(kv[1]) / len(kv[1])):
        md.append(f"- {c}: {sum(v) / len(v):.1f} ({len(v)} postări)")
    md += ["", "### Pe ore (interacțiune medie)", ""]
    for h, v in sorted(by_hour.items()):
        md.append(f"- {h:02d}:00 – {sum(v) / len(v):.1f} ({len(v)} postări)")
    best = sorted(((sum(v) / len(v), h) for h, v in by_hour.items() if len(v) >= 3), reverse=True)[:3]
    if best:
        md += ["", "### Recomandare pentru orele revistei presei",
               "Orele cu cea mai bună interacțiune medie (minimum 3 postări): "
               + ", ".join(f"{h:02d}:00" for _, h in sorted(best, key=lambda x: x[1]))
               + ". Orele actuale ale revistei sunt 09:00, 14:00 și 19:00; se schimbă doar cu aprobarea ta."]
    md += ["", "*Interacțiune = reacții + 2×comentarii + 3×distribuiri.",
           "", f"Arhiva completă a postărilor (pentru Google Sheets): `=IMPORTDATA(\"{REPO_RAW}\")`"]
    if followers is not None:
        followers_history[first_this.strftime("%Y-%m")] = followers
    return "\n".join(md), followers_history
