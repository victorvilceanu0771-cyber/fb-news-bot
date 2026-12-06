"""Alerte despre starea botului, trimise ca issue-uri pe GitHub (GitHub trimite e-mail proprietarului).

Fiecare tip de alertă are un titlu fix. Un issue nou se deschide doar dacă nu există deja unul deschis
cu același titlu, deci nu primești același e-mail la fiecare 5 minute. Când problema dispare,
issue-ul se închide automat cu un comentariu.
"""

from __future__ import annotations

import os

import requests

LABEL = "alerta-bot"
API = "https://api.github.com"


def _cfg():
    token, repo = os.getenv("GITHUB_TOKEN"), os.getenv("GITHUB_REPOSITORY")
    if not token or not repo:
        return None
    return repo, {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}


_CACHE: list[dict] | None = None  # alertele deschise, citite o singură dată pe rulare


def _open_issues(repo: str, headers: dict) -> list[dict]:
    global _CACHE
    if _CACHE is None:
        r = requests.get(f"{API}/repos/{repo}/issues", headers=headers,
                         params={"state": "open", "labels": LABEL, "per_page": 100}, timeout=20)
        r.raise_for_status()
        _CACHE = r.json()
    return _CACHE


def raise_alert(title: str, body: str, log=print, dry_run: bool = False) -> None:
    """Deschide o alertă (dacă nu e deja deschisă una cu același titlu)."""
    if dry_run:
        log(f"[alertă – test] {title}: {body[:200]}")
        return
    cfg = _cfg()
    if not cfg:
        log(f"[alertă] {title} (GitHub indisponibil pentru notificare)")
        return
    repo, headers = cfg
    try:
        if any(i["title"] == title for i in _open_issues(repo, headers)):
            return
        r = requests.post(f"{API}/repos/{repo}/issues", headers=headers, timeout=20,
                          json={"title": title, "body": body, "labels": [LABEL]})
        r.raise_for_status()
        _CACHE.append(r.json())
        log(f"[alertă] deschisă: {title}")
    except Exception as exc:
        log(f"[alertă] nu am putut deschide „{title}”: {str(exc)[:150]}")


def resolve_alert(title: str, note: str = "Problema nu mai apare; închid alerta automat.",
                  log=print, dry_run: bool = False) -> None:
    """Închide alerta cu titlul dat, dacă e deschisă."""
    if dry_run:
        return
    cfg = _cfg()
    if not cfg:
        return
    repo, headers = cfg
    try:
        for i in list(_open_issues(repo, headers)):
            if i["title"] != title:
                continue
            requests.post(f"{API}/repos/{repo}/issues/{i['number']}/comments", headers=headers,
                          json={"body": note}, timeout=20)
            requests.patch(f"{API}/repos/{repo}/issues/{i['number']}", headers=headers,
                           json={"state": "closed"}, timeout=20)
            _CACHE.remove(i)
            log(f"[alertă] închisă: {title}")
    except Exception as exc:
        log(f"[alertă] nu am putut închide „{title}”: {str(exc)[:150]}")


# titluri fixe (folosite și pentru închiderea automată)
TOKEN_BAD = "⚠️ Bot Facebook: tokenul nu mai este valid"
TOKEN_EXPIRING = "⚠️ Bot Facebook: tokenul expiră în curând"
GEMINI_DOWN = "⚠️ Bot Facebook: Gemini nu răspunde"
GEMINI_QUOTA = "⚠️ Bot Facebook: cota Gemini s-a epuizat"
SOURCES_DOWN = "⚠️ Bot Facebook: multe surse RSS nu răspund"
NO_POSTS = "⚠️ Bot Facebook: nicio postare de mai multe ore"
PUBLISH_FAIL = "⚠️ Bot Facebook: publicarea pe Pagină eșuează"
RUN_FAIL = "⚠️ Bot Facebook: rularea a eșuat"
CALENDAR_GAP = "📅 Bot Facebook: calendarul economic trebuie completat"
LESSONS_LOW = "📚 Bot Facebook: lecțiile de educație financiară se termină curând"


def post_report(title: str, body: str, log=print, dry_run: bool = False) -> None:
    """Trimite un raport (issue deschis și închis imediat): ajunge pe e-mail, dar nu rămâne deschis."""
    if dry_run:
        log(f"----- DRY RUN raport „{title}” -----\n{body}\n-------------------")
        return
    cfg = _cfg()
    if not cfg:
        log(f"[raport] {title}: GitHub indisponibil")
        return
    repo, headers = cfg
    try:
        r = requests.post(f"{API}/repos/{repo}/issues", headers=headers, timeout=20,
                          json={"title": title, "body": body, "labels": ["raport-bot"]})
        r.raise_for_status()
        num = r.json()["number"]
        requests.patch(f"{API}/repos/{repo}/issues/{num}", headers=headers, json={"state": "closed"}, timeout=20)
        log(f"[raport] trimis: {title}")
    except Exception as exc:
        log(f"[raport] nu am putut trimite „{title}”: {str(exc)[:150]}")
