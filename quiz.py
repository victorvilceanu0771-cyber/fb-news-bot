"""Quiz-ul săptămânii: întrebarea sâmbătă, răspunsul explicat duminică.

Întrebările sunt într-o bancă fixă, verificată (quiz.json): noțiuni de bază de educație financiară,
fără recomandări de investiții și fără cifre care se schimbă în timp.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

FILE = Path(__file__).with_name("quiz.json")
LETTERS = "ABC"
TAGS = "#QuizulSaptamanii #EducatieFinanciara"


def bank() -> list[dict]:
    items = json.loads(FILE.read_text(encoding="utf-8"))
    for q in items:
        assert len(q["o"]) == 3 and 0 <= q["a"] < 3 and q["q"] and q["e"], q
    return items


def week_id(d: date) -> str:
    y, w, _ = d.isocalendar()
    return f"{y}-{w:02d}"


def pick(d: date) -> dict:
    """Aceeași întrebare pentru toată săptămâna ISO (sâmbătă întrebarea, duminică răspunsul)."""
    items = bank()
    y, w, _ = d.isocalendar()
    return items[(y * 53 + w) % len(items)]


def question_post(d: date) -> str:
    q = pick(d)
    opts = "\n".join(f"{LETTERS[i]}) {o}" for i, o in enumerate(q["o"]))
    return (f"🧠 Quiz-ul săptămânii\n\n{q['q']}\n\n{opts}\n\n"
            "💬 Scrie în comentarii litera răspunsului tău! Răspunsul corect și explicația vin mâine.\n\n"
            f"{TAGS}")


def answer_post(d: date) -> str:
    q = pick(d)
    return (f"✅ Răspunsul la quiz-ul de ieri\n\nÎntrebarea: {q['q']}\n\n"
            f"Răspuns corect: {LETTERS[q['a']]}) {q['o'][q['a']]}\n\n{q['e']}\n\n"
            "Sâmbăta viitoare vine o nouă întrebare.\n\n"
            f"{TAGS}")
