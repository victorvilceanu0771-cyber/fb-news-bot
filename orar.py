"""Orele de postare învățate din statistici.

O dată pe săptămână (duminică dimineața, la prima rulare între 07:00 și 08:00), botul citește
interacțiunile postărilor din ultimele 28 de zile (reacții + 2×comentarii + 3×distribuiri) și
calculează, pe fiecare oră, o medie „netezită” (cu puține postări, media se apropie de media
generală, ca să nu ne lăsăm păcăliți de o singură postare virală).

Din aceste medii alege:
  - cele 3 ore ale revistei presei: câte una dimineața (08–11), la prânz (12–16) și seara (17–20);
  - ora rezumatului săptămânal de vineri (17–20);
  - ora „Termenului săptămânii” de miercuri (10–20, fără orele revistei).

O oră se schimbă doar dacă cea nouă e cu cel puțin 10% mai bună decât cea actuală și doar dacă
există destule date (cel puțin 40 de postări cu interacțiuni în total și 4 postări în ora aleasă).
Rezultatul se salvează în schedule.json; schimbările se anunță printr-un raport (email).
"""

from __future__ import annotations

import json
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

RO = ZoneInfo("Europe/Bucharest")
FILE = Path(__file__).parent / "schedule.json"

DEFAULT = {"revista": [9, 14, 19], "weekly": 18, "termen": 12}
REVISTA_WINDOWS = [(8, 11), (12, 16), (17, 20)]  # ore de început permise, inclusiv
WEEKLY_WINDOW = (17, 20)
TERMEN_WINDOW = (10, 20)
LOOKBACK_DAYS = 28
MIN_AGE_H = 24          # interacțiunile se stabilizează după ~o zi
MIN_TOTAL = 40          # postări cu interacțiuni necesare ca să schimbăm ceva
MIN_PER_HOUR = 4
SHRINK = 5              # câte „postări medii” fictive adăugăm fiecărei ore
IMPROVE = 1.10          # noua oră trebuie să fie cu ≥10% mai bună


def load() -> dict:
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
        return {**DEFAULT, **d}
    except Exception:
        return dict(DEFAULT)


def revista_hours() -> list[int]:
    return list(load()["revista"])


def weekly_hour() -> int:
    return int(load()["weekly"])


def termen_hour() -> int:
    return int(load()["termen"])


def due_learning(now: datetime | None = None) -> bool:
    now = now or datetime.now(RO)
    if not (now.weekday() == 6 and now.hour == 7):
        return False
    return now.strftime("%Y-%m-%d") != load().get("updated", "")


FIELDS = "reactions.summary(true).limit(0),comments.summary(true).limit(0),shares"


def _score(v: dict) -> int:
    rx = v.get("reactions", {}).get("summary", {}).get("total_count", 0)
    cm = v.get("comments", {}).get("summary", {}).get("total_count", 0)
    sh = v.get("shares", {}).get("count", 0)
    return rx + 2 * cm + 3 * sh


def fetch_engagement(post_ids: list[str], page_token: str, graph_version: str, log=print) -> dict[str, int]:
    """Interacțiunea fiecărei postări, cerută în loturi de câte 50. Dacă un lot e refuzat (de obicei
    pentru că o postare a fost ștearsă), lotul se cere postare cu postare."""
    base = f"https://graph.facebook.com/{graph_version}"
    out: dict[str, int] = {}
    errors: list[str] = []
    for i in range(0, len(post_ids), 50):
        chunk = post_ids[i:i + 50]
        try:
            d = requests.get(f"{base}/", params={"ids": ",".join(chunk), "fields": FIELDS,
                                                 "access_token": page_token}, timeout=40).json()
        except Exception as exc:
            d = {"error": {"message": str(exc)}}
        if isinstance(d, dict) and "error" in d:
            errors.append(str(d["error"].get("message", d["error"]))[:150])
            for pid in chunk:
                try:
                    v = requests.get(f"{base}/{pid}", params={"fields": FIELDS, "access_token": page_token},
                                     timeout=20).json()
                except Exception:
                    continue
                if isinstance(v, dict) and "error" not in v:
                    out[pid] = _score(v)
            continue
        for pid, v in (d or {}).items():
            if isinstance(v, dict) and "error" not in v:
                out[pid] = _score(v)
    if errors:
        log(f"[orar] Graph a refuzat {len(errors)} loturi ({errors[0]}); am cerut postările una câte una.")
    log(f"[orar] interacțiuni citite pentru {len(out)} din {len(post_ids)} postări.")
    return out


