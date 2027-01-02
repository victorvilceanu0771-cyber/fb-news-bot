"""Notificări Telegram cu filtru ales de abonat: știri din România/BVB, externe și/sau educație și rezumate.

Cum funcționează (fără server, în aceeași rulare GitHub Actions la 5 minute):
- la fiecare rulare citim mesajele noi trimise botului (getUpdates) și răspundem la
  /start, /setari, /stop și la apăsarea butoanelor;
- după fiecare postare pe Pagină, trimitem același text abonaților care au bifat categoria ei;
- cine bifează o categorie de știri primește imediat ultimele 3 știri publicate din ea.

Date personale: păstrăm doar ID-ul conversației Telegram și alegerea făcută, criptate în
telegram.json cu o cheie derivată din TELEGRAM_BOT_TOKEN (secret GitHub). /stop le șterge.
Fără TELEGRAM_BOT_TOKEN modulul nu face nimic.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import time
from pathlib import Path

import requests

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
STATE = Path(__file__).with_name("telegram.json")
API = "https://api.telegram.org/bot{token}/{method}"

CATS = {
    "ro": "🇷🇴 România / BVB",
    "world": "🌍 Externe",
    "edu": "📚 Educație și rezumate",
}
CAT_HELP = ("🇷🇴 știri din România și de la BVB · 🌍 știri externe · 📚 revista presei, lecția zilei, "
            "calendarul, topurile BVB și alte rezumate")
PRIVACY_URL = "https://github.com/victorvilceanu0771-cyber/fb-news-bot/blob/main/CONFIDENTIALITATE.md"
PRIVACY = ("Păstrăm doar ID-ul acestei conversații și alegerile tale, ca să-ți putem trimite știrile. "
           "Trimite /stop oricând și le ștergem. Detalii: " + PRIVACY_URL)
WELCOME = ("Bun venit! Aici primești postările de pe Pagina „Victor Vîlceanu finanțe”, "
           "fiecare cu sursa ei. Nu conțin recomandări de investiții.")
ASK = "Apasă pe categorii ca să le bifezi sau să le debifezi (poți alege mai multe):"
FOOTER = "\n\n⚙️ Schimbi ce primești sau renunți din butoanele de jos (sau /setari, /stop)."
SYMS_HELP = ("📌 Emitenții tăi: poți urmări și anumite companii de la BVB. Scrie aici simbolurile lor, separate prin "
             "spațiu, de exemplu TLV SNP H2O BRD, și trimite (sau /urmaresc TLV). Primești tot ce publicăm despre ele, "
             "rapoartele lor curente de la BVB și reamintiri înainte de ultima zi cu drept la dividend și de AGA. "
             "Lista ta: /emitenti · scoți unul cu /renunt TLV. Răspunsul vine în cel mult 5 minute.")
BTN_CHANGE = "⚙️ Schimbă ce primesc"
BTN_STOP = "🔕 Renunț la abonare"
# tastatura fixă de sub câmpul de mesaj, vizibilă abonaților tot timpul
BTN_SYMS = "📌 Emitenții mei"
MAX_SYMS = 20
REPLY_KB = {"keyboard": [[{"text": BTN_CHANGE}, {"text": BTN_SYMS}], [{"text": BTN_STOP}]],
            "resize_keyboard": True, "is_persistent": True}
REMOVE_KB = {"remove_keyboard": True}
STOP_TEXT = "Gata, nu mai primești notificări, iar datele tale au fost șterse. Trimite /start ca să revii."
WELCOME_SUB = ("✅ Te-ai abonat! De acum, butoanele de jos îți permit oricând să schimbi ce primești, "
               "să-ți alegi emitenții urmăriți (📌 Emitenții mei) sau să renunți la abonare.")
BACKFILL_N = 3


def enabled() -> bool:
    return bool(TOKEN)


# ---------- stare criptată ----------

def _fernet():
    from cryptography.fernet import Fernet
    key = base64.urlsafe_b64encode(hashlib.sha256(("abonati-telegram:" + TOKEN).encode()).digest())
    return Fernet(key)


def load(log=print) -> dict:
    empty = {"offset": 0, "subs": {}}
    if not STATE.exists():
        return empty
    try:
        blob = json.loads(STATE.read_text(encoding="utf-8")).get("data", "")
        data = json.loads(_fernet().decrypt(blob.encode()).decode())
        data.setdefault("offset", 0)
        data.setdefault("subs", {})
        return data
    except Exception as exc:  # cheie schimbată sau fișier stricat
        log(f"[telegram] nu pot citi abonații ({type(exc).__name__}); pornesc de la zero.")
        return empty


def save(data: dict) -> None:
    blob = _fernet().encrypt(json.dumps(data, ensure_ascii=False).encode()).decode()
    STATE.write_text(json.dumps({"data": blob, "count": len(data.get("subs", {}))}) + "\n", encoding="utf-8")


# ---------- API Telegram ----------

def _call(method: str, **params) -> dict:
    resp = requests.post(API.format(token=TOKEN, method=method), json=params, timeout=30)
    try:
        data = resp.json()
    except ValueError:
        data = {"ok": False, "description": resp.text[:200]}
    data["_status"] = resp.status_code
    return data


def norm(v) -> list[str]:
    """Categoriile alese (compatibil cu formatele vechi: „ro”/„world”/„all”, listă, sau dict cu emitenți)."""
    if isinstance(v, dict):
        v = v.get("c", [])
    if v == "all":
        return list(CATS)
    if isinstance(v, str):
        return [v] if v in CATS else []
    return [c for c in CATS if c in (v or [])]


def syms_of(v) -> list[str]:
    """Emitenții BVB urmăriți de abonat."""
    return list(v.get("s", [])) if isinstance(v, dict) else []


def _put(subs: dict, cid, cats: list[str], syms: list[str]) -> None:
    """Salvează alegerile; fără categorii și fără emitenți, abonatul e șters."""
    if cats or syms:
        subs[str(cid)] = {"c": cats, "s": syms} if syms else cats
    else:
        subs.pop(str(cid), None)


def _keyboard(current: list[str]) -> dict:
    rows = [[{"text": ("✅ " if k in current else "▫️ ") + v, "callback_data": f"sub:t:{k}"}] for k, v in CATS.items()]
    rows.append([{"text": "📰 Toate", "callback_data": "sub:all"}])
    if current:
        rows.append([{"text": "🔕 Oprește notificările", "callback_data": "sub:stop"}])
    return {"inline_keyboard": rows}


def _status(current: list[str], syms: list[str] | None = None) -> str:
    parts = []
    if current:
        parts.append("Acum primești: " + ", ".join(CATS[c] for c in current) + ".")
    if syms:
        parts.append("Emitenții tăi: " + ", ".join(syms) + ".")
    return " ".join(parts) or "Momentan nu primești nimic."


def menu_text(current: list[str], intro: str = "", syms: list[str] | None = None) -> str:
    parts = [intro] if intro else []
    parts += [ASK, CAT_HELP, SYMS_HELP, _status(current, syms)]
    if not current and not syms:
        parts.append(PRIVACY)
    return "\n\n".join(parts)


def _syms_text(syms: list[str], note: str = "") -> str:
    lines = [note] if note else []
    if syms:
        lines.append("📌 Urmărești: " + ", ".join(syms) + ".")
        lines.append("Primești tot ce publicăm despre ei (rezultate, AGA, dividende, tranzacții ale conducerii, "
                     "știri), rapoartele curente de la BVB și reamintiri înainte de ultima zi cu drept la dividend "
                     "și de AGA.")
        lines.append("Ca să scoți un emitent, apasă pe el mai jos.")
    else:
        lines.append("📌 Nu urmărești încă niciun emitent.")
    lines.append(f"Ca să adaugi, scrie simbolurile BVB, de exemplu: TLV SNP H2O (cel mult {MAX_SYMS}).")
    return "\n\n".join(lines)


def _syms_keyboard(syms: list[str]) -> dict | None:
    if not syms:
        return None
    btns = [{"text": f"❌ {x}", "callback_data": f"sym:del:{x}"} for x in syms]
    return {"inline_keyboard": [btns[i:i + 4] for i in range(0, len(btns), 4)]}


def _parse_syms(text: str) -> list[str]:
    return [t for t in re.split(r"[\s,;]+", text.upper()) if t]


QUIZ_RX = re.compile(r"^\s*(?:r[aă]spuns(?:ul)?\s*[:\-]?\s*)?([abc])\s*[\).]?\s*$", re.I)
QUIZ_LETTERS = "ABC"


def quiz_feedback(q: dict, letter: str) -> str:
    i = QUIZ_LETTERS.index(letter.upper())
    good = q["a"]
    head = "✅ Corect!" if i == good else f"❌ Nu e corect. Ai ales {QUIZ_LETTERS[i]}) {q['o'][i]}."
    return (f"{head}\n\nÎntrebarea: {q['q']}\nRăspunsul corect: {QUIZ_LETTERS[good]}) {q['o'][good]}\n\n{q['e']}\n\n"
            "🧠 Un nou quiz vine sâmbătă, aici pe Telegram.")


def handle(update: dict, subs: dict, known: frozenset | set = frozenset(), quiz: dict | None = None) -> list[tuple]:
    """Întoarce acțiunile de făcut: ('menu', chat, text, tastatură) / ('text', chat, mesaj[, tastatură])
    / ('answer', callback_id) / ('edit', chat, message_id, text, tastatură) / ('backfill', chat, categorii).
    `known`: simbolurile BVB valide (pentru „Emitenții mei”)."""
    if "callback_query" in update:
        cq = update["callback_query"]
        msg = cq.get("message") or {}
        chat = msg.get("chat") or {}
        data = cq.get("data", "")
        out = [("answer", cq.get("id"))]
        if chat.get("type") != "private" or not data.startswith(("sub:", "sym:")):
            return out
        cid = chat["id"]
        before = norm(subs.get(str(cid)))
        syms = syms_of(subs.get(str(cid)))
        if data.startswith("sym:del:"):
            x = data[8:]
            syms = [y for y in syms if y != x]
            _put(subs, cid, before, syms)
            out.append(("edit", cid, msg.get("message_id"), _syms_text(syms, f"Am scos {x}."), _syms_keyboard(syms)))
            if not before and not syms:
                out.append(("text", cid, STOP_TEXT, REMOVE_KB))
            return out
        cmd = data[4:]
        if cmd == "stop":
            subs.pop(str(cid), None)
            out.append(("edit", cid, msg.get("message_id"), "🔕 Abonare anulată.", None))
            out.append(("text", cid, STOP_TEXT, REMOVE_KB))
            return out
        if cmd == "keep":
            out.append(("edit", cid, msg.get("message_id"),
                        "👍 Rămâi abonat. " + _status(before, syms), None))
            return out
        if cmd == "all":
            after = list(CATS)
        else:
            cat = cmd[2:] if cmd.startswith("t:") else cmd  # „sub:ro” = butoanele din meniul vechi
            if cat not in CATS:
                return out
            after = [c for c in CATS if (c in before) != (c == cat)]
        _put(subs, cid, after, syms)
        active = bool(after or syms)
        out.append(("edit", cid, msg.get("message_id"), menu_text(after, syms=syms) + (FOOTER if active else ""),
                    _keyboard(after)))
        was_active = bool(before or syms)
        if active and not was_active:
            out.append(("text", cid, WELCOME_SUB, REPLY_KB))
        elif was_active and not active:
            out.append(("text", cid, STOP_TEXT, REMOVE_KB))
        added = [c for c in after if c not in before and c in ("ro", "world")]
        if added:
            out.append(("backfill", cid, added))
        return out
    msg = update.get("message") or {}
    chat = msg.get("chat") or {}
    if chat.get("type") != "private":
        return []
    raw = (msg.get("text") or "").strip()
    text = raw.lower().split("@")[0]
    cid = chat["id"]
    current = norm(subs.get(str(cid)))
    syms = syms_of(subs.get(str(cid)))
    active = bool(current or syms)
    if text in ("/stop", "stop"):
        subs.pop(str(cid), None)
        return [("text", cid, STOP_TEXT, REMOVE_KB)]
    qm = QUIZ_RX.match(raw)
    if qm:
        if quiz:
            return [("text", cid, quiz_feedback(quiz, qm.group(1)), REPLY_KB if active else None)]
        return [("text", cid, "Momentan nu e niciun quiz deschis. Următorul vine sâmbătă.", REPLY_KB if active else None)]
    if raw == BTN_STOP:
        if not active:
            return [("text", cid, "Nu ești abonat. Trimite /start ca să te abonezi.", REMOVE_KB)]
        return [("menu", cid, "Sigur vrei să renunți la abonare? " + _status(current, syms),
                 {"inline_keyboard": [[{"text": "Da, renunț", "callback_data": "sub:stop"},
                                       {"text": "Nu, rămân abonat", "callback_data": "sub:keep"}]]})]
    if raw == BTN_SYMS or text.split(" ")[0] in ("/emitenti", "/emitenți", "/emitentii", "/emitenții"):
        return [("menu", cid, _syms_text(syms), _syms_keyboard(syms))]
    words = raw.split(None, 1)
    cmd0 = words[0].lower().split("@")[0] if words else ""
    if cmd0 in ("/renunt", "/renunț", "/scoate"):
        drop = set(_parse_syms(words[1] if len(words) > 1 else ""))
        syms = [y for y in syms if y not in drop]
        _put(subs, cid, current, syms)
        out = [("text", cid, _syms_text(syms, "Gata."), _syms_keyboard(syms) or (REPLY_KB if current else REMOVE_KB))]
        return out
    # adăugare: „/urmaresc TLV SNP” sau un mesaj format doar din simboluri
    if cmd0 in ("/urmaresc", "/urmăresc", "/adauga", "/adaugă"):
        cand = _parse_syms(words[1] if len(words) > 1 else "")
    elif raw and not raw.startswith("/") and known and all(t in known for t in _parse_syms(raw)) \
            and len(_parse_syms(raw)) <= MAX_SYMS:
        cand = _parse_syms(raw)
    else:
        cand = None
    if cand is not None:
        if not cand:
            return [("menu", cid, _syms_text(syms), _syms_keyboard(syms))]
        ok = [t for t in dict.fromkeys(cand) if t in known]
        bad = [t for t in dict.fromkeys(cand) if t not in known]
        new = [t for t in ok if t not in syms]
        room = MAX_SYMS - len(syms)
        syms = syms + new[:max(room, 0)]
        _put(subs, cid, current, syms)
        notes = []
        if new[:max(room, 0)]:
            notes.append("✅ Am adăugat: " + ", ".join(new[:max(room, 0)]) + ".")
        if bad:
            notes.append("Nu am găsit la BVB simbolul: " + ", ".join(bad) + ". Verifică simbolul pe bvb.ro.")
        if len(new) > room:
            notes.append(f"Poți urmări cel mult {MAX_SYMS} emitenți.")
        acts = [("menu", cid, _syms_text(syms, " ".join(notes)), _syms_keyboard(syms))]
        if syms and not active:
            acts.append(("text", cid, WELCOME_SUB + "\n\n" + PRIVACY, REPLY_KB))
        return acts
    if raw == BTN_CHANGE:
        text = "/setari"
    intro = "" if active or text in ("/setari", "/setări", "/settings") else WELCOME
    return [("menu", cid, menu_text(current, intro, syms), _keyboard(current))]


def process_updates(log=print, dry_run: bool = False, recent=None, known=frozenset(), quiz=None) -> None:
    """Citește mesajele noi trimise botului și actualizează abonații."""
    if not TOKEN or dry_run:
        return
    data = load(log)
    if data.get("cmds") != 2:
        _call("setMyCommands", commands=[
            {"command": "start", "description": "Alege ce știri primești"},
            {"command": "setari", "description": "Schimbă categoriile de știri"},
            {"command": "emitenti", "description": "Emitenții BVB pe care îi urmărești"},
            {"command": "urmaresc", "description": "Urmărește emitenți, ex.: /urmaresc TLV SNP"},
            {"command": "renunt", "description": "Nu mai urmări un emitent, ex.: /renunt TLV"},
            {"command": "stop", "description": "Oprește notificările și șterge datele"},
        ])
        data["cmds"] = 2
    res = _call("getUpdates", offset=data["offset"], timeout=0,
                allowed_updates=["message", "callback_query"])
    if not res.get("ok"):
        log(f"[telegram] getUpdates: {res.get('description')}")
        return
    updates = res.get("result", [])
    if not data.get("me_logged") or updates:
        me = _call("getMe").get("result") or {}
        hook = _call("getWebhookInfo").get("result") or {}
        log(f"[telegram] bot @{me.get('username')}: {len(updates)} mesaje noi; "
            f"webhook={'da' if hook.get('url') else 'nu'}, în așteptare={hook.get('pending_update_count')}")
        data["me_logged"] = 1
    n = 0
    for upd in updates:
        data["offset"] = upd["update_id"] + 1
        for act in handle(upd, data["subs"], known, quiz):
            n += 1
            if act[0] == "menu":
                _call("sendMessage", chat_id=act[1], text=act[2], reply_markup=act[3])
            elif act[0] == "text":
                params = {"chat_id": act[1], "text": act[2]}
                if len(act) > 3 and act[3]:
                    params["reply_markup"] = act[3]
                _call("sendMessage", **params)
            elif act[0] == "answer":
                _call("answerCallbackQuery", callback_query_id=act[1])
            elif act[0] == "edit":
                params = {"chat_id": act[1], "message_id": act[2], "text": act[3]}
                if act[4]:
                    params["reply_markup"] = act[4]
                _call("editMessageText", **params)
            elif act[0] == "backfill" and recent:
                try:
                    msgs = recent(set(act[2]), BACKFILL_N)
                except Exception as exc:
                    log(f"[telegram] nu am putut citi ultimele știri: {exc}")
                    msgs = []
                if msgs:
                    _call("sendMessage", chat_id=act[1], text=f"🕘 Ultimele {len(msgs)} știri publicate din categoria aleasă:")
                for m in msgs:
                    _call("sendMessage", chat_id=act[1], text=m[:4000], reply_markup=REPLY_KB)
                    time.sleep(0.05)
    save(data)
    if n:
        log(f"[telegram] {n} cereri procesate; abonați: {len(data['subs'])}")


def recipients(subs: dict, cat: str | None, symbols=()) -> list[str]:
    """Abonații care au bifat categoria sau urmăresc unul dintre emitenți (fiecare o singură dată)."""
    want = set(symbols or ())
    return [cid for cid, v in subs.items() if (cat and cat in norm(v)) or (want & set(syms_of(v)))]


def _send_photo(cid: int, image: bytes, caption: str) -> dict:
    data = {"chat_id": cid, "reply_markup": json.dumps(REPLY_KB)}
    if len(caption) <= 1024:
        data["caption"] = caption
    resp = requests.post(API.format(token=TOKEN, method="sendPhoto"), data=data,
                         files={"photo": ("grafic.png", image, "image/png")}, timeout=60)
    try:
        r = resp.json()
    except ValueError:
        r = {"ok": False}
    r["_status"] = resp.status_code
    if r.get("ok") and "caption" not in data:
        r = _call("sendMessage", chat_id=cid, text=caption, reply_markup=REPLY_KB)
    return r


def notify(cat: str | None, message: str, log=print, dry_run: bool = False, image: bytes | None = None,
           symbols=()) -> int:
    """Trimite postarea abonaților care au ales categoria ei ('ro', 'world', 'edu') sau care urmăresc unul
    dintre emitenții ei (`symbols`). cat=None: doar celor care urmăresc emitenții."""
    if not TOKEN or dry_run:
        return 0
    data = load(log)
    sent, gone = 0, []
    text = message[:3900] + FOOTER
    for cid in recipients(data["subs"], cat, symbols):
        r = (_send_photo(int(cid), image, text) if image
             else _call("sendMessage", chat_id=int(cid), text=text, reply_markup=REPLY_KB))
        if r.get("ok"):
            sent += 1
        elif r.get("_status") == 403:  # abonatul a blocat botul
            gone.append(cid)
        elif r.get("_status") == 429:
            time.sleep(float((r.get("parameters") or {}).get("retry_after", 1)))
        time.sleep(0.05)  # sub limita Telegram de ~30 mesaje/secundă
    for cid in gone:
        data["subs"].pop(cid, None)
    if gone:
        save(data)
    if sent or gone:
        log(f"[telegram] trimis la {sent} abonați ({cat}); eliminați {len(gone)} care au blocat botul")
    return sent


def send_to_followers(items: dict, header: str, footer: str, log=print, dry_run: bool = False) -> int:
    """Un mesaj per abonat, cu rândurile (items: simbol -> listă de rânduri) doar pentru emitenții lui."""
    if not TOKEN or dry_run or not items:
        return 0
    data = load(log)
    sent = 0
    for cid, v in data["subs"].items():
        lines = [ln for x in syms_of(v) for ln in items.get(x, [])]
        if not lines:
            continue
        text = "\n".join([header, ""] + lines + ["", footer]) + FOOTER
        r = _call("sendMessage", chat_id=int(cid), text=text[:4000], reply_markup=REPLY_KB)
        sent += 1 if r.get("ok") else 0
        time.sleep(0.05)
    if sent:
        log(f"[telegram] {header[:40]}: trimis la {sent} abonați")
    return sent


def followed_symbols(log=print) -> set[str]:
    """Toți emitenții urmăriți de cel puțin un abonat (ca să nu lucrăm degeaba)."""
    if not TOKEN:
        return set()
    return {x for v in load(log)["subs"].values() for x in syms_of(v)}


def poll_explanation(q: dict) -> str:
    """Explicația afișată de Telegram după răspuns (limită: 200 de caractere)."""
    e = q["e"]
    if len(e) <= 200:
        return e
    first = re.split(r"(?<=[.!?])\s+", e)[0]
    return first if len(first) <= 200 else first[:197].rsplit(" ", 1)[0] + "…"


def send_quiz_poll(q: dict, log=print, dry_run: bool = False) -> int:
    """Quiz-ul ca sondaj de tip „quiz” Telegram: abonatul bifează o variantă și vede pe loc dacă e corectă,
    care e varianta bună și explicația. Răspunsurile sunt anonime. Doar abonaților la „Educație și rezumate”."""
    if not TOKEN or dry_run:
        return 0
    data = load(log)
    sent = 0
    for cid, v in data["subs"].items():
        if "edu" not in norm(v):
            continue
        r = _call("sendPoll", chat_id=int(cid), question=f"🧠 Quiz-ul săptămânii: {q['q']}"[:300],
                  options=[{"text": o[:100]} for o in q["o"]], type="quiz", correct_option_id=q["a"],
                  explanation=poll_explanation(q), is_anonymous=True, reply_markup=REPLY_KB)
        sent += 1 if r.get("ok") else 0
        if not r.get("ok"):
            log(f"[telegram] quiz: {r.get('description')}")
        time.sleep(0.05)
    if sent:
        log(f"[telegram] quiz trimis la {sent} abonați")
    return sent
