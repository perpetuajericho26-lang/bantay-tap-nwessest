"""Telegram for teachers: the school's own Telegram bot sends each teacher the attendance of their
sections. Free, and it works on any phone with Telegram and internet.

Set up once by the admin: in Telegram, talk to @BotFather, send /newbot, and paste the token it
gives into Bantay Tap (Settings > Telegram for teachers). Each teacher then opens their portal,
selects Connect Telegram, and taps Start in the bot. Bantay Tap only talks to Telegram from this
computer (it asks Telegram for new messages every few seconds), so nothing needs to reach in.
"""
import json
import secrets
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta

from . import db

API = "https://api.telegram.org/bot{token}/{method}"
LINK_MINUTES = 30
MAX_ATTEMPTS = 8


class TgError(Exception):
    def __init__(self, message, permanent=False):
        super().__init__(message)
        self.permanent = permanent


def token(conn):
    return (db.get(conn, "tg_token") or "").strip()


def call(tok, method, params=None, timeout=20):
    body = json.dumps(params or {}).encode("utf-8")
    req = urllib.request.Request(API.format(token=tok, method=method), data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            answer = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            answer = json.loads(exc.read().decode("utf-8"))
        except ValueError:
            raise TgError(f"Telegram answered with error {exc.code}.", exc.code in (401, 404))
        desc = answer.get("description") or f"error {exc.code}"
        if exc.code in (401, 404):
            raise TgError("The bot token is wrong. Copy it again from @BotFather.", True)
        if exc.code == 403:
            raise TgError("The teacher blocked or deleted the bot.", True)
        if exc.code == 400:
            raise TgError(f"Telegram refused the message: {desc}", True)
        raise TgError(f"Telegram: {desc}")
    except (urllib.error.URLError, OSError) as exc:
        raise TgError(f"No internet or Telegram is unreachable: {getattr(exc, 'reason', exc)}")
    if not answer.get("ok"):
        raise TgError(f"Telegram: {answer.get('description') or 'unknown error'}")
    return answer.get("result")


def check(conn):
    """Ask Telegram who the bot is, and remember its name. Returns the bot's @username."""
    tok = token(conn)
    if not tok:
        raise TgError("Paste the bot token from @BotFather first.", True)
    me = call(tok, "getMe", timeout=12)
    db.put(conn, "tg_bot", me.get("username") or "")
    db.put(conn, "tg_error", "")
    return me.get("username") or ""


# ---------- linking a teacher's Telegram ----------

def link_code(conn, user_id, now_ts=None):
    """A one-time code for the teacher's link https://t.me/<bot>?start=<code>."""
    code = secrets.token_urlsafe(12).replace("-", "x").replace("_", "y")
    conn.execute("UPDATE users SET tg_code = ?, tg_code_expires = ? WHERE id = ?",
                 (code, (now_ts or time.time()) + LINK_MINUTES * 60, user_id))
    return code


def unlink(conn, user_id):
    conn.execute("UPDATE users SET tg_chat_id = '', tg_name = '', tg_code = '' WHERE id = ?", (user_id,))


# ---------- sending ----------

def queue(conn, chat_id, text, now=None):
    if not chat_id or not text:
        return None
    now = now or datetime.now()
    return conn.execute("INSERT INTO tg_outbox(chat_id, text, created_at) VALUES(?, ?, ?)",
                        (str(chat_id), text[:4000], now.strftime("%Y-%m-%d %H:%M:%S"))).lastrowid


def send_pending(conn, now=None, limit=25):
    tok = token(conn)
    if not tok:
        return 0
    now = now or datetime.now()
    stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    rows = conn.execute("SELECT * FROM tg_outbox WHERE status = 'queued' AND (next_try IS NULL OR next_try <= ?) "
                        "ORDER BY id LIMIT ?", (stamp, limit)).fetchall()
    sent = 0
    for r in rows:
        try:
            call(tok, "sendMessage", {"chat_id": r["chat_id"], "text": r["text"], "disable_web_page_preview": True})
            conn.execute("UPDATE tg_outbox SET status = 'sent', sent_at = ?, error = NULL, attempts = attempts + 1 "
                         "WHERE id = ?", (stamp, r["id"]))
            sent += 1
            db.put(conn, "tg_error", "")
        except TgError as exc:
            attempts = r["attempts"] + 1
            if exc.permanent or attempts >= MAX_ATTEMPTS:
                conn.execute("UPDATE tg_outbox SET status = 'failed', attempts = ?, error = ? WHERE id = ?",
                             (attempts, str(exc)[:200], r["id"]))
            else:
                wait = min(60, 2 ** attempts)
                conn.execute("UPDATE tg_outbox SET attempts = ?, error = ?, next_try = ? WHERE id = ?",
                             (attempts, str(exc)[:200], (now + timedelta(minutes=wait)).strftime("%Y-%m-%d %H:%M:%S"),
                              r["id"]))
            db.put(conn, "tg_error", f"{now:%Y-%m-%d %H:%M} {exc}"[:300])
            if not exc.permanent:
                break                       # no internet: try the rest later
    return sent


# ---------- messages to the bot ----------

HELP = ("This is the attendance bot of {school}.\n"
        "/today - the attendance of your sections right now\n"
        "/stop - stop the messages from this bot\n"
        "To connect, open your Bantay Tap portal and select Connect Telegram.")


def _today_text(conn, user, now):
    from . import reports
    date = now.strftime("%Y-%m-%d")
    allowed = db.user_sections(user)
    lines = []
    tot = {"present": 0, "late": 0, "absent": 0, "excused": 0, "waiting": 0}
    for sec in reports.day(conn, date, None, now):
        if allowed is not None and sec["id"] not in allowed:
            continue
        c = sec["counts"]
        for k in tot:
            tot[k] += c.get(k, 0)
        lines.append(f"{sec['grade']} {sec['name']}: {c['present'] + c['late']} present ({c['late']} late), "
                     f"{c['absent']} absent" + (f", {c['waiting']} not yet in" if c.get("waiting") else ""))
    if not lines:
        return "No section is assigned to your account yet. Ask the admin."
    head = f"Attendance as of {now:%I:%M %p}".replace(" 0", " ")
    if len(lines) > 1:
        lines.append(f"All: {tot['present'] + tot['late']} present ({tot['late']} late), {tot['absent']} absent")
    return head + "\n" + "\n".join(lines)


def handle(conn, update, now=None):
    now = now or datetime.now()
    msg = update.get("message") or {}
    chat = msg.get("chat") or {}
    text = (msg.get("text") or "").strip()
    if not chat.get("id") or chat.get("type") != "private" or not text.startswith("/"):
        return None
    chat_id = str(chat["id"])
    school = db.get(conn, "school_name") or "Bantay Tap"
    cmd, _, arg = text.partition(" ")
    cmd = cmd.split("@")[0].lower()
    arg = arg.strip()
    if cmd == "/start" and arg:
        user = conn.execute("SELECT * FROM users WHERE tg_code = ? AND active = 1", (arg,)).fetchone()
        if user is None or (user["tg_code_expires"] or 0) < now.timestamp():
            return queue(conn, chat_id, "This link has expired. Open your Bantay Tap portal and select "
                                        "Connect Telegram again.", now)
        who = " ".join(x for x in (chat.get("first_name"), chat.get("last_name")) if x) or chat.get("username") or ""
        conn.execute("UPDATE users SET tg_chat_id = '', tg_name = '' WHERE tg_chat_id = ? AND id <> ?", (chat_id, user["id"]))
        conn.execute("UPDATE users SET tg_chat_id = ?, tg_name = ?, tg_code = '', notify_tg = 1 WHERE id = ?",
                     (chat_id, who[:60], user["id"]))
        db.add_log(conn, user["name"], "telegram", "connected Telegram", now)
        return queue(conn, chat_id, f"Connected, {user['name']}. You will get the attendance of your sections "
                                    f"from {school} here: the count after the absent cutoff, and who did not tap out "
                                    f"after dismissal.\n\n/today shows the attendance right now.", now)
    user = conn.execute("SELECT * FROM users WHERE tg_chat_id = ? AND active = 1", (chat_id,)).fetchone()
    if cmd == "/stop":
        if user:
            unlink(conn, user["id"])
            db.add_log(conn, user["name"], "telegram", "disconnected Telegram", now)
        return queue(conn, chat_id, "Stopped. You will not get messages here. Connect again from your portal "
                                    "any time.", now)
    if cmd == "/today" and user:
        return queue(conn, chat_id, _today_text(conn, user, now), now)
    return queue(conn, chat_id, HELP.format(school=school), now)


def poll(conn, now=None):
    """Read new messages sent to the bot (Connect links, /today, /stop)."""
    tok = token(conn)
    if not tok:
        return 0
    offset = int(db.get(conn, "tg_offset") or 0)
    updates = call(tok, "getUpdates", {"offset": offset + 1 if offset else 0, "timeout": 0,
                                       "allowed_updates": ["message"]}, timeout=15) or []
    for u in updates:
        try:
            handle(conn, u, now)
        finally:
            db.put(conn, "tg_offset", str(u.get("update_id", offset)))
    return len(updates)


class Worker(threading.Thread):
    """Talks to Telegram in its own thread, so a slow internet never holds up texts or scans."""

    def __init__(self, db_path, interval=4):
        super().__init__(daemon=True)
        self.db_path, self.interval = db_path, interval
        self.stop_flag = threading.Event()

    def run(self):
        conn = db.connect(self.db_path)
        while not self.stop_flag.is_set():
            wait = self.interval
            try:
                if token(conn):
                    if not db.get(conn, "tg_bot"):
                        check(conn)
                    poll(conn)
                    send_pending(conn)
                else:
                    wait = 30
            except TgError as exc:
                db.put(conn, "tg_error", f"{datetime.now():%Y-%m-%d %H:%M} {exc}"[:300])
                wait = 60 if exc.permanent else 20
            except Exception as exc:  # never stop the program
                db.put(conn, "tg_error", f"{datetime.now():%Y-%m-%d %H:%M} {exc}"[:300])
                wait = 30
            self.stop_flag.wait(wait)
