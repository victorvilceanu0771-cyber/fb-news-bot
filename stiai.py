"""„Știai că?” – o cifră reală din ședințele recente ale BVB, din arhiva zilnică a botului (bvb_daily.json).

Doar fapte despre trecut (rulaje, ședințe pe plus, variații), fără nimic despre evoluția viitoare.
Tipul de cifră se rotește săptămânal, ca postările să nu se repete.
"""
from __future__ import annotations

from datetime import date

LIQUID = 100_000      # lei: rulaj mediu zilnic minim ca o acțiune să intre în comparații
LOOKBACK = 20         # ședințe


def _fmt(x: float, dec: int = 1) -> str:
    return f"{x:,.{dec}f}".replace(",", " ").replace(".", ",").replace(" ", ".")


def _mil(v: float) -> str:
    return _fmt(v / 1_000_000, 1) + " mil. lei"


def _d(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%d.%m")


def _window(d: dict, n: int = LOOKBACK) -> list[str]:
    return sorted(d.get("days", {}))[-n:]


def _liquid(d: dict, days: list[str]) -> set[str]:
    tot: dict[str, float] = {}
    for day in days:
        for e in d["days"][day]:
            tot[e[0]] = tot.get(e[0], 0) + e[4]
    return {s for s, v in tot.items() if v / len(days) >= LIQUID}


def _name(d: dict, s: str) -> str:
    n = d.get("names", {}).get(s)
    if n and n.isupper():
        n = n.title()
    return f"{s} ({n})" if n else s


def _de(n: int) -> str:
    """„23 de acțiuni”, dar „11 acțiuni” (regula numeralului în română)."""
    return f"{n} de" if n % 100 >= 20 or (n >= 100 and n % 100 == 0) else str(n)


def most_traded(d: dict) -> str | None:
    days = _window(d)
    if len(days) < 5:
        return None
    tot: dict[str, float] = {}
    for day in days:
        for e in d["days"][day]:
            tot[e[0]] = tot.get(e[0], 0) + e[4]
    total = sum(tot.values())
    top = sorted(tot.items(), key=lambda x: -x[1])[:3]
    if not total:
        return None
    s, v = top[0]
    rest = ", ".join(f"{x} ({_mil(y)})" for x, y in top[1:])
    return (f"în ultimele {len(days)} ședințe ({_d(days[0])}–{_d(days[-1])}) acțiunea cu cel mai mare rulaj la BVB a fost "
            f"{_name(d, s)}: {_mil(v)}, adică {_fmt(v / total * 100)}% din rulajul tuturor acțiunilor de pe piața "
            f"principală. Urmează {rest}.")


def most_up_days(d: dict) -> str | None:
    days = _window(d)
    if len(days) < 10:
        return None
    liq = _liquid(d, days)
    up: dict[str, int] = {}
    seen: dict[str, int] = {}
    for day in days:
        for e in d["days"][day]:
            if e[0] in liq:
                seen[e[0]] = seen.get(e[0], 0) + 1
                up[e[0]] = up.get(e[0], 0) + (e[3] > 0)
    cand = [(s, up[s], seen[s]) for s in up if seen[s] >= len(days) - 1]
    if not cand:
        return None
    s, u, n = max(cand, key=lambda x: (x[1] / x[2], x[2]))
    return (f"dintre acțiunile lichide (rulaj mediu de peste 100.000 lei pe zi), {_name(d, s)} a închis pe plus în "
            f"{u} din {n} ședințe în perioada {_d(days[0])}–{_d(days[-1])}.")


def biggest_moves(d: dict) -> str | None:
    days = _window(d)
    if len(days) < 5:
        return None
    best = worst = None
    for day in days:
        for e in d["days"][day]:
            if e[4] < LIQUID:
                continue
            if best is None or e[3] > best[1][3]:
                best = (day, e)
            if worst is None or e[3] < worst[1][3]:
                worst = (day, e)
    if not best or not worst or best[1][3] <= 0 or worst[1][3] >= 0:
        return None
    pct = lambda x: f"{x:+.2f}".replace(".", ",") + "%"
    return (f"în ultimele {len(days)} ședințe, cea mai mare creștere într-o singură zi (la un rulaj de peste 100.000 lei) "
            f"a avut-o {_name(d, best[1][0])}: {pct(best[1][3])} pe {_d(best[0])}. Cea mai mare scădere: "
            f"{_name(d, worst[1][0])}, {pct(worst[1][3])} pe {_d(worst[0])}.")


def turnover_trend(d: dict) -> str | None:
    days = _window(d, 10)
    if len(days) < 10:
        return None
    a = sum(e[4] for day in days[:5] for e in d["days"][day])
    b = sum(e[4] for day in days[5:] for e in d["days"][day])
    if not a:
        return None
    ch = (b - a) / a * 100
    verb = "a crescut" if ch > 0 else "a scăzut"
    return (f"rulajul acțiunilor de pe piața principală a BVB în ultimele 5 ședințe ({_d(days[5])}–{_d(days[-1])}) a fost de "
            f"{_mil(b)}, față de {_mil(a)} în cele 5 ședințe dinainte – {verb} cu {_fmt(abs(ch))}%.")


def breadth(d: dict) -> str | None:
    days = _window(d, 6)
    if len(days) < 6:
        return None
    first = {e[0]: e[1] for e in d["days"][days[0]] if e[1] > 0}
    last = {e[0]: e[1] for e in d["days"][days[-1]] if e[1] > 0}
    liq = _liquid(d, days[1:])
    up = sum(1 for s in liq if s in first and s in last and last[s] > first[s])
    down = sum(1 for s in liq if s in first and s in last and last[s] < first[s])
    if up + down < 10:
        return None
    return (f"dintre cele {_de(up + down)} acțiuni lichide care și-au schimbat prețul în ultimele 5 ședințe "
            f"({_d(days[1])}–{_d(days[-1])}), {up} au urcat și {down} au scăzut (prețul de închidere față de "
            f"{_d(days[0])}).")


def record_session(d: dict) -> str | None:
    days = _window(d)
    if len(days) < 10:
        return None
    tot = {day: sum(e[4] for e in d["days"][day]) for day in days}
    day = max(tot, key=tot.get)
    avg = sum(tot.values()) / len(tot)
    return (f"în ultimele {len(days)} ședințe, cel mai mare rulaj al acțiunilor de pe piața principală a fost pe "
            f"{_d(day)}: {_mil(tot[day])}, de {_fmt(tot[day] / avg)} ori media perioadei ({_mil(avg)}).")


FACTS = [most_traded, most_up_days, biggest_moves, turnover_trend, breadth, record_session]


def build(d: dict, today: date) -> str | None:
    """Rotește tipul de cifră după săptămâna anului; dacă datele nu ajung, încearcă următorul tip."""
    start = today.isocalendar().week % len(FACTS)
    for i in range(len(FACTS)):
        fact = FACTS[(start + i) % len(FACTS)](d)
        if fact:
            return "\n".join([f"💡 Știai că… {fact}", "", "💬 Te-a surprins cifra? Spune-ne în comentarii.", "",
                              "📰 Sursa: Bursa de Valori București – sumarul zilnic de tranzacționare (acțiuni, piața principală)",
                              "", "#BVB #StiaiCa"])
    return None
