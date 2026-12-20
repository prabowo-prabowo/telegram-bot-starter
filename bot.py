"""Telegram bot starter — stdlib only, long polling.

Features:
- /start, /help with inline keyboard menu
- FAQ answers loaded from faq.json (keyword matching)
- /subscribe, /unsubscribe, admin-only /broadcast <text>
- simple anti-spam link filter
- subscribers stored in SQLite

Run:
    BOT_TOKEN=123456:ABC... python3 bot.py

Optional env:
    ADMIN_IDS   comma-separated Telegram user ids allowed to /broadcast
    FAQ_FILE    path to FAQ config (default: faq.json next to this file)
    DB_FILE     path to SQLite db (default: subscribers.db)
    ALLOWED_DOMAINS  comma-separated domains exempt from the link filter

Never commit a real bot token. Keep it in the environment only.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
import time
import urllib.parse
import urllib.request

API_BASE = "https://api.telegram.org/bot{token}/{method}"

LINK_RE = re.compile(
    r"(https?://|www\.|t\.me/|telegram\.me/)[^\s]+"
    r"|\b[a-z0-9-]+\.(com|net|org|io|xyz|top|click|link|site|online)\b",
    re.IGNORECASE,
)
DOMAIN_RE = re.compile(r"(?:https?://|www\.)?([a-z0-9.-]+\.[a-z]{2,})", re.IGNORECASE)


# ---------------------------------------------------------------- FAQ logic

def load_faq(path: str) -> list[dict]:
    """Load FAQ entries: [{"question": str, "keywords": [str], "answer": str}]."""
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    entries = data.get("faq", data) if isinstance(data, dict) else data
    cleaned = []
    for entry in entries:
        question = str(entry.get("question", "")).strip()
        answer = str(entry.get("answer", "")).strip()
        keywords = [str(k).lower() for k in entry.get("keywords", [])]
        if question and answer:
            cleaned.append(
                {"question": question, "keywords": keywords, "answer": answer}
            )
    return cleaned


def match_faq(text: str, faq: list[dict]) -> dict | None:
    """Return the FAQ entry whose keywords best match the message text."""
    lowered = text.lower()
    best, best_score = None, 0
    for entry in faq:
        score = sum(1 for kw in entry["keywords"] if kw and kw in lowered)
        if score > best_score:
            best, best_score = entry, score
    return best if best_score > 0 else None


# ------------------------------------------------------------- anti-spam

def extract_domains(text: str) -> list[str]:
    return [m.group(1).lower().removeprefix("www.") for m in DOMAIN_RE.finditer(text)]


def is_spam(text: str, allowed_domains: set[str] | None = None) -> bool:
    """True if the message contains a link outside the allowed domains."""
    if not LINK_RE.search(text):
        return False
    allowed = {d.lower().removeprefix("www.") for d in (allowed_domains or set())}
    domains = extract_domains(text)
    if not domains:
        return True
    return any(
        not any(domain == ok or domain.endswith("." + ok) for ok in allowed)
        for domain in domains
    )


# ------------------------------------------------------------------- menus

def build_main_menu() -> dict:
    return {
        "inline_keyboard": [
            [{"text": "❓ FAQ", "callback_data": "menu:faq"}],
            [
                {"text": "🔔 Subscribe", "callback_data": "menu:subscribe"},
                {"text": "🔕 Unsubscribe", "callback_data": "menu:unsubscribe"},
            ],
            [{"text": "ℹ️ Help", "callback_data": "menu:help"}],
        ]
    }


def build_faq_keyboard(faq: list[dict]) -> dict:
    rows = [
        [{"text": entry["question"][:60], "callback_data": f"faq:{i}"}]
        for i, entry in enumerate(faq)
    ]
    rows.append([{"text": "⬅️ Back", "callback_data": "menu:main"}])
    return {"inline_keyboard": rows}


HELP_TEXT = (
    "Available commands:\n"
    "/start — open the main menu\n"
    "/help — this message\n"
    "/faq — browse frequently asked questions\n"
    "/subscribe — get broadcast updates\n"
    "/unsubscribe — stop broadcast updates\n"
    "\nYou can also just type a question and I'll try to match it to the FAQ."
)


# ---------------------------------------------------------- subscriber store

class SubscriberStore:
    def __init__(self, db_path: str = ":memory:"):
        self.conn = sqlite3.connect(db_path)
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS subscribers ("
            "chat_id INTEGER PRIMARY KEY, joined_at INTEGER NOT NULL)"
        )
        self.conn.commit()

    def add(self, chat_id: int) -> bool:
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO subscribers (chat_id, joined_at) VALUES (?, ?)",
            (chat_id, int(time.time())),
        )
        self.conn.commit()
        return cur.rowcount > 0

    def remove(self, chat_id: int) -> bool:
        cur = self.conn.execute(
            "DELETE FROM subscribers WHERE chat_id = ?", (chat_id,)
        )
        self.conn.commit()
        return cur.rowcount > 0

    def list_ids(self) -> list[int]:
        rows = self.conn.execute(
            "SELECT chat_id FROM subscribers ORDER BY joined_at"
        ).fetchall()
        return [row[0] for row in rows]

    def __contains__(self, chat_id: int) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM subscribers WHERE chat_id = ?", (chat_id,)
        ).fetchone()
        return row is not None


# ------------------------------------------------------------ update handling
# handle_update is pure logic: it returns a list of action dicts describing
# what to send, so it can be unit-tested without any network access.
# Action shapes:
#   {"type": "message", "chat_id": int, "text": str, "reply_markup": dict|None}
#   {"type": "broadcast", "chat_ids": [int], "text": str}
#   {"type": "delete", "chat_id": int, "message_id": int}

def _msg(chat_id: int, text: str, reply_markup: dict | None = None) -> dict:
    return {
        "type": "message",
        "chat_id": chat_id,
        "text": text,
        "reply_markup": reply_markup,
    }


def handle_update(
    update: dict,
    faq: list[dict],
    store: SubscriberStore,
    admin_ids: set[int] | None = None,
    allowed_domains: set[str] | None = None,
) -> list[dict]:
    admin_ids = admin_ids or set()

    callback = update.get("callback_query")
    if callback:
        chat_id = callback["message"]["chat"]["id"]
        data = callback.get("data", "")
        if data == "menu:main":
            return [_msg(chat_id, "Main menu:", build_main_menu())]
        if data == "menu:faq":
            return [_msg(chat_id, "Pick a question:", build_faq_keyboard(faq))]
        if data == "menu:help":
            return [_msg(chat_id, HELP_TEXT, build_main_menu())]
        if data == "menu:subscribe":
            store.add(chat_id)
            return [_msg(chat_id, "✅ Subscribed. You'll get broadcast updates.")]
        if data == "menu:unsubscribe":
            store.remove(chat_id)
            return [_msg(chat_id, "🔕 Unsubscribed. No more broadcasts.")]
        if data.startswith("faq:"):
            try:
                entry = faq[int(data.split(":", 1)[1])]
            except (ValueError, IndexError):
                return [_msg(chat_id, "That FAQ entry no longer exists.")]
            return [_msg(chat_id, entry["answer"], build_faq_keyboard(faq))]
        return []

    message = update.get("message") or {}
    chat_id = (message.get("chat") or {}).get("id")
    text = (message.get("text") or "").strip()
    if chat_id is None or not text:
        return []

    command, _, rest = text.partition(" ")
    command = command.lower().split("@", 1)[0]

    if command == "/start":
        return [
            _msg(
                chat_id,
                "👋 Welcome! Pick an option below, or just type your question.",
                build_main_menu(),
            )
        ]
    if command == "/help":
        return [_msg(chat_id, HELP_TEXT, build_main_menu())]
    if command == "/faq":
        return [_msg(chat_id, "Pick a question:", build_faq_keyboard(faq))]
    if command == "/subscribe":
        added = store.add(chat_id)
        return [
            _msg(
                chat_id,
                "✅ Subscribed. You'll get broadcast updates."
                if added
                else "You're already subscribed.",
            )
        ]
    if command == "/unsubscribe":
        removed = store.remove(chat_id)
        return [
            _msg(
                chat_id,
                "🔕 Unsubscribed. No more broadcasts."
                if removed
                else "You weren't subscribed.",
            )
        ]
    if command == "/broadcast":
        sender_id = (message.get("from") or {}).get("id")
        if sender_id not in admin_ids:
            return [_msg(chat_id, "⛔ Only admins can broadcast.")]
        payload = rest.strip()
        if not payload:
            return [_msg(chat_id, "Usage: /broadcast <message>")]
        targets = store.list_ids()
        return [
            {"type": "broadcast", "chat_ids": targets, "text": payload},
            _msg(chat_id, f"📣 Broadcast queued for {len(targets)} subscriber(s)."),
        ]

    # Plain text: anti-spam first, then FAQ keyword matching.
    if is_spam(text, allowed_domains):
        actions = []
        if message.get("message_id") is not None:
            actions.append(
                {
                    "type": "delete",
                    "chat_id": chat_id,
                    "message_id": message["message_id"],
                }
            )
        actions.append(
            _msg(chat_id, "🚫 Links aren't allowed here. Message removed.")
        )
        return actions

    entry = match_faq(text, faq)
    if entry:
        return [_msg(chat_id, entry["answer"], build_faq_keyboard(faq))]
    return [
        _msg(
            chat_id,
            "I don't have an answer for that yet. Try /faq to browse topics.",
            build_main_menu(),
        )
    ]


# --------------------------------------------------------------- Bot API I/O

class TelegramClient:
    def __init__(self, token: str):
        self.token = token

    def call(self, method: str, params: dict | None = None) -> dict:
        url = API_BASE.format(token=self.token, method=method)
        data = urllib.parse.urlencode(params or {}).encode()
        request = urllib.request.Request(url, data=data)
        with urllib.request.urlopen(request, timeout=65) as response:
            return json.loads(response.read().decode("utf-8"))

    def send_message(self, chat_id: int, text: str, reply_markup=None) -> dict:
        params = {"chat_id": chat_id, "text": text}
        if reply_markup:
            params["reply_markup"] = json.dumps(reply_markup)
        return self.call("sendMessage", params)

    def delete_message(self, chat_id: int, message_id: int) -> dict:
        return self.call(
            "deleteMessage", {"chat_id": chat_id, "message_id": message_id}
        )


def execute_actions(client: TelegramClient, actions: list[dict]) -> None:
    for action in actions:
        try:
            if action["type"] == "message":
                client.send_message(
                    action["chat_id"], action["text"], action.get("reply_markup")
                )
            elif action["type"] == "broadcast":
                for target in action["chat_ids"]:
                    client.send_message(target, action["text"])
            elif action["type"] == "delete":
                client.delete_message(action["chat_id"], action["message_id"])
        except Exception as exc:  # keep polling even if one send fails
            print(f"action failed: {action['type']}: {exc}", file=sys.stderr)


def parse_id_set(raw: str) -> set[int]:
    ids = set()
    for part in raw.split(","):
        part = part.strip()
        if part:
            ids.add(int(part))
    return ids


def main() -> int:
    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        print("BOT_TOKEN env var is required. See README.md.", file=sys.stderr)
        return 1

    here = os.path.dirname(os.path.abspath(__file__))
    faq_path = os.environ.get("FAQ_FILE", os.path.join(here, "faq.json"))
    db_path = os.environ.get("DB_FILE", os.path.join(here, "subscribers.db"))
    admin_ids = parse_id_set(os.environ.get("ADMIN_IDS", ""))
    allowed_domains = {
        d.strip().lower()
        for d in os.environ.get("ALLOWED_DOMAINS", "").split(",")
        if d.strip()
    }

    faq = load_faq(faq_path)
    store = SubscriberStore(db_path)
    client = TelegramClient(token)

    me = client.call("getMe")
    print(f"Bot running as @{me['result'].get('username', '?')} — Ctrl+C to stop.")

    offset = 0
    while True:
        try:
            result = client.call(
                "getUpdates",
                {"offset": offset, "timeout": 50, "allowed_updates": '["message","callback_query"]'},
            )
        except Exception as exc:
            print(f"getUpdates failed: {exc}; retrying in 3s", file=sys.stderr)
            time.sleep(3)
            continue
        for update in result.get("result", []):
            offset = update["update_id"] + 1
            actions = handle_update(update, faq, store, admin_ids, allowed_domains)
            execute_actions(client, actions)


if __name__ == "__main__":
    raise SystemExit(main())
