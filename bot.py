#!/usr/bin/env python3
"""
Telefy-style Telegram cloud bot — MVP (stdlib only, no pip install needed).

Idea from the Facebook video Abu shared (Agent Hunter, 2026-12-07):
Telefy Cloud turns Telegram into a Google Photos / Drive replacement —
folders, original-quality uploads, search, favourites, private vault.

This bot is the same idea in bot form:
  * Send any photo / video / file to the bot -> it is saved in your cloud
    (Telegram keeps the file; the bot only stores its file_id + folder).
  * /newfolder Wedding Photos  -> make a folder
  * /setfolder Wedding Photos  -> uploads after this go into that folder
  * /files, /search, /fav, /get, /stats, /vault

NOT in this bot (Telefy app has them, a bot cannot do them the same way):
  * automatic face recognition (manual /tag bodle ache),
    phone auto-backup without the user sending files,
    desktop sync beyond Telegram, share-links that
    work without Telegram, fingerprint unlock.

Run:  TELEGRAM_BOT_TOKEN=... python3 bot.py
Get a token free from @BotFather on Telegram: /newbot
Python 3.10+ , no extra packages.
"""
import hashlib
import json
import os
import secrets
import sqlite3
import time
import urllib.parse
import urllib.request

TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
BOT_USERNAME = os.environ.get("TELEGRAM_BOT_USERNAME", "").strip()
DB_PATH = os.environ.get("BOT_DB", os.path.join(os.path.dirname(__file__), "cloud.db"))
API = "https://api.telegram.org/bot" + TOKEN
VAULT_UNLOCK_SECONDS = 10 * 60


# ---------- Telegram API (stdlib) ----------

def api(method, data=None, timeout=60):
    url = API + "/" + method
    payload = urllib.parse.urlencode(data or {}).encode() if data else None
    req = urllib.request.Request(url, data=payload)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def send(chat_id, text, reply_to=None):
    data = {"chat_id": chat_id, "text": text}
    if reply_to:
        data["reply_to_message_id"] = reply_to
    try:
        return api("sendMessage", data)
    except Exception as e:  # noqa: BLE001 - keep the bot alive on one bad send
        print("send failed:", e)


def send_file(chat_id, kind, file_id, caption=None):
    method = {"photo": "sendPhoto", "video": "sendVideo",
              "audio": "sendAudio", "document": "sendDocument"}.get(kind, "sendDocument")
    field = {"photo": "photo", "video": "video",
             "audio": "audio", "document": "document"}.get(kind, "document")
    data = {"chat_id": chat_id, field: file_id}
    if caption:
        data["caption"] = caption
    return api(method, data)


# ---------- Storage (SQLite) ----------

def db():
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    c.executescript("""
        CREATE TABLE IF NOT EXISTS folders(
            id INTEGER PRIMARY KEY, user_id INTEGER, name TEXT,
            is_vault INTEGER DEFAULT 0, pin_hash TEXT, created INTEGER);
        CREATE TABLE IF NOT EXISTS files(
            id INTEGER PRIMARY KEY, user_id INTEGER, folder_id INTEGER,
            kind TEXT, file_id TEXT, name TEXT, size INTEGER,
            caption TEXT, fav INTEGER DEFAULT 0, created INTEGER);
        CREATE TABLE IF NOT EXISTS users(
            user_id INTEGER PRIMARY KEY, current_folder INTEGER,
            vault_unlocked_until INTEGER DEFAULT 0,
            autobackup INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS tags(
            id INTEGER PRIMARY KEY, user_id INTEGER, file_id INTEGER,
            person TEXT, created INTEGER);
        CREATE TABLE IF NOT EXISTS shares(
            id INTEGER PRIMARY KEY, user_id INTEGER, file_id INTEGER,
            token TEXT UNIQUE, created INTEGER);
        CREATE TABLE IF NOT EXISTS links(
            id INTEGER PRIMARY KEY, user_id INTEGER, folder_id INTEGER,
            source TEXT, created INTEGER);
    """)
    # Migrations for DBs created by the earlier version.
    cols = [r[1] for r in c.execute("PRAGMA table_info(users)")]
    if "autobackup" not in cols:
        c.execute("ALTER TABLE users ADD COLUMN autobackup INTEGER DEFAULT 0")
    fcols = [r[1] for r in c.execute("PRAGMA table_info(folders)")]
    if "recovery_hash" not in fcols:
        c.execute("ALTER TABLE folders ADD COLUMN recovery_hash TEXT")
    c.commit()
    return c


def human(n):
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} TB"


def get_folder(c, user_id, name):
    return c.execute(
        "SELECT * FROM folders WHERE user_id=? AND lower(name)=lower(?)",
        (user_id, name)).fetchone()


def current_folder(c, user_id):
    row = c.execute("SELECT current_folder FROM users WHERE user_id=?",
                    (user_id,)).fetchone()
    if row and row[0]:
        f = c.execute("SELECT * FROM folders WHERE id=?", (row[0],)).fetchone()
        if f:
            return f
    f = c.execute("SELECT * FROM folders WHERE user_id=? ORDER BY id LIMIT 1",
                  (user_id,)).fetchone()
    if not f:
        c.execute("INSERT INTO folders(user_id,name,created) VALUES(?,?,?)",
                  (user_id, "General", int(time.time())))
        c.commit()
        f = c.execute("SELECT * FROM folders WHERE user_id=? ORDER BY id LIMIT 1",
                      (user_id,)).fetchone()
    c.execute("INSERT INTO users(user_id,current_folder) VALUES(?,?) "
              "ON CONFLICT(user_id) DO UPDATE SET current_folder=excluded.current_folder",
              (user_id, f["id"]))
    c.commit()
    return f


