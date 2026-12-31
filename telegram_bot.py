"""Notificări Telegram cu filtru ales de abonat: știri din România/BVB, externe sau toate.

Cum funcționează (fără server, în aceeași rulare GitHub Actions la 5 minute):
- la fiecare rulare citim mesajele noi trimise botului (getUpdates) și răspundem la
  /start, /setari, /stop și la apăsarea butoanelor;
- după fiecare știre publicată pe Pagină, trimitem același text abonaților care au ales
  categoria ei.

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

CHOICES = {
    "ro": "🇷🇴 România / BVB",
    "world": "🌍 Externe",
    "all": "📰 Toate știrile",
}
PRIVACY = ("Păstrăm doar ID-ul acestei conversații și alegerea ta, ca să-ți putem trimite știrile. "
           "Trimite /stop oricând și le ștergem.")
WELCOME = ("Bun venit! Aici primești știrile publicate pe Pagina „Victor Vîlceanu finanțe”, "
           "fiecare cu sursa ei. Nu conțin recomandări de investiții.\n\n"
           "Alege ce știri vrei să primești:")
FOOTER = "\n\n⚙️ Schimbă ce primești: /setari · Oprește: /stop"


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


def _keyboard(current: str | None = None) -> dict:
    rows = [[{"text": ("✅ " if k == current else "") + v, "callback_data": f"sub:{k}"}] for k, v in CHOICES.items()]
    if current:
        rows.append([{"text": "🔕 Oprește notificările", "callback_data": "sub:stop"}])
    return {"inline_keyboard": rows}


def _send_menu(chat_id: int, current: str | None, intro: str) -> None:
    text = intro + ("" if current else "\n\n" + PRIVACY)
    if current:
        text += f"\n\nAcum primești: {CHOICES[current]}."
    _call("sendMessage", chat_id=chat_id, text=text, reply_markup=_keyboard(current))


def _set(subs: dict, chat_id: int, choice: str) -> str:
    if choice == "stop":
        subs.pop(str(chat_id), None)
        return "Gata, nu mai primești notificări, iar datele tale au fost șterse. Trimite /start ca să revii."
    subs[str(chat_id)] = choice
    return f"Gata! Vei primi: {CHOICES[choice]}." + FOOTER


def handle(update: dict, subs: dict) -> list[tuple]:
    """Întoarce acțiunile de făcut (pentru teste): ('menu', chat, current, intro) / ('text', chat, mesaj)
    / ('answer', callback_id, chat, message_id, mesaj)."""
    out = []
    if "callback_query" in update:
        cq = update["callback_query"]
        msg = cq.get("message") or {}
        chat = msg.get("chat") or {}
        data = cq.get("data", "")
        if chat.get("type") != "private" or not data.startswith("sub:"):
            return [("answer", cq.get("id"), None, None, None)]
        choice = data[4:]
        if choice not in CHOICES and choice != "stop":
            return [("answer", cq.get("id"), None, None, None)]
        out.append(("answer", cq.get("id"), chat["id"], msg.get("message_id"), _set(subs, chat["id"], choice)))
        return out
    msg = update.get("message") or {}
    chat = msg.get("chat") or {}
    if chat.get("type") != "private":
        return out
    text = (msg.get("text") or "").strip().lower().split("@")[0]
    cid = chat["id"]
    current = subs.get(str(cid))
    if text in ("/stop", "stop"):
        out.append(("text", cid, _set(subs, cid, "stop")))
    elif text in ("/setari", "/setări", "/settings"):
        out.append(("menu", cid, current, "Ce știri vrei să primești?"))
    else:  # /start sau orice alt mesaj
        out.append(("menu", cid, current, WELCOME if not current else "Ce știri vrei să primești?"))
    return out


def process_updates(log=print, dry_run: bool = False) -> None:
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
                _send_menu(act[1], act[2], act[3])
            elif act[0] == "text":
                _call("sendMessage", chat_id=act[1], text=act[2])
            elif act[0] == "answer":
                _call("answerCallbackQuery", callback_query_id=act[1])
                if act[2] is not None:
                    _call("editMessageText", chat_id=act[2], message_id=act[3], text=act[4])
    save(data)
    if n:
        log(f"[telegram] {n} cereri procesate; abonați: {len(data['subs'])}")


def recipients(subs: dict, region: str) -> list[str]:
    want = "ro" if region == "ro" else "world"
    return [cid for cid, choice in subs.items() if choice in ("all", want)]


def notify(region: str, message: str, log=print, dry_run: bool = False) -> int:
    """Trimite știrea abonaților care au ales categoria ei. region: 'ro' sau 'world'."""
    if not TOKEN or dry_run:
        return 0
    data = load(log)
    sent, gone = 0, []
    text = message[:4000] + FOOTER
    for cid in recipients(data["subs"], region):
        r = _call("sendMessage", chat_id=int(cid), text=text)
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
        log(f"[telegram] trimis la {sent} abonați ({region}); eliminați {len(gone)} care au blocat botul")
    return sent
