"""Online copy: send a read-only copy of the attendance to Bantay Tap Online, a small Google Apps
Script in the school's Google account, so teachers and the principal can view it from anywhere,
even when the school computer is off.

What is sent, in separate parts so only changed parts are uploaded:
  meta          school name, sections, when this copy was made
  users         admin and teacher accounts: name, role, sections and an online password hash
  sec:<id>      one section: today's list, each student's last school days, early warning
  sf2:<id>:<m>  the SF2 Excel file of one section for one month (this month, and last month
                during the first 10 days of a month)

The admin copies the script from Accounts > Online copy (it carries this school's upload key),
deploys it as a web app and pastes the web app link back. When there is no internet, nothing
is lost: a part is only marked as sent after Google saved it, so it is sent on the next try.
Nothing is ever downloaded back; changes are made on the school computer.
"""
import base64
import hashlib
import json
import os
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta

from . import db, reports, sf2

CLOUD_ITERATIONS = 10_000      # lighter than the main hash so the Google script can check it quickly
SF2_EVERY = 30 * 60            # seconds between SF2 rebuilds of the current month
INTERVAL = 5 * 60              # seconds between checks for changes
BATCH_BYTES = 3_000_000        # most data in one upload
BATCH_PARTS = 40               # most parts in one upload
URL_RE = re.compile(r"^https://script\.google\.com/(?:a/macros/[A-Za-z0-9.-]+|macros)/s/[A-Za-z0-9_-]{20,}/exec$")


def cloud_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), CLOUD_ITERATIONS).hex()
    return f"c1${salt}${digest}"


def set_cloud_password(conn, user_id, password):
    conn.execute("UPDATE users SET cloud_hash = ? WHERE id = ?", (cloud_hash(password), user_id))


def enabled(conn):
    return bool(db.get(conn, "cloud_url") and db.get(conn, "cloud_token"))


def upload_key(conn):
    """This school's upload key, made once. It is written into the Google script."""
    key = db.get(conn, "cloud_token")
    if not key:
        key = secrets.token_urlsafe(32)
        db.put(conn, "cloud_token", key)
    return key


def script_template_path():
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    if getattr(sys, "_MEIPASS", None):
        base = os.path.join(base, "bantaytap")
    return os.path.join(base, "templates", "google-script.js")


def google_script(conn):
    """The Google Apps Script for this school, with its upload key filled in."""
    with open(script_template_path(), encoding="utf-8") as f:
        text = f.read()
    school = re.sub(r"[\\\r\n]", " ", db.get(conn, "school_name") or "").replace("'", "\\'")
    return text.replace("__UPLOAD_KEY__", upload_key(conn)).replace("__SCHOOL__", school, 1)


# ---------- building the parts ----------

def part_meta(conn, now):
    secs = [{"id": s["id"], "grade": s["grade"], "name": s["name"], "adviser": s["adviser_name"],
             "students": s["students"]} for s in reports.sections(conn)]
    return {"school": db.get(conn, "school_name"), "school_year": db.get(conn, "school_year"),
            "updated": now.strftime("%Y-%m-%d %H:%M"), "today": now.strftime("%Y-%m-%d"),
            "sections": secs, "live_url": db.get(conn, "public_url")}


def part_users(conn):
    out = []
    for u in conn.execute("SELECT * FROM users WHERE role IN ('admin', 'teacher')"):
        out.append({"u": u["username"].lower(), "name": u["name"], "role": u["role"],
                    "sections": sorted(db.user_sections(u) or []), "h": u["cloud_hash"] or "",
                    "active": bool(u["active"]), "must_change": bool(u["must_change"])})
    return out


def part_section(conn, section_id, now):
    today = now.strftime("%Y-%m-%d")
    day = reports.day(conn, today, section_id, now)
    start = (now - timedelta(days=90)).strftime("%Y-%m-%d")
    held = [d for d in reports.school_days(conn, start, today)][-60:]
    students = conn.execute("SELECT * FROM students WHERE section_id = ? AND active = 1 "
                            "ORDER BY last_name, first_name", (section_id,)).fetchall()
    att, exc = {}, set()
    if held:
        for r in conn.execute("SELECT a.student_id, a.date, a.late, a.time_in, a.time_out FROM attendance a "
                              "JOIN students s ON s.id = a.student_id WHERE s.section_id = ? AND a.date BETWEEN ? AND ?",
                              (section_id, held[0], held[-1])):
            att[(r["student_id"], r["date"])] = r
        exc = {(r["student_id"], r["date"]) for r in conn.execute(
            "SELECT e.student_id, e.date FROM excuses e JOIN students s ON s.id = e.student_id "
            "WHERE s.section_id = ? AND e.date BETWEEN ? AND ?", (section_id, held[0], held[-1]))}
    hist = []
    for s in students:
        marks = []
        for d in held:
            if s["enrolled_on"] and d < s["enrolled_on"]:
                marks.append("-")
                continue
            a = att.get((s["id"], d))
            if a is not None:
                marks.append("L" if a["late"] else "P")
            elif d == today:
                marks.append("?")      # today: shown from the day list instead
            else:
                marks.append("E" if (s["id"], d) in exc else "A")
        hist.append({"id": s["id"], "name": f"{s['last_name']}, {s['first_name']}", "no": s["student_no"],
                     "parent": s["parent_name"], "phone": s["parent_phone"], "marks": "".join(marks)})
    risk = reports.risk(conn, section_id, now)
    return {"id": section_id, "today": today, "day": day[0] if day else None,
            "history": {"dates": held, "students": hist}, "risk": risk["students"], "risk_days": risk["days"]}


# ---------- uploading ----------