def vault_locked(c, user_id, folder):
    if not folder or not folder["is_vault"]:
        return False
    row = c.execute("SELECT vault_unlocked_until FROM users WHERE user_id=?",
                    (user_id,)).fetchone()
    return not row or row[0] < time.time()


def get_or_create_folder(c, user_id, name):
    f = get_folder(c, user_id, name)
    if f:
        return f
    c.execute("INSERT INTO folders(user_id,name,created) VALUES(?,?,?)",
              (user_id, name, int(time.time())))
    c.commit()
    return get_folder(c, user_id, name)


def set_current_folder(c, user_id, folder_id):
    c.execute("INSERT INTO users(user_id,current_folder) VALUES(?,?) "
              "ON CONFLICT(user_id) DO UPDATE SET current_folder=excluded.current_folder",
              (user_id, folder_id))
    c.commit()


def file_line(r):
    star = " ⭐" if r["fav"] else ""
    return f"#{r['id']} {r['kind']} — {r['name']} ({human(r['size'])}){star}"


def vault_file_hidden(c, user_id, file_row):
    """True if this file lives in the vault and the vault is locked."""
    f = c.execute("SELECT * FROM folders WHERE id=?", (file_row["folder_id"],)).fetchone()
    return vault_locked(c, user_id, f)


def visible_files(c, user_id, rows):
    return [r for r in rows if not vault_file_hidden(c, user_id, r)]


def make_recovery_key():
    groups = []
    for _ in range(3):
        groups.append("".join(str(secrets.randbelow(10)) for _ in range(4)))
    return "-".join(groups)


def recovery_hash(key):
    norm = key.replace("-", "").replace(" ", "").strip()
    return hashlib.sha256(norm.encode()).hexdigest()


def share_link(token):
    username = BOT_USERNAME or "your_bot_username"
    return f"https://t.me/{username}?start=share_{token}"


def forwarded_source(msg):
    """Name of the chat/user a forwarded message came from, or None."""
    chat = msg.get("forward_from_chat") or {}
    if chat.get("title"):
        return chat["title"]
    origin = msg.get("forward_origin") or {}
    if isinstance(origin, dict):
        ochat = origin.get("chat") or {}
        if ochat.get("title"):
            return ochat["title"]
        sender = origin.get("sender_user") or {}
        if sender.get("first_name"):
            return sender["first_name"]
    sender = msg.get("forward_from") or {}
    if sender.get("first_name"):
        return sender["first_name"]
    if msg.get("forward_sender_name"):
        return msg["forward_sender_name"]
    return None


def linked_folder_for(c, user_id, source):
    """Folder linked to a source chat, or to any forwarded message ('*')."""
    if source:
        row = c.execute(
            "SELECT * FROM links WHERE user_id=? AND lower(source)=lower(?)",
            (user_id, source)).fetchone()
        if row:
            f = c.execute("SELECT * FROM folders WHERE id=?", (row["folder_id"],)).fetchone()
            if f:
                return f
    row = c.execute("SELECT * FROM links WHERE user_id=? AND source='*'",
                    (user_id,)).fetchone()
    if row:
        return c.execute("SELECT * FROM folders WHERE id=?", (row["folder_id"],)).fetchone()
    return None


def unlock_vault(c, user_id):
    until = int(time.time()) + VAULT_UNLOCK_SECONDS
    c.execute("INSERT INTO users(user_id,vault_unlocked_until) VALUES(?,?) "
              "ON CONFLICT(user_id) DO UPDATE SET vault_unlocked_until=excluded.vault_unlocked_until",
              (user_id, until))
    c.commit()


# ---------- Commands ----------

HELP = """☁️ *Telefy-style Cloud Bot* — Banglish help

*Upload:* jekono photo / video / file pathao — bot folder-e save korbe.
*Folder:*
/newfolder <name> — notun folder
/folders — sob folder dekho
/setfolder <name> — ekhon theke upload ei folder-e jabe
*Gallery:*
/gallery — tarikh / mash onujayi file sajano
/recent — shesh 10 ta file
/bytype <photo|video|document|audio> — type onujayi dekho
*Manush (face recognition-er bodle):*
/tag <id> <naam> — file-e manush-er naam tag koro
/people — kader tag korecho dekho
/person <naam> — oi manush-er sob file
*Chat = Folder:*
/link <folder> — forward kora file oi folder-e jabe
/link <chat-er naam> <folder> — oi chat theke forward kora file oi folder-e jabe
/unlink [naam] — link uthao
/links — sob link dekho
*Channel = Folder:*
/channel <@channel> [folder] — channel-ta ke folder banao, channel-er notun post auto oi folder-e save hobe
/channel-er age bot-ke channel-e admin banate hobe
*Auto-backup:*
/autobackup on|off — on thakle media Auto Backup folder-eo save hobe
/backup <Camera|WhatsApp|Screenshots|Downloads> — oi source-er backup folder banao
*Dekha / khuje pawa:*
/files [folder] — file list
/search <kotha> — naam / caption diye khujo
/fav <id> — favourite on/off
/get <id> — file ta abar pathabe
/stats — koto file, koto MB
/delete <id> — file muche felo
*Share:*
/share <id> — Telegram deep link banao
/shares — tomar share link-gulo
/unshare <token> — share link bondho koro
*Private Vault:*
/vault <4-digit PIN> — PIN diye vault folder banao, recovery key pabe
/unlock <PIN> — 10 min-er jonno vault kholo
/recover <recovery-key> — PIN bhulle recovery key diye kholo
/lock — vault abar lock koro
*Sync / Pro:*
/sync — shob device-e kivabe pabe
/pro — ei bot-e ki ki free, Telefy Pro-te ki extra

Note: file Telegram-ei thake, bot shudhu tar reference rakhe — tai
original quality thake, ar bot bondho thakleo file haray na.
Shotti kotha: bot nije phone-er folder porte pare na, chehara
chinte pare na, ar Telegram chara browser-e download-er link
dite pare na — egulo Telefy app-er kaj, bot-er na.
"""

