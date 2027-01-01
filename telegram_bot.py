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
BTN_CHANGE = "⚙️ Schimbă ce primesc"
BTN_STOP = "🔕 Renunț la abonare"
# tastatura fixă de sub câmpul de mesaj, vizibilă abonaților tot timpul
REPLY_KB = {"keyboard": [[{"text": BTN_CHANGE}, {"text": BTN_STOP}]], "resize_keyboard": True, "is_persistent": True}
REMOVE_KB = {"remove_keyboard": True}
STOP_TEXT = "Gata, nu mai primești notificări, iar datele tale au fost șterse. Trimite /start ca să revii."
WELCOME_SUB = ("✅ Te-ai abonat! De acum, butoanele de jos îți permit oricând să schimbi ce primești "
               "sau să renunți la abonare.")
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
    """Alegerea salvată: listă de categorii (compatibil cu formatul vechi „ro”/„world”/„all”)."""
    if v == "all":
        return list(CATS)
    if isinstance(v, str):
        return [v] if v in CATS else []
    return [c for c in CATS if c in (v or [])]


def _keyboard(current: list[str]) -> dict:
    rows = [[{"text": ("✅ " if k in current else "▫️ ") + v, "callback_data": f"sub:t:{k}"}] for k, v in CATS.items()]
    rows.append([{"text": "📰 Toate", "callback_data": "sub:all"}])
    if current:
        rows.append([{"text": "🔕 Oprește notificările", "callback_data": "sub:stop"}])
    return {"inline_keyboard": rows}


def _status(current: list[str]) -> str:
    if not current:
        return "Momentan nu primești nimic."
    return "Acum primești: " + ", ".join(CATS[c] for c in current) + "."


def menu_text(current: list[str], intro: str = "") -> str:
    parts = [intro] if intro else []
    parts += [ASK, CAT_HELP, _status(current)]
    if not current:
        parts.append(PRIVACY)
    return "\n\n".join(parts)


def handle(update: dict, subs: dict) -> list[tuple]:
    """Întoarce acțiunile de făcut: ('menu', chat, text, tastatură) / ('text', chat, mesaj)
    / ('answer', callback_id) / ('edit', chat, message_id, text, tastatură) / ('backfill', chat, categorii)."""
    if "callback_query" in update:
        cq = update["callback_query"]
        msg = cq.get("message") or {}
        chat = msg.get("chat") or {}
        data = cq.get("data", "")
        out = [("answer", cq.get("id"))]
        if chat.get("type") != "private" or not data.startswith("sub:"):
            return out
        cid = chat["id"]
        before = norm(subs.get(str(cid)))
        cmd = data[4:]
        if cmd == "stop":
            subs.pop(str(cid), None)
            out.append(("edit", cid, msg.get("message_id"), "🔕 Abonare anulată.", None))
            out.append(("text", cid, STOP_TEXT, REMOVE_KB))
            return out
        if cmd == "keep":
            out.append(("edit", cid, msg.get("message_id"),
                        "👍 Rămâi abonat. " + _status(before), None))
            return out
        if cmd == "all":
            after = list(CATS)
        else:
            cat = cmd[2:] if cmd.startswith("t:") else cmd  # „sub:ro” = butoanele din meniul vechi
            if cat not in CATS:
                return out
            after = [c for c in CATS if (c in before) != (c == cat)]
        if after:
            subs[str(cid)] = after
        else:
            subs.pop(str(cid), None)
        out.append(("edit", cid, msg.get("message_id"), menu_text(after) + (FOOTER if after else ""), _keyboard(after)))
        if after and not before:
            out.append(("text", cid, WELCOME_SUB, REPLY_KB))
        elif before and not after:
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
    if text in ("/stop", "stop"):
        subs.pop(str(cid), None)
        return [("text", cid, STOP_TEXT, REMOVE_KB)]
    if raw == BTN_STOP:
        if not current:
            return [("text", cid, "Nu ești abonat. Trimite /start ca să te abonezi.", REMOVE_KB)]
        return [("menu", cid, "Sigur vrei să renunți la abonare? " + _status(current),
                 {"inline_keyboard": [[{"text": "Da, renunț", "callback_data": "sub:stop"},
                                       {"text": "Nu, rămân abonat", "callback_data": "sub:keep"}]]})]
    if raw == BTN_CHANGE:
        text = "/setari"
    intro = "" if current or text in ("/setari", "/setări", "/settings") else WELCOME
    return [("menu", cid, menu_text(current, intro), _keyboard(current))]


def process_updates(log=print, dry_run: bool = False, recent=None) -> None:
    """Citește mesajele noi trimise botului și actualizează abonații."""
    if not TOKEN or dry_run:
        return
    data = load(log)
    if not data.get("cmds"):
        _call("setMyCommands", commands=[
            {"command": "start", "description": "Alege ce știri primești"},
            {"command": "setari", "description": "Schimbă categoria de știri"},
            {"command": "stop", "description": "Oprește notificările și șterge datele"},
        ])
        data["cmds"] = 1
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
        for act in handle(upd, data["subs"]):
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


def recipients(subs: dict, cat: str) -> list[str]:
    return [cid for cid, v in subs.items() if cat in norm(v)]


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


def notify(cat: str, message: str, log=print, dry_run: bool = False, image: bytes | None = None) -> int:
    """Trimite postarea abonaților care au ales categoria ei: 'ro', 'world' (știri) sau 'edu'."""
    if not TOKEN or dry_run:
        return 0
    data = load(log)
    sent, gone = 0, []
    text = message[:3900] + FOOTER
    for cid in recipients(data["subs"], cat):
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
