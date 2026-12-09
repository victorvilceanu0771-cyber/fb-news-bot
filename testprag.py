"""Testul pragului de publicare: între `start` și `end` (prag.json) știrile individuale au nevoie de
scorul `min_score` (70) în loc de `baseline` (60); subiectele 60–69 intră în revista presei.
La final (prima rulare din ziua `end`, după 10:00) botul trimite un raport care compară cele 14 zile
de test cu cele 14 zile dinainte și revine automat la `baseline`."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

RO = ZoneInfo("Europe/Bucharest")
FILE = Path(__file__).parent / "prag.json"


def load() -> dict:
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save(d: dict) -> None:
    FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def active(today: date | None = None) -> bool:
    d = load()
    today = today or datetime.now(RO).date()
    try:
        return date.fromisoformat(d["start"]) <= today < date.fromisoformat(d["end"]) and not d.get("report_sent")
    except Exception:
        return False


def min_score(default: int) -> int:
    return int(load().get("min_score", default)) if active() else default


def _reach(post_id: str, token: str, gv: str) -> int | None:
    for metric in ("post_impressions_unique", "post_total_media_view_unique"):
        try:
            d = requests.get(f"https://graph.facebook.com/{gv}/{post_id}/insights",
                             params={"metric": metric, "access_token": token}, timeout=20).json()
            v = d.get("data", [{}])[0].get("values", [{}])[0].get("value")
            if isinstance(v, (int, float)):
                return int(v)
        except Exception:
            continue
    return None


def _period(entries, a: date, b: date):
    return [e for e in entries if e.get("post_id") and a <= datetime.fromtimestamp(e["ts"], RO).date() < b]


def _stats(entries, days: int, token: str, gv: str, engagement) -> dict:
    from concurrent.futures import ThreadPoolExecutor
    news = [e for e in entries if e.get("kind", "news") == "news"]

    def one(e):
        rx, cm, sh = engagement(e["post_id"], token, gv)
        return rx + 2 * cm + 3 * sh, _reach(e["post_id"], token, gv)

    with ThreadPoolExecutor(max_workers=8) as ex:
        res = list(ex.map(one, news))
    eng = [r[0] for r in res]
    reach = [r[1] for r in res if r[1] is not None]
    n = len(news)
    return {"posts": n, "per_day": n / days if days else 0, "eng_avg": sum(eng) / n if n else 0,
            "eng_day": sum(eng) / days if days else 0, "reach_avg": sum(reach) / len(reach) if reach else None,
            "reach_day": sum(reach) / days if reach and days else None, "reach_n": len(reach)}


def maybe_finish(log_entries, token: str, gv: str, engagement, followers, post_report, log, dry_run=False) -> None:
    d = load()
    if not d or d.get("report_sent"):
        return
    now = datetime.now(RO)
    start, end = date.fromisoformat(d["start"]), date.fromisoformat(d["end"])
    if d.get("followers_start") is None and start <= now.date() < end and token:
        f = followers(token, gv)
        if f is not None:
            d["followers_start"] = f
            save(d)
            log(f"[test prag] început: prag {d['min_score']} până pe {end:%d.%m}; urmăritori la start: {f}.")
    if now.date() < end or now.hour < 10 or not token:
        return
    days = (end - start).days
    first = min((datetime.fromtimestamp(e["ts"], RO).date() for e in log_entries if e.get("post_id")), default=start)
    a_start = max(start - timedelta(days=days), first)
    a_days = max((start - a_start).days, 1)
    a = _stats(_period(log_entries, a_start, start), a_days, token, gv, engagement)
    b = _stats(_period(log_entries, start, end), days, token, gv, engagement)
    f_end = followers(token, gv)

    def pct(x, y):
        return f"{(y / x - 1) * 100:+.0f}%" if x else "–"

    def num(x, dec=1):
        return "n/d" if x is None else f"{x:.{dec}f}"

    md = [f"Test: prag de publicare **{d['min_score']}** între {start:%d.%m} și {(end - timedelta(days=1)):%d.%m}, "
          f"comparat cu cele {a_days} zile dinainte ({a_start:%d.%m}–{(start - timedelta(days=1)):%d.%m}, prag {d['baseline']}).", "",
          "| Indicator (știri individuale) | Înainte (prag 60) | Test (prag 70) | Diferență |", "|---|---:|---:|---:|",
          f"| Știri publicate pe zi | {num(a['per_day'])} | {num(b['per_day'])} | {pct(a['per_day'], b['per_day'])} |",
          f"| Interacțiuni medii pe postare | {num(a['eng_avg'])} | {num(b['eng_avg'])} | {pct(a['eng_avg'], b['eng_avg'])} |",
          f"| Interacțiuni totale pe zi | {num(a['eng_day'])} | {num(b['eng_day'])} | {pct(a['eng_day'], b['eng_day'])} |",
          f"| Persoane atinse în medie pe postare | {num(a['reach_avg'], 0)} | {num(b['reach_avg'], 0)} | "
          f"{pct(a['reach_avg'], b['reach_avg']) if a['reach_avg'] and b['reach_avg'] else '–'} |",
          f"| Persoane atinse pe zi (sumă) | {num(a['reach_day'], 0)} | {num(b['reach_day'], 0)} | "
          f"{pct(a['reach_day'], b['reach_day']) if a['reach_day'] and b['reach_day'] else '–'} |", "",
          f"Urmăritori: {d.get('followers_start') if d.get('followers_start') is not None else 'n/d'} la început → {f_end if f_end is not None else 'n/d'} la final.", "",
          "_Interacțiuni = reacții + 2×comentarii + 3×distribuiri. „Persoane atinse” vine din statisticile Facebook, "
          "dacă API-ul le oferă (n/d = indisponibil). Botul a revenit la pragul 60. Dacă vrei să păstrezi pragul 70, "
          "spune-i lui Claude._"]
    post_report(f"📊 Rezultatul testului cu pragul {d['min_score']}", "\n".join(md), log, dry_run)
    if not dry_run:
        d["report_sent"] = True
        save(d)
    log(f"[test prag] încheiat: raport trimis, revenire la pragul {d['baseline']}.")