WELCOME = ("Assalamu alaikum, Abu! 👋 Ami tomar personal cloud bot.\n\n"
           "Amake jekono photo, video ba file pathao — ami folder kore "
           "guchiye rakhbo, pore /files diye khuje pabe.\n\n"
           "/help likhe sob command dekho, ar /newfolder diye shuru koro — "
           "jemon: /newfolder Wedding Photos")


def handle_command(c, user_id, chat_id, text):
    parts = text.split(None, 1)
    cmd = parts[0].lower().split("@")[0]
    arg = parts[1].strip() if len(parts) > 1 else ""

    if cmd == "/start":
        if arg.startswith("share_"):
            token = arg[len("share_"):]
            share = c.execute("SELECT * FROM shares WHERE token=? AND user_id=?",
                              (token, user_id)).fetchone()
            if not share:
                return send(chat_id, "❌ Ei share link-ta ar kaj kore na, ba bhul.")
            r = c.execute("SELECT * FROM files WHERE id=? AND user_id=?",
                          (share["file_id"], user_id)).fetchone()
            if not r:
                return send(chat_id, "❌ Share kora file-ta ar nei.")
            f = c.execute("SELECT * FROM folders WHERE id=?", (r["folder_id"],)).fetchone()
            if vault_locked(c, user_id, f):
                return send(chat_id, "🔒 Ei file vault-e locked.")
            try:
                send_file(chat_id, r["kind"], r["file_id"], r["caption"] or r["name"])
            except Exception as e:  # noqa: BLE001
                send(chat_id, f"File pathate parlam na: {e}")
            return None
        current_folder(c, user_id)
        return send(chat_id, WELCOME)
    if cmd == "/help":
        return send(chat_id, HELP)

    if cmd == "/newfolder":
        if not arg:
            return send(chat_id, "Folder-er naam dao: /newfolder Wedding Photos")
        if get_folder(c, user_id, arg):
            return send(chat_id, f"⚠️ '{arg}' folder ta agei ache.")
        c.execute("INSERT INTO folders(user_id,name,created) VALUES(?,?,?)",
                  (user_id, arg, int(time.time())))
        c.commit()
        return send(chat_id, f"📁 Folder toiri: {arg}\n/setfolder {arg} diye ekhane upload koro.")

    if cmd == "/folders":
        rows = c.execute("SELECT * FROM folders WHERE user_id=? ORDER BY name",
                         (user_id,)).fetchall()
        cur = current_folder(c, user_id)
        lines = ["📁 Tomar folders:"]
        for r in rows:
            n = c.execute("SELECT COUNT(*) FROM files WHERE folder_id=?",
                          (r["id"],)).fetchone()[0]
            mark = " 👈 ekhane upload hocche" if r["id"] == cur["id"] else ""
            lock = " 🔒" if r["is_vault"] else ""
            lines.append(f"• {r['name']}{lock} — {n} file{mark}")
        return send(chat_id, "\n".join(lines))

    if cmd == "/setfolder":
        f = get_folder(c, user_id, arg) if arg else None
        if not f:
            return send(chat_id, "Folder ta pelam na. /folders diye naam check koro.")
        if vault_locked(c, user_id, f):
            return send(chat_id, "🔒 Vault locked. Age /unlock <PIN> dao.")
        c.execute("INSERT INTO users(user_id,current_folder) VALUES(?,?) "
                  "ON CONFLICT(user_id) DO UPDATE SET current_folder=excluded.current_folder",
                  (user_id, f["id"]))
        c.commit()
        return send(chat_id, f"✅ Ekhon theke upload jabe: {f['name']}")

    if cmd == "/gallery":
        rows = c.execute("SELECT * FROM files WHERE user_id=? ORDER BY created DESC LIMIT 60",
                         (user_id,)).fetchall()
        rows = visible_files(c, user_id, rows)
        if not rows:
            return send(chat_id, "🖼️ Gallery khali. File pathalei ekhane asbe.")
        months = {}
        for r in rows:
            key = time.strftime("%Y-%m", time.localtime(r["created"]))
            months.setdefault(key, []).append(r)
        lines = ["🖼️ Gallery — mash onujayi:"]
        for key in sorted(months, reverse=True):
            items = months[key]
            lines.append(f"\n📅 {key} ({len(items)} file):")
            for r in items[:5]:
                lines.append("  " + file_line(r))
            if len(items) > 5:
                lines.append(f"  … ar {len(items) - 5} ta")
        return send(chat_id, "\n".join(lines))

    if cmd == "/recent":
        rows = c.execute("SELECT * FROM files WHERE user_id=? ORDER BY created DESC LIMIT 10",
                         (user_id,)).fetchall()
        rows = visible_files(c, user_id, rows)
        if not rows:
            return send(chat_id, "🕒 Ekhono kono file nei.")
        lines = ["🕒 Shesh file-gulo:"]
        for r in rows:
            f = c.execute("SELECT name FROM folders WHERE id=?", (r["folder_id"],)).fetchone()
            lines.append(file_line(r) + (f" — 📁 {f['name']}" if f else ""))
        return send(chat_id, "\n".join(lines))

    if cmd == "/bytype":
        kind = arg.lower()
        if kind not in ("photo", "video", "document", "audio"):
            return send(chat_id, "Type dao: /bytype photo | video | document | audio")
        rows = c.execute("SELECT * FROM files WHERE user_id=? AND kind=? "
                         "ORDER BY created DESC LIMIT 20", (user_id, kind)).fetchall()
        rows = visible_files(c, user_id, rows)
        if not rows:
            return send(chat_id, f"📂 '{kind}' type-er kono file nei.")
        lines = [f"📂 {kind} ({len(rows)} ta):"]
        for r in rows:
            lines.append(file_line(r))
        return send(chat_id, "\n".join(lines))

    if cmd == "/tag":
        bits = arg.split(None, 1)
        if len(bits) < 2 or not bits[0].isdigit():
            return send(chat_id, "/tag <id> <naam> — jemon /tag 3 Amma")
        r = c.execute("SELECT * FROM files WHERE id=? AND user_id=?",
                      (int(bits[0]), user_id)).fetchone()
        if not r:
            return send(chat_id, "File ta pelam na.")
        person = bits[1].strip()
        exists = c.execute("SELECT * FROM tags WHERE user_id=? AND file_id=? AND lower(person)=lower(?)",
                           (user_id, r["id"], person)).fetchone()
        if not exists:
            c.execute("INSERT INTO tags(user_id,file_id,person,created) VALUES(?,?,?,?)",
                      (user_id, r["id"], person, int(time.time())))
            c.commit()
        return send(chat_id, f"🏷️ Tag korlam: {r['name']} → {person}")

    if cmd == "/people":
        rows = c.execute("SELECT person, COUNT(*) AS n FROM tags WHERE user_id=? "
                         "GROUP BY lower(person) ORDER BY n DESC", (user_id,)).fetchall()
        if not rows:
            return send(chat_id, "👥 Ekhono kauke tag koroni. /tag <id> <naam> diye tag koro.")
        lines = ["👥 Tag kora manush:"]
        for r in rows:
            lines.append(f"• {r['person']} — {r['n']} file")
        lines.append("\n/person <naam> diye oi manush-er file dekho.")
        return send(chat_id, "\n".join(lines))

    if cmd == "/person":
        if not arg:
            return send(chat_id, "/person <naam> — jemon /person Amma")
        rows = c.execute(
            "SELECT f.* FROM files f JOIN tags t ON t.file_id=f.id "
            "WHERE t.user_id=? AND f.user_id=? AND lower(t.person)=lower(?) "
            "ORDER BY f.created DESC LIMIT 20",
            (user_id, user_id, arg)).fetchall()
        rows = visible_files(c, user_id, rows)
        if not rows:
            return send(chat_id, f"👤 '{arg}' naam-e kono tag kora file pelam na.")
        lines = [f"👤 {arg} ({len(rows)} file):"]
        for r in rows:
            lines.append(file_line(r))
        return send(chat_id, "\n".join(lines))

    if cmd == "/link":
        bits = arg.split(None, 1)
        if not bits:
            return send(chat_id, "/link <folder> — forward kora file oi folder-e jabe.\n"
                                 "Ba /link <chat-er naam> <folder>")
        if len(bits) == 1:
            source, folder_name = "*", bits[0]
        else:
            source, folder_name = bits[0], bits[1]
        f = get_or_create_folder(c, user_id, folder_name)
        if vault_locked(c, user_id, f):
            return send(chat_id, "🔒 Vault locked. Age /unlock <PIN> dao.")
        c.execute("DELETE FROM links WHERE user_id=? AND lower(source)=lower(?)",
                  (user_id, source))
        c.execute("INSERT INTO links(user_id,folder_id,source,created) VALUES(?,?,?,?)",
                  (user_id, f["id"], source, int(time.time())))
        c.commit()
        what = "jekono chat theke forward kora file" if source == "*" else f"'{source}' theke forward kora file"
        return send(chat_id, f"🔗 Link korlam: {what} → 📁 {f['name']}")

    if cmd == "/unlink":
        if not arg:
            n = c.execute("DELETE FROM links WHERE user_id=?", (user_id,)).rowcount
            c.commit()
            return send(chat_id, "🔗 Sob link uthalam." if n else "Kono link chilo na.")
        cur = c.execute("DELETE FROM links WHERE user_id=? AND (lower(source)=lower(?) "
                        "OR folder_id IN (SELECT id FROM folders WHERE user_id=? AND lower(name)=lower(?)))",
                        (user_id, arg, user_id, arg))
        c.commit()
        return send(chat_id, "🔗 Link uthalam." if cur.rowcount else "Oi naam-e kono link pelam na.")

    if cmd == "/links":
        rows = c.execute(
            "SELECT l.source, fo.name FROM links l JOIN folders fo ON fo.id=l.folder_id "
            "WHERE l.user_id=? ORDER BY l.source", (user_id,)).fetchall()
        if not rows:
            return send(chat_id, "🔗 Kono link nei. /link <folder> diye link koro.")
        lines = ["🔗 Link kora chat → folder:"]
        for r in rows:
            src = "jekono chat" if r["source"] == "*" else r["source"]
            lines.append(f"• {src} → 📁 {r['name']}")
        return send(chat_id, "\n".join(lines))

    if cmd == "/channel":
        if not arg:
            return send(chat_id, "/channel <@channel> [folder] — jemon /channel @amar_channel\n"
                                 "Ba /channel @amar_channel Amar Folder\n\n"
                                 "Age bot-ke channel-e admin banate hobe, nahole "
                                 "channel-er post bot pabe na.")
        bits = arg.split(None, 1)
        ref = bits[0].strip()
        # t.me/amar_channel link holeo shudhu naam-ta nebo.
        if "t.me/" in ref:
            ref = ref.rstrip("/").split("t.me/")[-1].split("/")[0].split("?")[0]
        ref = ref.lstrip("@").strip()
        if not ref:
            return send(chat_id, "Channel-er naam dao: /channel @amar_channel")
        folder_name = bits[1].strip() if len(bits) > 1 else ref
        f = get_or_create_folder(c, user_id, folder_name)
        if vault_locked(c, user_id, f):
            return send(chat_id, "🔒 Vault locked. Age /unlock <PIN> dao.")
        # Channel post asle je naam-gulo diye milbe, sobgulo link kore rakhi.
        for source in (ref, "@" + ref):
            c.execute("DELETE FROM links WHERE user_id=? AND lower(source)=lower(?)",
                      (user_id, source))
            c.execute("INSERT INTO links(user_id,folder_id,source,created) VALUES(?,?,?,?)",
                      (user_id, f["id"], source, int(time.time())))
        c.commit()
        return send(chat_id, f"📺 Channel link korlam: @{ref} → 📁 {f['name']}\n\n"
                             "1️⃣ Telegram-e channel-ta khulo\n"
                             "2️⃣ @Mrtavishbot-ke admin banao\n"
                             "3️⃣ Channel-e notun photo / video / file post koro — "
                             "bot auto ei folder-e save korbe.\n"
                             "/files diye folder-er file dekhte parbe.")

    if cmd == "/autobackup":
        if arg.lower() not in ("on", "off"):
            row = c.execute("SELECT autobackup FROM users WHERE user_id=?", (user_id,)).fetchone()
            state = "on" if row and row[0] else "off"
            return send(chat_id, f"💾 Auto-backup ekhon: {state}\n/autobackup on ba /autobackup off likho.\n\n"
                                 "Shotti kotha: bot nije phone-er folder porte pare na — "
                                 "tumi file pathalei bot seta Auto Backup folder-eo save korbe.")
        on = 1 if arg.lower() == "on" else 0
        c.execute("INSERT INTO users(user_id,autobackup) VALUES(?,?) "
                  "ON CONFLICT(user_id) DO UPDATE SET autobackup=excluded.autobackup",
                  (user_id, on))
        c.commit()
        return send(chat_id, "💾 Auto-backup on korlam — ekhon theke media Auto Backup folder-eo save hobe."
                             if on else "💾 Auto-backup off korlam.")

    if cmd == "/backup":
        allowed = {"camera": "Camera", "whatsapp": "WhatsApp",
                   "screenshots": "Screenshots", "downloads": "Downloads"}
        if arg.lower() not in allowed:
            return send(chat_id, "Konta backup korbe? /backup Camera | WhatsApp | Screenshots | Downloads")
        name = f"Backup - {allowed[arg.lower()]}"
        f = get_or_create_folder(c, user_id, name)
        set_current_folder(c, user_id, f["id"])
        return send(chat_id, f"💾 Backup folder toiri: {name}\nEkhon theke upload ekhane jabe. "
                             f"{allowed[arg.lower()]}-er file-gulo ekhane pathao — "
                             "bot nije phone theke nite pare na, tumi pathate hobe.")

    if cmd == "/share":
        if not arg.isdigit():
            return send(chat_id, "/share <id> — jemon /share 3")
        r = c.execute("SELECT * FROM files WHERE id=? AND user_id=?",
                      (int(arg), user_id)).fetchone()
        if not r:
            return send(chat_id, "File ta pelam na.")
        f = c.execute("SELECT * FROM folders WHERE id=?", (r["folder_id"],)).fetchone()
        if f and f["is_vault"]:
            return send(chat_id, "🔒 Vault-er file share kora jabe na.")
        existing = c.execute("SELECT * FROM shares WHERE user_id=? AND file_id=?",
                             (user_id, r["id"])).fetchone()
        if existing:
            token = existing["token"]
        else:
            token = secrets.token_urlsafe(9)
            c.execute("INSERT INTO shares(user_id,file_id,token,created) VALUES(?,?,?,?)",
                      (user_id, r["id"], token, int(time.time())))
            c.commit()
        return send(chat_id, f"🔗 Share link: {share_link(token)}\nFile: {r['name']}\n\n"
                             "Note: link khulte Telegram lagbe — Telegram chara "
                             "browser-e download-er link bot dite pare na.")

    if cmd == "/shares":
        rows = c.execute(
            "SELECT s.token, f.name FROM shares s JOIN files f ON f.id=s.file_id "
            "WHERE s.user_id=? ORDER BY s.created DESC", (user_id,)).fetchall()
        if not rows:
            return send(chat_id, "🔗 Ekhono kono share link nei. /share <id> diye banao.")
        lines = ["🔗 Tomar share link-gulo:"]
        for r in rows:
            lines.append(f"• {r['name']}\n  {share_link(r['token'])}")
        return send(chat_id, "\n".join(lines))

    if cmd == "/unshare":
        if not arg:
            return send(chat_id, "/unshare <token> — token-ta /shares-e pabe.")
        token = arg.replace("share_", "").strip()
        cur = c.execute("DELETE FROM shares WHERE user_id=? AND token=?", (user_id, token))
        c.commit()
        return send(chat_id, "🔗 Share link bondho korlam." if cur.rowcount else "Oi token-e kono share pelam na.")

    if cmd == "/sync":
        return send(chat_id, "🔄 Sync — kivabe shob device-e pabe:\n"
                             "• File Telegram-ei thake, bot shudhu file_id rakhe.\n"
                             "• Phone, computer, jekono device-e Telegram khule bot-ke "
                             "/get <id> likhlei file pabe — alada sync lagbe na.\n"
                             "• Kintu bot-ta cholte hobe: computer bondho hole bot-o bondho.\n"
                             "• Eta Telegram-er sync, Telefy app-er moto alada desktop sync na.")

    if cmd == "/pro":
        return send(chat_id, "⭐ Pro — ei bot-e ki free, Telefy Pro-te ki extra:\n\n"
                             "Ei bot-e emnitei free / unlimited:\n"
                             "• Unlimited folder, file, search, favourite\n"
                             "• Original quality upload (Telegram-er 2GB/file limit porjonto)\n"
                             "• Private Vault (PIN + recovery key), share link\n"
                             "• Kono ad nei, kono Pro kinte hobe na\n\n"
                             "Telefy Pro-te extra ja ache, bot-e nei:\n"
                             "• Face recognition, phone auto-backup, desktop sync\n"
                             "• Telegram chara browser share link")

    if cmd == "/files":
        f = get_folder(c, user_id, arg) if arg else current_folder(c, user_id)
        if not f:
            return send(chat_id, "Folder ta pelam na.")
        if vault_locked(c, user_id, f):
            return send(chat_id, "🔒 Vault locked. Age /unlock <PIN> dao.")
        rows = c.execute("SELECT * FROM files WHERE folder_id=? ORDER BY id DESC LIMIT 30",
                         (f["id"],)).fetchall()
        if not rows:
            return send(chat_id, f"📂 {f['name']} khali. File pathalei ekhane asbe.")
        lines = [f"📂 {f['name']} ({len(rows)} file):"]
        for r in rows:
            star = " ⭐" if r["fav"] else ""
            lines.append(f"#{r['id']} {r['kind']} — {r['name']} ({human(r['size'])}){star}")
        lines.append("\n/get <id> diye file ta abar pabe.")
        return send(chat_id, "\n".join(lines))

    if cmd == "/search":
        if not arg:
            return send(chat_id, "Ki khujcho? /search wedding")
        rows = c.execute(
            "SELECT * FROM files WHERE user_id=? AND (name LIKE ? OR caption LIKE ?) "
            "ORDER BY id DESC LIMIT 20",
            (user_id, f"%{arg}%", f"%{arg}%")).fetchall()
        if not rows:
            return send(chat_id, f"🔍 '{arg}' diye kichu pelam na.")
        lines = [f"🔍 '{arg}' — {len(rows)} ta pelam:"]
        for r in rows:
            lines.append(f"#{r['id']} {r['kind']} — {r['name']} ({human(r['size'])})")
        return send(chat_id, "\n".join(lines))

    if cmd == "/fav":
        if not arg.isdigit():
            return send(chat_id, "/fav <id> — jemon /fav 3")
        r = c.execute("SELECT * FROM files WHERE id=? AND user_id=?",
                      (int(arg), user_id)).fetchone()
        if not r:
            return send(chat_id, "File ta pelam na.")
        c.execute("UPDATE files SET fav=1-fav WHERE id=?", (r["id"],))
        c.commit()
        return send(chat_id, f"{'⭐ Favourite korlam' if not r['fav'] else '☆ Favourite uthalam'}: {r['name']}")

    if cmd == "/get":
        if not arg.isdigit():
            return send(chat_id, "/get <id> — jemon /get 3")
        r = c.execute("SELECT * FROM files WHERE id=? AND user_id=?",
                      (int(arg), user_id)).fetchone()
        if not r:
            return send(chat_id, "File ta pelam na.")
        f = c.execute("SELECT * FROM folders WHERE id=?", (r["folder_id"],)).fetchone()
        if vault_locked(c, user_id, f):
            return send(chat_id, "🔒 Vault locked. Age /unlock <PIN> dao.")
        try:
            send_file(chat_id, r["kind"], r["file_id"], r["caption"] or r["name"])
        except Exception as e:  # noqa: BLE001
            send(chat_id, f"File pathate parlam na: {e}")
        return None

    if cmd == "/delete":
        if not arg.isdigit():
            return send(chat_id, "/delete <id> — jemon /delete 3")
        cur = c.execute("DELETE FROM files WHERE id=? AND user_id=?",
                        (int(arg), user_id))
        c.commit()
        return send(chat_id, "🗑️ File muche fellam." if cur.rowcount else "File ta pelam na.")

    if cmd == "/stats":
        n, total = c.execute(
            "SELECT COUNT(*), COALESCE(SUM(size),0) FROM files WHERE user_id=?",
            (user_id,)).fetchone()
        nf = c.execute("SELECT COUNT(*) FROM folders WHERE user_id=?",
                       (user_id,)).fetchone()[0]
        return send(chat_id, f"📊 Tomar cloud:\n• {n} file\n• {human(total)} mot\n• {nf} folder")

    if cmd == "/vault":
        if not arg.isdigit() or len(arg) < 4:
            return send(chat_id, "4-digit PIN dao: /vault 1234")
        pin = hashlib.sha256(arg.encode()).hexdigest()
        rec_key = make_recovery_key()
        rec_hash = recovery_hash(rec_key)
        f = get_folder(c, user_id, "Private Vault")
        if f:
            c.execute("UPDATE folders SET is_vault=1, pin_hash=?, recovery_hash=? WHERE id=?",
                      (pin, rec_hash, f["id"]))
        else:
            c.execute("INSERT INTO folders(user_id,name,is_vault,pin_hash,recovery_hash,created) "
                      "VALUES(?,?,1,?,?,?)", (user_id, "Private Vault", pin, rec_hash, int(time.time())))
        c.commit()
        return send(chat_id, "🔒 Private Vault toiri! /setfolder Private Vault diye "
                             "sekhane upload koro, /unlock <PIN> diye khulbe.\n\n"
                             f"🗝️ Recovery key (ekbar-i dekhabe, jotno kore rekho):\n{rec_key}\n"
                             "PIN bhulle /recover <recovery-key> diye vault khulte parbe.\n"
                             "Bot shudhu key-tar hash rakhe, key-ta nije rakhe na.")

    if cmd == "/recover":
        if not arg:
            return send(chat_id, "/recover <recovery-key> — jemon /recover 1234-5678-9012")
        f = get_folder(c, user_id, "Private Vault")
        if not f:
            return send(chat_id, "Vault ekhono banano hoyni. /vault <PIN> diye banao.")
        if not f["recovery_hash"]:
            return send(chat_id, "❌ Ei vault-er recovery key set kora nei. "
                                 "/vault <notun PIN> diye notun PIN + recovery key banao.")
        if recovery_hash(arg) != f["recovery_hash"]:
            return send(chat_id, "❌ Bhul recovery key.")
        unlock_vault(c, user_id)
        return send(chat_id, "🔓 Recovery key thik ache — vault khula, 10 min-er jonno.")

    if cmd == "/unlock":
        f = get_folder(c, user_id, "Private Vault")
        if not f:
            return send(chat_id, "Vault ekhono banano hoyni. /vault <PIN> diye banao.")
        if hashlib.sha256(arg.encode()).hexdigest() != f["pin_hash"]:
            return send(chat_id, "❌ Bhul PIN.")
        unlock_vault(c, user_id)
        return send(chat_id, "🔓 Vault khula — 10 min-er jonno.")

    if cmd == "/lock":
        c.execute("UPDATE users SET vault_unlocked_until=0 WHERE user_id=?", (user_id,))
        c.commit()
        return send(chat_id, "🔒 Vault lock korlam.")

    return send(chat_id, "Command ta bujhlam na. /help dekho.")