class CloudError(Exception):
    pass


def _send(conn, items):
    """Send a list of (part, text) to the Google script in one request."""
    body = json.dumps({"key": db.get(conn, "cloud_token"), "parts": [{"p": p, "d": t} for p, t in items]},
                      separators=(",", ":")).encode("utf-8")
    req = urllib.request.Request(db.get(conn, "cloud_url"), data=body, method="POST", headers={
        "Content-Type": "application/json", "User-Agent": "BantayTap-sync"})
    # Google answers a POST with a redirect to the result, which urllib follows as a GET.
    opener = urllib.request.build_opener()
    try:
        with opener.open(req, timeout=120) as resp:
            text = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise CloudError("Google refused the upload. In the script, select Deploy > Manage deployments "
                             "and check that \"Who has access\" is \"Anyone\".")
        if exc.code == 404:
            raise CloudError("Google could not find the script. Check the web app link in Accounts > Online copy.")
        raise CloudError(f"Google answered with error {exc.code}. It will try again in a few minutes.")
    except (urllib.error.URLError, OSError) as exc:
        raise CloudError(f"No internet or Google is unreachable: {getattr(exc, 'reason', exc)}")
    try:
        answer = json.loads(text)
    except ValueError:
        if "accounts.google.com" in text or "ServiceLogin" in text:
            raise CloudError("Google asked for a sign-in. In the script, select Deploy > Manage deployments "
                             "and set \"Who has access\" to \"Anyone\".")
        raise CloudError("The Google script did not answer properly. Copy the script again from "
                         "Accounts > Online copy, paste it, and deploy a new version.")
    if not answer.get("ok"):
        if answer.get("error") == "wrong-key":
            raise CloudError("The Google script has a different upload key. Copy the script again from "
                             "Accounts > Online copy, paste it over the old one, and deploy a new version.")
        raise CloudError(f"The Google script refused the upload: {answer.get('error') or 'unknown reason'}")
    return answer


def _flush(conn, batch, now):
    if batch:
        _send(conn, [(p, t) for p, t, _ in batch])
        for p, _, h in batch:
            _mark(conn, p, h, now)


def _changed(conn, part, payload):
    h = hashlib.sha256(payload if isinstance(payload, bytes) else payload.encode("utf-8")).hexdigest()
    row = conn.execute("SELECT hash FROM cloud_parts WHERE part = ?", (part,)).fetchone()
    return h, row is None or row["hash"] != h


def _mark(conn, part, h, now):
    conn.execute("INSERT INTO cloud_parts(part, hash, uploaded_at) VALUES(?, ?, ?) "
                 "ON CONFLICT(part) DO UPDATE SET hash = excluded.hash, uploaded_at = excluded.uploaded_at",
                 (part, h, now.strftime("%Y-%m-%d %H:%M:%S")))


def sync(conn, now=None, force=False):
    """Upload every part that changed since the last upload. Returns how many were sent."""
    now = now or datetime.now()
    if not enabled(conn):
        return 0
    sent = 0
    parts = [("users", json.dumps(part_users(conn), separators=(",", ":")))]
    secs = [s["id"] for s in reports.sections(conn)]
    for sid in secs:
        parts.append((f"sec:{sid}", json.dumps(part_section(conn, sid, now), separators=(",", ":"))))
    # SF2 files: current month every 30 minutes; last month while it may still be submitted
    months = [now.strftime("%Y-%m")]
    if now.day <= 10:
        months.append((now.replace(day=1) - timedelta(days=1)).strftime("%Y-%m"))
    sf2_due = force or time.time() - float(db.get(conn, "cloud_sf2_at") or 0) >= SF2_EVERY
    meta = part_meta(conn, now)
    meta["sf2_months"] = months
    batch, size = [], 0

    def add(part, text, h):
        nonlocal batch, size, sent
        if batch and (size + len(text) > BATCH_BYTES or len(batch) >= BATCH_PARTS):
            _flush(conn, batch, now)
            batch, size = [], 0
        batch.append((part, text, h))
        size += len(text)
        sent += 1

    try:
        for part, body in parts:
            h, changed = _changed(conn, part, body)
            if changed or force:
                add(part, body, h)
        if sf2_due:
            for sid in secs:
                for m in months:
                    blob, _ = sf2.sf2_xlsx(conn, sid, m, now)
                    part = f"sf2:{sid}:{m}"
                    h, changed = _changed(conn, part, blob)
                    if changed or force:
                        add(part, base64.b64encode(blob).decode("ascii"), h)
        # meta last: it carries the time shown as "Last updated"
        batch.append(("meta", json.dumps(meta, separators=(",", ":")), ""))
        _flush(conn, batch, now)
        if sf2_due:
            db.put(conn, "cloud_sf2_at", str(time.time()))
        db.put(conn, "cloud_last_ok", now.strftime("%Y-%m-%d %H:%M"))
        db.put(conn, "cloud_last_error", "")
    except CloudError as exc:
        db.put(conn, "cloud_last_error", f"{now:%Y-%m-%d %H:%M} {exc}")
        raise
    return sent


class Syncer(threading.Thread):
    def __init__(self, db_path, interval=INTERVAL):
        super().__init__(daemon=True)
        self.db_path, self.interval = db_path, interval
        self.stop_flag = threading.Event()
        self.wake = threading.Event()

    def run(self):
        conn = db.connect(self.db_path)
        self.stop_flag.wait(20)            # let the gate start first
        while not self.stop_flag.is_set():
            try:
                if enabled(conn):
                    sync(conn)
            except Exception:
                pass                       # the error is saved in settings; try again next round
            self.wake.wait(self.interval)
            self.wake.clear()