def hour_scores(samples: list[tuple[int, int]]) -> tuple[dict[int, tuple[float, int]], float]:
    """samples = [(ora, interacțiune)] → {ora: (scor netezit, nr. postări)}, media generală."""
    if not samples:
        return {}, 0.0
    overall = sum(v for _, v in samples) / len(samples)
    by_h: dict[int, list[int]] = defaultdict(list)
    for h, v in samples:
        by_h[h].append(v)
    return {h: ((sum(v) + SHRINK * overall) / (len(v) + SHRINK), len(v)) for h, v in by_h.items()}, overall


def _pick(scores: dict, window: tuple[int, int], current: int, exclude: set[int] = frozenset()) -> int:
    cands = [(s, h) for h, (s, n) in scores.items()
             if window[0] <= h <= window[1] and n >= MIN_PER_HOUR and h not in exclude]
    if not cands:
        return current
    best_s, best_h = max(cands)
    cur_s = scores.get(current, (None, 0))[0]
    if cur_s is None or best_s >= cur_s * IMPROVE:
        return best_h
    return current


def compute(samples: list[tuple[int, int]], current: dict) -> tuple[dict, dict, float]:
    scores, overall = hour_scores(samples)
    new = dict(current)
    if len(samples) >= MIN_TOTAL and overall > 0:
        new["revista"] = [_pick(scores, w, c) for w, c in zip(REVISTA_WINDOWS, current["revista"])]
        new["weekly"] = _pick(scores, WEEKLY_WINDOW, current["weekly"])
        new["termen"] = _pick(scores, TERMEN_WINDOW, current["termen"], exclude=set(new["revista"]))
    return new, scores, overall


def learn(log_entries: list[dict], page_token: str, graph_version: str, log=print) -> tuple[dict, str]:
    """Recalculează orarul; întoarce (orar nou, raport markdown). Salvează schedule.json."""
    now = time.time()
    recent = [e for e in log_entries if e.get("post_id")
              and now - LOOKBACK_DAYS * 86400 <= e.get("ts", 0) <= now - MIN_AGE_H * 3600]
    eng = fetch_engagement([e["post_id"] for e in recent], page_token, graph_version, log)
    samples = [(datetime.fromtimestamp(e["ts"], RO).hour, eng[e["post_id"]]) for e in recent if e["post_id"] in eng]
    current = load()
    new, scores, overall = compute(samples, current)
    new["updated"] = datetime.now(RO).strftime("%Y-%m-%d")
    new["samples"] = len(samples)
    FILE.write_text(json.dumps(new, ensure_ascii=False, indent=1), encoding="utf-8")
    return new, report(current, new, scores, overall, len(samples))


def report(old: dict, new: dict, scores: dict, overall: float, n: int) -> str:
    def hh(x):
        return ", ".join(f"{h:02d}:00" for h in x) if isinstance(x, list) else f"{x:02d}:00"

    md = [f"Am analizat **{n} postări** din ultimele {LOOKBACK_DAYS} de zile "
          f"(interacțiune medie: {overall:.1f}; interacțiune = reacții + 2×comentarii + 3×distribuiri).", ""]
    if n < MIN_TOTAL:
        md += [f"Sunt prea puține date (minimum {MIN_TOTAL}); orele rămân neschimbate.", ""]
    md += ["| Ce | Ora până acum | Ora de acum |", "|---|---|---|",
           f"| Revista presei (zilnic) | {hh(old['revista'])} | {hh(new['revista'])} |",
           f"| Rezumatul săptămânii (vineri) | {hh(old['weekly'])} | {hh(new['weekly'])} |",
           f"| Termenul săptămânii (miercuri) | {hh(old['termen'])} | {hh(new['termen'])} |", "",
           "### Interacțiunea medie netezită pe ore", ""]
    for h in sorted(scores):
        s, k = scores[h]
        md.append(f"- {h:02d}:00 – {s:.1f} ({k} postări)")
    md += ["", "_O oră se schimbă doar dacă noua oră e cu cel puțin 10% mai bună și are minimum "
           f"{MIN_PER_HOUR} postări. Analiza se repetă în fiecare duminică dimineață._"]
    return "\n".join(md)


def changed(old: dict, new: dict) -> bool:
    return any(old.get(k) != new.get(k) for k in DEFAULT)