def handle_file(c, user_id, chat_id, msg):
    kind, file_id, name, size = None, None, "file", 0
    caption = msg.get("caption", "")
    if "photo" in msg:
        p = msg["photo"][-1]  # largest = original quality
        kind, file_id, size = "photo", p["file_id"], p.get("file_size", 0)
        name = caption or f"photo_{p['file_unique_id']}.jpg"
    elif "video" in msg:
        v = msg["video"]
        kind, file_id, size = "video", v["file_id"], v.get("file_size", 0)
        name = v.get("file_name") or caption or f"video_{v['file_unique_id']}.mp4"
    elif "document" in msg:
        d = msg["document"]
        kind, file_id, size = "document", d["file_id"], d.get("file_size", 0)
        name = d.get("file_name") or caption or "document"
    elif "audio" in msg:
        a = msg["audio"]
        kind, file_id, size = "audio", a["file_id"], a.get("file_size", 0)
        name = a.get("file_name") or a.get("title") or caption or "audio"
    if not kind:
        return send(chat_id, "Ei type-er file ekhono support kori na — photo / video / file pathao.")
    source = forwarded_source(msg)
    folder = None
    if source:
        folder = linked_folder_for(c, user_id, source)
        if not folder:
            folder = get_or_create_folder(c, user_id, source)
    if not folder:
        folder = current_folder(c, user_id)
    if vault_locked(c, user_id, folder):
        return send(chat_id, "🔒 Vault locked. Age /unlock <PIN> dao, nahole onno folder set koro.")
    cur = c.execute(
        "INSERT INTO files(user_id,folder_id,kind,file_id,name,size,caption,created) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (user_id, folder["id"], kind, file_id, name, size, caption, int(time.time())))
    c.commit()
    file_row_id = cur.lastrowid
    # Auto-backup: on thakle media Auto Backup YYYY-MM folder-eo record koro.
    # Bot nije phone-er folder porte pare na — tumi pathalei eta hobe.
    ab = c.execute("SELECT autobackup FROM users WHERE user_id=?", (user_id,)).fetchone()
    if ab and ab[0] and kind in ("photo", "video"):
        ab_name = "Auto Backup " + time.strftime("%Y-%m", time.localtime())
        ab_folder = get_or_create_folder(c, user_id, ab_name)
        if ab_folder["id"] != folder["id"]:
            c.execute(
                "INSERT INTO files(user_id,folder_id,kind,file_id,name,size,caption,created) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (user_id, ab_folder["id"], kind, file_id, name, size, caption, int(time.time())))
            c.commit()
    send(chat_id, f"✅ Save korlam: {name} ({human(size)})\n📁 {folder['name']}  •  ID #{file_row_id}\n"
                  f"/get {file_row_id} diye pore abar pabe.")


def handle_channel_post(c, msg):
    """Save media from a linked channel post into its folder.

    Channel posts have no 'from' user — the owner is the user who
    linked the channel with /channel. The bot must be an admin of
    the channel, otherwise Telegram never sends these updates.
    Returns True if the post was saved, False otherwise.
    """
    chat = msg.get("chat") or {}
    title = chat.get("title") or ""
    username = chat.get("username") or ""
    candidates = []
    if username:
        candidates += ["@" + username, username]
    if title:
        candidates.append(title)
    if chat.get("id") is not None:
        candidates.append(str(chat["id"]))
    link = None
    for cand in candidates:
        link = c.execute(
            "SELECT * FROM links WHERE lower(source)=lower(?)", (cand,)).fetchone()
        if link:
            break
    if not link and title:
        # Folder-er naam channel-er title-er soman holeo milbe.
        link = c.execute(
            "SELECT l.* FROM links l JOIN folders fo ON fo.id=l.folder_id "
            "WHERE lower(fo.name)=lower(?)", (title,)).fetchone()
    if not link:
        return False
    owner_id = link["user_id"]
    folder = c.execute("SELECT * FROM folders WHERE id=?", (link["folder_id"],)).fetchone()
    if not folder:
        return False
    kind, file_id, name, size = None, None, "file", 0
    caption = msg.get("caption", "")
    if "photo" in msg:
        p = msg["photo"][-1]
        kind, file_id, size = "photo", p["file_id"], p.get("file_size", 0)
        name = caption or f"photo_{p['file_unique_id']}.jpg"
    elif "video" in msg:
        v = msg["video"]
        kind, file_id, size = "video", v["file_id"], v.get("file_size", 0)
        name = v.get("file_name") or caption or f"video_{v['file_unique_id']}.mp4"
    elif "document" in msg:
        d = msg["document"]
        kind, file_id, size = "document", d["file_id"], d.get("file_size", 0)
        name = d.get("file_name") or caption or "document"
    elif "audio" in msg:
        a = msg["audio"]
        kind, file_id, size = "audio", a["file_id"], a.get("file_size", 0)
        name = a.get("file_name") or a.get("title") or caption or "audio"
    if not kind:
        return False
    cur = c.execute(
        "INSERT INTO files(user_id,folder_id,kind,file_id,name,size,caption,created) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (owner_id, folder["id"], kind, file_id, name, size, caption, int(time.time())))
    c.commit()
    send(owner_id, f"✅ Channel {title or username} theke save korlam: {name} ({human(size)})\n"
                   f"📁 {folder['name']}  •  ID #{cur.lastrowid}")
    return True


def main():
    if not TOKEN:
        print("TELEGRAM_BOT_TOKEN set koro, tarpor abar chalao.\n"
              "Token pabe @BotFather theke: Telegram-e /newbot likho.")
        raise SystemExit(2)
    print("Cloud bot cholche… Ctrl+C diye bondho koro.")
    global BOT_USERNAME
    if not BOT_USERNAME:
        try:
            me = api("getMe")
            BOT_USERNAME = (me.get("result") or {}).get("username", "")
        except Exception:  # noqa: BLE001 - share links fall back to placeholder
            pass
    offset = 0
    while True:
        try:
            res = api("getUpdates", {"offset": offset, "timeout": 50}, timeout=70)
        except Exception as e:  # noqa: BLE001 - network hiccup: wait and retry
            print("poll error:", e)
            time.sleep(5)
            continue
        for upd in res.get("result", []):
            offset = upd["update_id"] + 1
            if upd.get("channel_post"):
                c = db()
                try:
                    handle_channel_post(c, upd["channel_post"])
                finally:
                    c.close()
                continue
            msg = upd.get("message")
            if not msg:
                continue
            user_id = msg["from"]["id"]
            chat_id = msg["chat"]["id"]
            if msg["chat"]["type"] != "private":
                continue  # MVP: shudhu private chat-e
            c = db()
            try:
                if msg.get("text", "").startswith("/"):
                    handle_command(c, user_id, chat_id, msg["text"])
                elif any(k in msg for k in ("photo", "video", "document", "audio")):
                    handle_file(c, user_id, chat_id, msg)
                else:
                    send(chat_id, "File pathao, ba /help likho 🙂")
            finally:
                c.close()


if __name__ == "__main__":
    main()
