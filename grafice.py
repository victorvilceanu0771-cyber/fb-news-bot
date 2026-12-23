"""Imagini pentru postări (Facebook afișează postările cu imagine la mai mulți oameni decât textul simplu).

Un singur tip de grafic, cu bare orizontale pentru variații procentuale, în aceleași culori ca „Cifrele lunii”.
Cifrele din imagine sunt exact cele din textul postării, deci imaginea nu adaugă informație neverificată.
"""
from __future__ import annotations

import io

BG, INK, MUTE, UP, DOWN, GRID = "#0f1720", "#f2f4f7", "#9aa5b1", "#22c55e", "#ef4444", "#26313d"


def _pct(x: float) -> str:
    return f"{x:+.2f}".replace(".", ",") + "%"


def bars(title: str, subtitle: str, items: list[tuple[str, float]], source: str) -> bytes:
    """items: (etichetă, variație %), afișate în ordinea dată, de sus în jos. Imagine pătrată 1080×1080."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    n = len(items)
    fig = plt.figure(figsize=(10.8, 10.8), dpi=100, facecolor=BG)
    fig.text(0.06, 0.93, title, color=INK, fontsize=34, fontweight="bold")
    fig.text(0.06, 0.885, subtitle, color=MUTE, fontsize=18)
    ax = fig.add_axes([0.36, 0.12, 0.52, 0.72], facecolor=BG)
    vals = [v for _, v in items]
    ys = list(range(n))[::-1]
    ax.barh(ys, vals, color=[UP if v >= 0 else DOWN for v in vals], height=0.62)
    span = max(abs(v) for v in vals) or 1
    ax.set_xlim(-span * 1.45 if min(vals) < 0 else 0, span * 1.45 if max(vals) > 0 else 0)
    ax.axvline(0, color=MUTE, lw=1)
    for y, (label, v) in zip(ys, items):
        ax.text(v + (span * 0.04 if v >= 0 else -span * 0.04), y, _pct(v), va="center",
                ha="left" if v >= 0 else "right", color=INK, fontsize=17, fontweight="bold")
        fig.text(0.06, 0.12 + 0.72 * (y + 0.5) / n, label, va="center", color=INK, fontsize=17)
    ax.set_yticks([])
    ax.set_xticks([])
    for s in ax.spines.values():
        s.set_visible(False)
    ax.set_ylim(-0.6, n - 0.4)
    fig.text(0.06, 0.05, source, color=MUTE, fontsize=13)
    fig.text(0.94, 0.05, "Victor Vilceanu finanțe", color=MUTE, fontsize=13, ha="right")
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=BG)
    plt.close(fig)
    return buf.getvalue()


def movers(d: dict, day: str, n: int = 5, min_value: float = 100_000) -> list[tuple[str, float]]:
    """Cele mai mari creșteri și scăderi ale zilei, din arhiva BVB (acțiunile cu rulaj ≥ min_value)."""
    rows = [e for e in d.get("days", {}).get(day, []) if e[4] >= min_value and e[3] != 0]
    up = sorted([e for e in rows if e[3] > 0], key=lambda e: -e[3])[:n]
    down = sorted([e for e in rows if e[3] < 0], key=lambda e: e[3])[:n]
    return [(e[0], e[3]) for e in up] + [(e[0], e[3]) for e in down[::-1]]
