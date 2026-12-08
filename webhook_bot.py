#!/usr/bin/env python3
"""
Telefy Telegram cloud bot — webhook version (stdlib only, no pip install).

Same bot as bot.py, but instead of polling getUpdates it receives
updates from Telegram as HTTP POSTs to /webhook. That is what lets it
run on Render's free Web Service: Telegram's POST is inbound traffic,
so it wakes the service up when a message arrives.

Run:  TELEGRAM_BOT_TOKEN=... WEBHOOK_URL=https://<service>.onrender.com \
      python3 webhook_bot.py
Local test: PORT=10000 TELEGRAM_BOT_TOKEN=dummy python3 webhook_bot.py

Token comes only from the TELEGRAM_BOT_TOKEN environment variable.
It is never hardcoded, never written to a file, never printed in logs.

How it works:
  * GET / and GET /health -> 200 "OK", so Render health checks pass.
  * POST /webhook -> one Telegram update (JSON). It is processed with
    bot.py's own handle_command / handle_file, so every command,
    folder, upload, tag, share link, vault and autobackup feature
    works exactly like the polling bot.
  * A webhook POST always answers 200, even if processing fails,
    so Telegram does not retry the same update endlessly.
  * On startup, if WEBHOOK_URL (or Render's RENDER_EXTERNAL_URL)
    is set, it registers <base>/webhook with Telegram via setWebhook.
"""
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bot  # noqa: E402

TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
PORT = int(os.environ.get("PORT", "10000"))


def webhook_base_url():
    """Base URL of this service, from env, or None if not configured."""
    base = (os.environ.get("WEBHOOK_URL", "") or "").strip()
    if not base:
        base = (os.environ.get("RENDER_EXTERNAL_URL", "") or "").strip()
    return base.rstrip("/") or None


def register_webhook():
    """Tell Telegram to POST updates to <base>/webhook. Returns True/False."""
    if not TOKEN:
        print("TELEGRAM_BOT_TOKEN set kora nei — setWebhook skip korlam.")
        return False
    base = webhook_base_url()
    if not base:
        print("WEBHOOK_URL set kora nei — setWebhook skip korlam. "
              "Server cholbe, kintu Telegram update pathabe na.")
        return False
    try:
        me = bot.api("getMe")
        username = (me.get("result") or {}).get("username", "")
        if username:
            bot.BOT_USERNAME = username
        url = base + "/webhook"
        res = bot.api("setWebhook", {"url": url})
        print(f"setWebhook {url}: {res.get('ok')}")
        return bool(res.get("ok"))
    except Exception as e:  # noqa: BLE001 - webhook still serves without it
        print("setWebhook failed:", e)
        return False


def process_update(upd):
    """Handle one Telegram update the same way bot.py's polling loop does."""
    if (upd or {}).get("channel_post"):
        c = bot.db()
        try:
            bot.handle_channel_post(c, upd["channel_post"])
        finally:
            c.close()
        return
    msg = (upd or {}).get("message")
    if not msg:
        return
    sender = msg.get("from") or {}
    chat = msg.get("chat") or {}
    if not sender.get("id") or not chat.get("id"):
        return
    if chat.get("type") != "private":
        return  # same rule as the polling bot: private chat only
    user_id = sender["id"]
    chat_id = chat["id"]
    c = bot.db()
    try:
        text = msg.get("text") or ""
        if text.startswith("/"):
            bot.handle_command(c, user_id, chat_id, text)
        elif any(k in msg for k in ("photo", "video", "document", "audio")):
            bot.handle_file(c, user_id, chat_id, msg)
        else:
            bot.send(chat_id, "File pathao, ba /help likho 🙂")
    finally:
        c.close()


class Handler(BaseHTTPRequestHandler):
    def _ok(self, body=b"OK"):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802 - http.server naming
        if self.path in ("/", "/health"):
            self._ok(b"OK - Telefy bot cholche")
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):  # noqa: N802 - http.server naming
        if self.path != "/webhook":
            self.send_response(404)
            self.end_headers()
            return
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length > 0 else b""
        # Always answer 200 for a webhook POST, even on failure,
        # so Telegram does not retry the same update endlessly.
        try:
            upd = json.loads(raw.decode("utf-8")) if raw else {}
            process_update(upd)
        except Exception as e:  # noqa: BLE001 - log, do not crash
            print("webhook update failed:", e)
        self._ok(b"OK")

    def log_message(self, fmt, *args):  # keep logs short, no bodies
        print(f"{self.address_string()} {fmt % args}", flush=True)


def main():
    if not TOKEN:
        print("TELEGRAM_BOT_TOKEN set koro, tarpor abar chalao.\n"
              "Token pabe @BotFather theke: Telegram-e /newbot likho.")
    register_webhook()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    print(f"Webhook bot cholche… port {PORT}, path /webhook", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
