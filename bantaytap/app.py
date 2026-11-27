"""Bantay Tap server: the gate screen, the dashboard, library and canteen stations, and their
API, on one school computer."""
import argparse
import csv
import hashlib
import io
import json
import mimetypes
import os
import re
import secrets
import socket
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import codes, cloud, db, jobs, notify, phones, reports, rules, scanner, sf2, sheets, sms, telegram

VERSION = "0.9.1"
mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("text/javascript", ".js")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MONTH_RE = re.compile(r"^\d{4}-\d{2}$")
MAX_BODY = 12 * 1024 * 1024
SESSION_HOURS = 12
REMOTE_SESSION_HOURS = 8
LOCAL = ("127.0.0.1", "::1", "::ffff:127.0.0.1")
# Windows sometimes has odd file types in its registry; set the ones the pages need
for _ext, _type in ((".css", "text/css"), (".svg", "image/svg+xml"), (".webm", "video/webm"), (".mp4", "video/mp4"),
                    (".apk", "application/vnd.android.package-archive")):
    mimetypes.add_type(_type, _ext)
SECRET_KEYS = ("semaphore_apikey", "http_apikey", "cloud_token", "tg_token")
BOOL_KEYS = ("teacher_messages", "feature_pickup", "feature_staff", "feature_library", "feature_canteen",
             "sms_in", "sms_late", "sms_out", "sms_absent", "sms_absent_day", "sms_count", "sms_lunch", "sms_pickup", "sms_warning",
             "scanner_serial")
EDITABLE_SETTINGS = [
    "school_name", "school_address", "school_id", "school_year", "school_head", "emergency_contact",
    "sms_mode", "sms_sender", "sms_fallback", "semaphore_apikey", "sms_late", "sms_absent_day",
    "http_url", "http_method", "http_format", "http_body", "http_headers", "http_apikey",
    "modem_port", "modem_baud",
    "tg_token", "notify_morning", "notify_absent_names", "notify_dismissal", "notify_warning", "sms_noout_teacher", "tpl_noout_teacher", "noout_after", "notify_lunch", "sms_noout", "tpl_noout",
    "sms_gap_min", "sms_gap_max", "sms_daily_limit", "sms_pause_after", "sms_netmatch", "sms_sticky",
    "sms_quiet_start", "sms_quiet_end", "sms_phone_fallback", "sms_phone_fallback_after",
    "scanner_port", "scanner_baud", "staff_late_after", "public_url", "teacher_msg_limit", "cloud_url", "cloud_token", "warn_streak", "warn_rate", "warn_late",
    "tpl_in", "tpl_late", "tpl_out", "tpl_pm_only", "tpl_absent_day", "tpl_early", "tpl_absent", "tpl_count", "tpl_lunch_out",
    "tpl_lunch_in", "tpl_pickup", "tpl_warning",
    "tpl_emergency", "tpl_false_alarm", "tpl_parents_emergency",
] + list(BOOL_KEYS)
STATUSES = ("enrolled", "dropped", "transferred_out", "graduated")


def base_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def default_data_dir():
    """The data folder beside the program, or, when that folder cannot be written to (the
    program was installed under Program Files), C:\\ProgramData\\BantayTap."""
    here = os.path.join(base_dir(), "data")
    roots = [os.environ.get(k, "") for k in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432")]
    installed = any(r and os.path.normcase(base_dir()).startswith(os.path.normcase(r)) for r in roots)
    try:
        if installed:
            raise OSError("installed under Program Files")
        os.makedirs(here, exist_ok=True)
        probe = os.path.join(here, ".write-test")
        with open(probe, "w") as f:
            f.write("ok")
        os.remove(probe)
        return here
    except OSError:
        root = os.environ.get("PROGRAMDATA") or os.path.expanduser("~")
        return os.path.join(root, "BantayTap")


def web_dir():
    if getattr(sys, "frozen", False):
        return os.path.join(getattr(sys, "_MEIPASS", base_dir()), "bantaytap", "web")
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")


class State:
    db_path = ""
    backup_dir = ""
    data_dir = ""
    server = None
    serial = None
    stop_key = ""
    fails = {}         # ip -> (count, locked_until)
    lock = threading.Lock()
    local = threading.local()


def conn():
    c = getattr(State.local, "conn", None)
    if c is None:
        c = db.connect(State.db_path)
        State.local.conn = c
    return c


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


def need(cond, message, status=400):
    if not cond:
        raise ApiError(status, message)


def is_setup(c):
    """Set up once there is an active admin account."""
    return c.execute("SELECT 1 FROM users WHERE role = 'admin' AND active = 1").fetchone() is not None


# ---------- sign-in, gate PINs and sessions ----------

def check_lock(ip):
    count, until = State.fails.get(ip, (0, 0))
    need(time.time() >= until, "Too many wrong tries. Wait one minute and try again.", 429)


def note_fail(ip, limit=5):
    with State.lock:
        count, _ = State.fails.get(ip, (0, 0))
        count += 1
        State.fails[ip] = (0, time.time() + 60) if count >= limit else (count, 0)


def gate_pin_user(c, ip, pin):
    """The guard or admin account whose personal gate PIN this is. Returns their name for the log."""
    key = ip + "|gate"
    check_lock(key)
    pin = str(pin or "")
    if pin:
        for u in c.execute("SELECT * FROM users WHERE active = 1 AND gate_pin <> '' AND role IN ('guard', 'admin')"):
            if db.check_pin(pin, u["gate_pin"]):
                State.fails.pop(key, None)
                return u["name"]
    note_fail(key)
    raise ApiError(403, "Wrong gate PIN.")


def gate_pin_taken(c, pin, skip_id=0):
    for u in c.execute("SELECT id, gate_pin FROM users WHERE gate_pin <> '' AND id <> ?", (skip_id,)):
        if db.check_pin(pin, u["gate_pin"]):
            return True
    return False


def clean_gate_pin(value):
    pin = str(value or "").strip()
    need(pin.isdigit() and 4 <= len(pin) <= 8, "The gate PIN must be 4 to 8 digits.")
    return pin


def _token_hash(token):
    return hashlib.sha256((token or "").encode()).hexdigest()


def new_session(c, role, user_id=0, name="", remote=False):
    """Sessions are kept in the database, so restarting Bantay Tap does not sign everyone out."""
    token = secrets.token_urlsafe(32)
    hours = REMOTE_SESSION_HOURS if remote else SESSION_HOURS
    c.execute("DELETE FROM sessions WHERE expires < ?", (time.time(),))
    c.execute("INSERT INTO sessions(token_hash, user_id, role, name, expires, remote) VALUES(?, ?, ?, ?, ?, ?)",
              (_token_hash(token), user_id, role, name or role, time.time() + hours * 3600, 1 if remote else 0))
    return token


def get_session(c, token):
    """{'role', 'user_id', 'name', 'sections'} or None. sections None means every section."""
    if not token:
        return None
    row = c.execute("SELECT * FROM sessions WHERE token_hash = ?", (_token_hash(token),)).fetchone()
    if row is None:
        return None
    if row["expires"] < time.time():
        c.execute("DELETE FROM sessions WHERE token_hash = ?", (row["token_hash"],))
        return None
    sess = {"role": row["role"], "user_id": row["user_id"], "name": row["name"], "sections": None,
            "must_change": False}
    if row["user_id"]:
        user = c.execute("SELECT * FROM users WHERE id = ?", (row["user_id"],)).fetchone()
        if user is None or not user["active"]:
            c.execute("DELETE FROM sessions WHERE token_hash = ?", (row["token_hash"],))
            return None
        sess.update(role=user["role"], name=user["name"], sections=db.user_sections(user),
                    must_change=bool(user["must_change"]))
    return sess


def end_sessions(c, user_id):
    c.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))


def account_login(c, ip, username, password):
    key = f"{ip}|{(username or '').lower()}"
    ukey = "user|" + (username or "").lower()
    check_lock(key)
    check_lock(ip + "|*")
    check_lock(ukey)
    user = c.execute("SELECT * FROM users WHERE username = ?", (str(username or "").strip(),)).fetchone()
    if user is None or not user["active"] or not db.check_password(str(password or ""), user["pw_hash"]):
        note_fail(key)
        note_fail(ip + "|*", limit=15)
        note_fail(ukey, limit=20)       # also stops guessing one account from many addresses
        raise ApiError(403, "Wrong username or password.")
    State.fails.pop(key, None)
    State.fails.pop(ukey, None)
    if not user["cloud_hash"]:
        cloud.set_cloud_password(c, user["id"], str(password))
    c.execute("UPDATE users SET last_login = ? WHERE id = ?", (datetime.now().strftime("%Y-%m-%d %H:%M"), user["id"]))
    return user


# ---------- input checks ----------

def clean_time(value, label):
    value = str(value or "").strip()
    need(TIME_RE.match(value), f"{label} must be a time like 07:30.")
    return value


def clean_date(value, label, required=False):
    value = str(value or "").strip()
    if not value and not required:
        return ""
    need(DATE_RE.match(value), f"{label} must be a date like 2026-06-08.")
    return value


def clean_text(value, label, required=True, limit=120):
    value = str(value or "").strip()
    need(value or not required, f"{label} is required.")
    need(len(value) <= limit, f"{label} is too long.")
    return value


def clean_phone(value, label):
    value = str(value or "").strip()
    if not value:
        return ""
    number = sms.normalize_phone(value)
    need(number, f"{label} is not a valid mobile number. Use a number like 09171234567.")
    return number


def clean_sex(value):
    v = str(value or "").strip().upper()
    if v in ("L", "LALAKI", "BOY", "B0Y") or v.startswith("M"):
        return "M"
    if v in ("B", "BABAE", "GIRL") or v.startswith("F"):
        return "F"
    return ""


def clean_code(c, value, label, skip):
    code = rules.clean_code(value)
    need(code, f"{label} is required.")
    owner = db.code_owner(c, code, skip)
    need(owner is None, f"The ID code {code} is already used by another {owner[0] if owner else ''} record.")
    return code


USERNAME_RE = re.compile(r"^[A-Za-z0-9._@-]{3,40}$")


def check_new_password(value, username=""):
    pw = str(value or "")
    need(len(pw) >= 8, "The password must be at least 8 characters.")
    need(len(pw) <= 100, "The password is too long.")
    need(pw.lower() != (username or "").lower(), "The password cannot be the same as the username.")
    need(not pw.isdigit() or len(pw) >= 10, "A password of only numbers must be at least 10 digits.")
    return pw


def temp_password():
    words = "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz") for _ in range(4))
    return words + "-" + "".join(secrets.choice("23456789") for _ in range(4))


def int_or(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def section_list(value):
    return [int(x) for x in str(value or "").split(",") if x.strip().isdigit()]


# ---------- helpers used by several routes ----------

def parent_phones(c, section_id=None):
    sql = "SELECT DISTINCT parent_phone FROM students WHERE active = 1 AND parent_phone <> ''"
    args = ()
    if section_id:
        sql += " AND section_id = ?"
        args = (int(section_id),)
    return [r["parent_phone"] for r in c.execute(sql, args)]


def gate_state(c, now=None):
    now = now or datetime.now()
    date = now.strftime("%Y-%m-%d")
    total = c.execute("SELECT COUNT(*) FROM students WHERE active = 1").fetchone()[0]
    ins = c.execute("SELECT COUNT(*) FROM attendance WHERE date = ?", (date,)).fetchone()[0]
    outs = c.execute("SELECT COUNT(*) FROM attendance WHERE date = ? AND time_out IS NOT NULL",
                     (date,)).fetchone()[0]
    lunch = c.execute("SELECT COUNT(*) FROM attendance WHERE date = ? AND lunch_out IS NOT NULL "
                      "AND lunch_in IS NULL AND time_out IS NULL", (date,)).fetchone()[0]
    staff_in = c.execute("SELECT COUNT(*) FROM staff_attendance WHERE date = ? AND time_out IS NULL",
                         (date,)).fetchone()[0]
    events = []
    for r in c.execute(
            "SELECT a.time_in, a.time_out, a.late, a.lunch_out, a.lunch_in, a.out_method, a.picked_up_by, "
            "s.first_name, s.last_name, sec.grade, sec.name AS section_name FROM attendance a "
            "JOIN students s ON s.id = a.student_id JOIN sections sec ON sec.id = s.section_id WHERE a.date = ?",
            (date,)):
        who = f"{r['first_name']} {r['last_name']}"
        events.append({"time": r["time_in"], "name": who, "what": "Late in" if r["late"] else "In", "k": "in"})
        if r["lunch_out"]:
            events.append({"time": r["lunch_out"], "name": who, "what": "Lunch out", "k": "lunch"})
        if r["lunch_in"]:
            events.append({"time": r["lunch_in"], "name": who, "what": "Back", "k": "in"})
        if r["time_out"]:
            what = {"early": "Early out", "pickup": "Picked up"}.get(r["out_method"], "Out")
            events.append({"time": r["time_out"], "name": who, "what": what, "k": "out"})
    for r in c.execute("SELECT a.time_in, a.time_out, p.first_name, p.last_name FROM staff_attendance a "
                       "JOIN staff p ON p.id = a.staff_id WHERE a.date = ?", (date,)):
        who = f"{r['first_name']} {r['last_name']}"
        events.append({"time": r["time_in"], "name": who, "what": "Staff in", "k": "staff"})
        if r["time_out"]:
            events.append({"time": r["time_out"], "name": who, "what": "Staff out", "k": "staff"})
    events.sort(key=lambda e: e["time"], reverse=True)
    for e in events:
        e["time"] = rules.nice_time(e["time"])
    return {"school": db.get(c, "school_name"), "total": total, "in_today": ins, "out_today": outs,
            "inside": ins - outs - lunch, "lunch": lunch, "staff_in": staff_in, "recent": events[:9],
            "emergency": bool(db.get(c, "emergency_active")),
            "sms_mode": db.get(c, "sms_mode"), "sms_error": db.get(c, "sms_last_error"),
            "serial": db.get(c, "scanner_serial") == "1", "features": db.features(c),
            "serial_status": State.serial.status if State.serial else "off",
            "events_after": scanner.Events.last_id}


def search_students(c, q, limit=10):
    q = (q or "").strip()
    if not q:
        return []
    like = f"%{q}%"
    date = datetime.now().strftime("%Y-%m-%d")
    rows = c.execute(
        "SELECT s.id, s.student_no, s.first_name, s.last_name, sec.grade, sec.name AS section_name, "
        "a.time_in, a.time_out FROM students s JOIN sections sec ON sec.id = s.section_id "
        "LEFT JOIN attendance a ON a.student_id = s.id AND a.date = ? "
        "WHERE s.active = 1 AND (s.last_name LIKE ? OR s.first_name LIKE ? OR s.student_no LIKE ? "
        "OR (s.first_name || ' ' || s.last_name) LIKE ?) ORDER BY s.last_name, s.first_name LIMIT ?",
        (date, like, like, like, like, limit)).fetchall()
    return [{"id": r["id"], "student_no": r["student_no"], "name": f"{r['first_name']} {r['last_name']}",
             "section": f"{r['grade']} {r['section_name']}",
             "state": "out" if r["time_out"] else ("in" if r["time_in"] else "none")} for r in rows]


def read_csv(text, required):
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    need(reader.fieldnames, "The file is empty.")
    fields = {f.strip().lower().replace(" ", "_"): f for f in reader.fieldnames if f}
    for col in required:
        need(col in fields, f"Missing column: {col}")
    for n, raw in enumerate(reader, start=2):
        row = {k: (raw.get(orig) or "").strip() for k, orig in fields.items()}
        if any(row.values()):
            yield n, row


def list_rows(d, kind, c=None):
    """The rows of an uploaded list: an Excel (.xlsx) or CSV file, with flexible column names."""
    import base64
    if d.get("file"):
        try:
            data = base64.b64decode(str(d.get("file")).split(",")[-1])
        except ValueError:
            raise ApiError(400, "The file could not be read.")
        name = str(d.get("name") or "list.xlsx")
    else:
        data, name = str(d.get("csv") or "").encode("utf-8"), "list.csv"
    need(data, "The file is empty.")
    grade = section = ""
    if kind == "students" and c is not None and int_or(d.get("section_id")):
        sec = c.execute("SELECT grade, name FROM sections WHERE id = ?", (int_or(d.get("section_id")),)).fetchone()
        need(sec is not None, "That section was not found.")
        grade, section = sec["grade"], sec["name"]
    try:
        return sheets.rows_for_import(name, data, kind, grade, section)
    except sheets.SheetError as exc:
        raise ApiError(400, str(exc))


def import_students(c, rows):
    """Rows from list_rows. Required: student_no, last_name, first_name, grade, section.
    Optional: code, middle_name, sex, parent_name, parent_phone, enrolled_on.
    Existing student numbers are updated."""
    required = ("student_no", "last_name", "first_name", "grade", "section")
    if isinstance(rows, str):                                # CSV text (older callers and tests)
        rows, _ = sheets.rows_for_import("list.csv", rows.encode("utf-8"), "students")
    profile_id = c.execute("SELECT id FROM profiles ORDER BY id LIMIT 1").fetchone()["id"]
    added = updated = 0
    errors = []
    c.execute("BEGIN")
    try:
        for n, row in rows:
            try:
                for col in required:
                    need(row.get(col), f"{col} is blank")
                phone = row.get("parent_phone", "")
                number = sms.normalize_phone(phone) if phone else ""
                need(not phone or number, "parent_phone is not a valid mobile number")
                enrolled = row.get("enrolled_on", "")
                need(not enrolled or DATE_RE.match(enrolled), "enrolled_on must look like 2026-06-08")
                existing = c.execute("SELECT id FROM students WHERE student_no = ?",
                                     (row["student_no"],)).fetchone()
                code = rules.clean_code(row.get("code") or row["student_no"])
                owner = db.code_owner(c, code, ("student", existing["id"]) if existing else None)
                need(owner is None, f"code {code} already belongs to another record")
                sec = c.execute("SELECT id FROM sections WHERE grade = ? AND name = ?",
                                (row["grade"], row["section"])).fetchone()
                if sec is None:
                    sec_id = c.execute("INSERT INTO sections(grade, name, profile_id) VALUES(?, ?, ?)",
                                       (row["grade"], row["section"], profile_id)).lastrowid
                else:
                    sec_id = sec["id"]
                values = (code, row["last_name"], row["first_name"], row.get("middle_name", ""),
                          clean_sex(row.get("sex")), sec_id, row.get("parent_name", ""), number, enrolled)
                if existing:
                    c.execute("UPDATE students SET code = ?, last_name = ?, first_name = ?, middle_name = ?, "
                              "sex = ?, section_id = ?, parent_name = ?, parent_phone = ?, enrolled_on = ? "
                              "WHERE id = ?", values + (existing["id"],))
                    updated += 1
                else:
                    c.execute("INSERT INTO students(code, last_name, first_name, middle_name, sex, section_id, "
                              "parent_name, parent_phone, enrolled_on, student_no) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                              values + (row["student_no"],))
                    added += 1
            except ApiError as exc:
                errors.append(f"Row {n}: {exc.message}")
        c.execute("COMMIT")
    except Exception:
        c.execute("ROLLBACK")
        raise
    return {"added": added, "updated": updated, "errors": errors[:50]}


def import_staff(c, rows):
    """Rows from list_rows. Required: staff_no, last_name, first_name. Optional: code, position, phone."""
    required = ("staff_no", "last_name", "first_name")
    if isinstance(rows, str):
        rows, _ = sheets.rows_for_import("list.csv", rows.encode("utf-8"), "staff")
    added = updated = 0
    errors = []
    c.execute("BEGIN")
    try:
        for n, row in rows:
            try:
                for col in required:
                    need(row.get(col), f"{col} is blank")
                existing = c.execute("SELECT id FROM staff WHERE staff_no = ?", (row["staff_no"],)).fetchone()
                code = rules.clean_code(row.get("code") or row["staff_no"])
                owner = db.code_owner(c, code, ("staff", existing["id"]) if existing else None)
                need(owner is None, f"code {code} already belongs to another record")
                phone = row.get("phone", "")
                number = sms.normalize_phone(phone) if phone else ""
                need(not phone or number, "phone is not a valid mobile number")
                values = (code, row["last_name"], row["first_name"], row.get("position", ""), number)
                if existing:
                    c.execute("UPDATE staff SET code = ?, last_name = ?, first_name = ?, position = ?, phone = ? "
                              "WHERE id = ?", values + (existing["id"],))
                    updated += 1
                else:
                    c.execute("INSERT INTO staff(code, last_name, first_name, position, phone, staff_no) "
                              "VALUES(?, ?, ?, ?, ?, ?)", values + (row["staff_no"],))
                    added += 1
            except ApiError as exc:
                errors.append(f"Row {n}: {exc.message}")
        c.execute("COMMIT")
    except Exception:
        c.execute("ROLLBACK")
        raise
    return {"added": added, "updated": updated, "errors": errors[:50]}


def new_card_code(c, prefix):
    while True:
        code = prefix + "".join(secrets.choice("0123456789") for _ in range(8))
        if db.code_owner(c, code) is None:
            return code


def promote(c, actor, moves, retain, school_year, exceptions=None):
    """Year-end move: every student in each source section goes to its target section, or is
    marked graduated. Students listed in `retain` stay where they are. `exceptions` are learners
    who don't follow their section: {"id": student, "to_section_id": section} sends one learner to
    another section (a repeater put in a different section, or a learner moved to another
    section), and no to_section_id keeps them where they are. All sections are read before
    anything moves, so Grade 7 -> 8 and Grade 8 -> 9 can run in the same step."""
    now = datetime.now()
    retain = {int(x) for x in retain or [] if int_or(x)}
    single = {}
    for e in exceptions or []:
        sid = int_or(e.get("id"))
        need(sid and c.execute("SELECT 1 FROM students WHERE id = ?", (sid,)).fetchone(), "A learner was not found.")
        to = int_or(e.get("to_section_id"))
        if to:
            need(c.execute("SELECT 1 FROM sections WHERE id = ?", (to,)).fetchone(),
                 "The section chosen for a learner was not found.")
            single[sid] = to
        retain.add(sid)
    target = jobs.backup(c, State.db_path, State.backup_dir, now) if State.db_path else ""
    plan = []
    for m in moves:
        sid = int_or(m.get("section_id"))
        action = m.get("action")
        need(action in ("move", "graduate", "stay"), "Choose what happens to each section.")
        need(c.execute("SELECT 1 FROM sections WHERE id = ?", (sid,)).fetchone(), "A section was not found.")
        if action == "stay":
            continue
        students = [r["id"] for r in c.execute(
            "SELECT id FROM students WHERE section_id = ? AND active = 1", (sid,)) if r["id"] not in retain]
        plan.append((sid, action, m, students))
    moved = graduated = 0
    c.execute("BEGIN")
    try:
        first_new = c.execute("SELECT COALESCE(MAX(id), 0) FROM section_history").fetchone()[0]
        profile_id = c.execute("SELECT id FROM profiles ORDER BY id LIMIT 1").fetchone()["id"]
        for sid, action, m, students in plan:
            if action == "graduate":
                for st in students:
                    c.execute("UPDATE students SET status = 'graduated', status_date = ?, active = 0 WHERE id = ?",
                              (now.strftime("%Y-%m-%d"), st))
                graduated += len(students)
                continue
            to = int_or(m.get("to_section_id"))
            if not to:
                grade = clean_text(m.get("new_grade"), "New grade level", limit=40)
                name = clean_text(m.get("new_name"), "New section name", limit=40)
                row = c.execute("SELECT id FROM sections WHERE grade = ? AND name = ?", (grade, name)).fetchone()
                to = row["id"] if row else c.execute(
                    "INSERT INTO sections(grade, name, profile_id) VALUES(?, ?, ?)", (grade, name, profile_id)).lastrowid
            need(c.execute("SELECT 1 FROM sections WHERE id = ?", (to,)).fetchone(), "A target section was not found.")
            for st in students:
                c.execute("UPDATE students SET section_id = ? WHERE id = ?", (to, st))
            moved += len(students)
        for sid, to in single.items():
            c.execute("UPDATE students SET section_id = ? WHERE id = ?", (to, sid))
        # the section history: a year-end move is not a transfer, and today (the last day of classes,
        # maybe) still belongs to the old section, so the new sections start tomorrow
        day = c.execute("SELECT date('now', 'localtime')").fetchone()[0]
        nxt = c.execute("SELECT date('now', 'localtime', '+1 day')").fetchone()[0]
        c.execute("UPDATE section_history SET end_date = ? WHERE end_date = ? AND id <= ? AND student_id IN "
                  "(SELECT student_id FROM section_history WHERE id > ?)", (nxt, day, first_new, first_new))
        c.execute("UPDATE section_history SET kind = 'move', start_date = ? WHERE id > ?", (nxt, first_new))
        if school_year:
            db.put(c, "school_year", clean_text(school_year, "School year", limit=20))
        db.add_log(c, actor, "year_end_move", f"{moved} moved, {graduated} graduated, "
                   f"{len(retain) - len(single)} stayed, {len(single)} moved one by one", now)
        c.execute("COMMIT")
    except Exception:
        c.execute("ROLLBACK")
        raise
    return {"ok": True, "moved": moved, "graduated": graduated, "retained": len(retain) - len(single),
            "transferred": len(single), "backup": target}


def trigger_emergency(c, actor, notify_parents):
    now = datetime.now()
    contacts = c.execute("SELECT * FROM contacts").fetchall()
    body = sms.render(c, "tpl_emergency")
    sent = sum(1 for k in contacts if sms.queue(c, k["phone"], body, "emergency", 0, now))
    parents = 0
    if notify_parents:
        pbody = sms.render(c, "tpl_parents_emergency")
        parents = sum(1 for p in parent_phones(c) if sms.queue(c, p, pbody, "emergency", 1, now))
    db.put(c, "emergency_active", now.strftime("%Y-%m-%d %H:%M:%S"))
    db.put(c, "emergency_parents", "1" if notify_parents else "")
    db.add_log(c, actor, "emergency_alert", f"{sent} responders, {parents} parents", now)
    return {"ok": True, "responders": sent, "parents": parents}


def cancel_emergency(c, actor):
    now = datetime.now()
    need(db.get(c, "emergency_active"), "There is no active alert.")
    body = sms.render(c, "tpl_false_alarm")
    sent = sum(1 for k in c.execute("SELECT * FROM contacts").fetchall()
               if sms.queue(c, k["phone"], body, "emergency", 0, now))
    if db.get(c, "emergency_parents"):
        for p in parent_phones(c):
            sms.queue(c, p, body, "emergency", 1, now)
    db.put(c, "emergency_active", "")
    db.put(c, "emergency_parents", "")
    db.add_log(c, actor, "emergency_cancel", f"{sent} responders told", now)
    return {"ok": True, "responders": sent}


def mask(value):
    return ("\u2022" * 8 + value[-4:]) if value else ""


def cards(c, kind, ids):
    """Data for printable ID and pickup cards."""
    out = []
    school = db.get(c, "school_name")
    marks = ",".join("?" * len(ids)) or "NULL"
    if kind == "guardian":
        for g in c.execute(f"SELECT * FROM guardians WHERE id IN ({marks}) ORDER BY name", ids):
            kids = [f"{r['first_name']} {r['last_name']} ({r['grade']} {r['sec']})" for r in c.execute(
                "SELECT s.first_name, s.last_name, sec.grade, sec.name AS sec FROM guardian_students gs "
                "JOIN students s ON s.id = gs.student_id JOIN sections sec ON sec.id = s.section_id "
                "WHERE gs.guardian_id = ? AND s.active = 1 ORDER BY s.last_name", (g["id"],))]
            out.append({"title": "AUTHORIZED PICKUP", "name": g["name"], "line": g["relation"],
                        "extra": kids, "code": g["code"]})
    elif kind == "staff":
        for p in c.execute(f"SELECT * FROM staff WHERE id IN ({marks}) ORDER BY last_name", ids):
            out.append({"title": "STAFF", "name": f"{p['first_name']} {p['last_name']}", "line": p["position"],
                        "extra": [f"No. {p['staff_no']}"], "code": p["code"]})
    else:
        for s in c.execute(f"SELECT s.*, sec.grade, sec.name AS sec FROM students s JOIN sections sec "
                           f"ON sec.id = s.section_id WHERE s.id IN ({marks}) ORDER BY s.last_name", ids):
            out.append({"title": "STUDENT", "name": f"{s['first_name']} {s['last_name']}",
                        "line": f"{s['grade']} {s['sec']}", "extra": [f"LRN/No. {s['student_no']}"],
                        "code": s["code"], "contact": s["parent_phone"]})
    return {"school": school, "cards": out}


def handle_serial_code(c, code, port):
    """A code from a COM-port scanner: same rules as a typed scan at the gate."""
    result = rules.scan(c, code, actor="gate")
    result["source"] = port
    scanner.Events.add(result)


# ---------- HTTP ----------

class Handler(BaseHTTPRequestHandler):
    server_version = "BantayTap/" + VERSION

    def log_message(self, *args):
        pass

    def finish(self):
        """Close this request thread's database connection when the request ends."""
        try:
            super().finish()
        finally:
            c = getattr(State.local, "conn", None)
            if c is not None:
                c.close()
                State.local.conn = None

    @property
    def remote(self):
        """True for requests that came in through Cloudflare Tunnel (or another proxy) from the
        internet. cloudflared connects from this same computer, so without this check every
        internet visitor would look like the gate computer."""
        return bool(self.headers.get("CF-Connecting-IP") or self.headers.get("X-Forwarded-For")
                    or self.headers.get("Cf-Ray"))

    @property
    def ip(self):
        fwd = self.headers.get("CF-Connecting-IP") or (self.headers.get("X-Forwarded-For") or "").split(",")[0]
        return fwd.strip() or self.client_address[0]

    @property
    def local(self):
        return self.client_address[0] in LOCAL and not self.remote

    @property
    def gate_device(self):
        """A tablet or second computer on the school network that was signed in as a gate."""
        if not hasattr(self, "_gate_device"):
            self._gate_device = None
            token = ""
            for part in (self.headers.get("Cookie") or "").split(";"):
                name, _, value = part.strip().partition("=")
                if name == "btg":
                    token = value
            if token and not self.remote:
                c = conn()
                row = c.execute("SELECT * FROM gate_devices WHERE token_hash = ? AND active = 1",
                                (_token_hash(token),)).fetchone()
                if row is not None:
                    if time.time() - (row["last_seen"] or 0) > 30:
                        c.execute("UPDATE gate_devices SET last_seen = ?, ip = ? WHERE id = ?",
                                  (time.time(), self.ip, row["id"]))
                    self._gate_device = row
        return self._gate_device

    @property
    def gate_ok(self):
        return self.local or self.gate_device is not None

    @property
    def https(self):
        return (self.headers.get("X-Forwarded-Proto") or "").lower() == "https" or bool(self.headers.get("Cf-Ray"))

    def cookie(self, value, max_age=None):
        parts = [f"bt={value}", "Path=/", "HttpOnly", "SameSite=Strict"]
        if self.https:
            parts.append("Secure")
        if max_age is not None:
            parts.append(f"Max-Age={max_age}")
        return {"Set-Cookie": "; ".join(parts)}

    def cookie_token(self):
        for part in (self.headers.get("Cookie") or "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == "bt":
                return value
        return ""

    def session(self):
        if not hasattr(self, "_session"):
            self._session = get_session(conn(), self.cookie_token())
        return self._session

    def role(self):
        s = self.session()
        return s["role"] if s else None

    def require(self, *roles):
        s = self.session()
        need(s is not None, "Please sign in.", 401)
        need(s["role"] in roles, "You are not allowed to do this.", 403)
        return s["role"]

    @property
    def actor(self):
        s = self.session()
        return (s["name"] if s and s["user_id"] else (s["role"] if s else "")) or ""

    def scope(self):
        """Section ids this person may see, or None for every section."""
        s = self.session()
        return s["sections"] if s else set()

    def check_section(self, section_id):
        sc = self.scope()
        need(sc is None or int_or(section_id) in sc, "That section is not assigned to you.", 403)

    def check_student(self, c, student_id):
        s = rules.student_by_id(c, int_or(student_id))
        need(s, "Student not found.")
        self.check_section(s["section_id"])
        return s

    def send_json(self, data, status=200, headers=None):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def send_download(self, body, filename, ctype):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_csv(self, text, filename):
        self.send_download(("\ufeff" + text).encode("utf-8"), filename, "text/csv; charset=utf-8")

    def send_file(self, name):
        root = os.path.realpath(web_dir())
        path = os.path.realpath(os.path.join(root, name))
        if not path.startswith(root + os.sep) or not os.path.isfile(path):
            self.send_error(404)
            return
        with open(path, "rb") as f:
            body = f.read()
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype == "application/javascript":
            ctype += "; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def redirect(self, where):
        self.send_response(302)
        self.send_header("Location", where)
        self.end_headers()

    def read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        need(length <= MAX_BODY, "The upload is too large.", 413)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except ValueError:
            raise ApiError(400, "The request could not be read.")
        need(isinstance(data, dict), "The request could not be read.")
        return data

    def do_GET(self):
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        try:
            if url.path.startswith("/api/"):
                self.api_get(url.path, q)
            elif url.path == "/":
                c = conn()
                if not is_setup(c):
                    self.redirect("/setup")
                else:
                    self.redirect("/gate" if self.local else "/app")
            elif url.path in ("/gate", "/setup", "/station") and self.remote:
                self.redirect("/app")   # from the internet only the dashboard is offered
            elif url.path in ("/gate", "/app", "/setup", "/station", "/print"):
                self.send_file(url.path[1:] + ".html")
            elif url.path == "/manifest.webmanifest":
                self.send_file("manifest.webmanifest")
            elif url.path == "/sw.js":
                self.send_file("sw.js")
            elif url.path == "/favicon.ico":
                self.send_file("img/favicon.png")
            elif url.path.startswith("/static/"):
                self.send_file(url.path[len("/static/"):])
            else:
                self.send_error(404)
        except ApiError as exc:
            self.send_json({"error": exc.message}, exc.status)
        except Exception as exc:
            self.send_json({"error": "Something went wrong: " + str(exc)}, 500)

    def do_POST(self):
        url = urlparse(self.path)
        try:
            need(url.path.startswith("/api/"), "Not found.", 404)
            origin = self.headers.get("Origin")
            if origin:
                need(urlparse(origin).netloc == self.headers.get("Host"), "Request refused.", 403)
            self.api_post(url.path, self.read_json())
        except ApiError as exc:
            self.send_json({"error": exc.message}, exc.status)
        except Exception as exc:
            self.send_json({"error": "Something went wrong: " + str(exc)}, 500)

    # ----- GET routes -----

    def api_get(self, path, q):
        c = conn()
        if path == "/api/status":
            return self.send_json({"setup": is_setup(c), "school": db.get(c, "school_name"),
                                   "local": self.local, "remote": self.remote, "role": self.role(), "version": VERSION,
                                   "features": db.features(c) if is_setup(c) else {}})
        need(is_setup(c), "Set up the system first.", 409)

        if path.startswith("/api/gate/"):
            need(self.gate_ok, "GATE_SIGNIN: This device is not set up as a gate yet.", 403)
            if path == "/api/gate/state":
                dev = self.gate_device
                return self.send_json(dict(gate_state(c), server_ms=int(time.time() * 1000),
                                           device=dev["name"] if dev else "This computer"))
            if path == "/api/gate/search":
                return self.send_json({"students": search_students(c, q.get("q"))})
            if path == "/api/gate/events":
                items, last = scanner.Events.after(int_or(q.get("after")))
                return self.send_json({"events": items, "last": last})
            raise ApiError(404, "Not found.")

        today = datetime.now().strftime("%Y-%m-%d")
        if path == "/api/station/state":
            self.require("station", "admin")
            station = q.get("station")
            need(station in rules.STATIONS, "Unknown station.")
            need(db.feature(c, station), f"The {station} station is turned off in Settings > Features.", 409)
            return self.send_json(reports.station_day(c, station, today))

        if path == "/api/me":
            s = self.session()
            need(s, "Please sign in.", 401)
            out = {"role": s["role"], "name": s["name"], "account": bool(s["user_id"]),
                   "must_change": s["must_change"], "remote": self.remote,
                   "sections": None if s["sections"] is None else sorted(s["sections"])}
            if s["user_id"]:
                u = c.execute("SELECT * FROM users WHERE id = ?", (s["user_id"],)).fetchone()
                adv = db.user_advisory(u) if u is not None else None
                out["advisory"] = None if adv is None or s["sections"] is None else sorted(adv & set(s["sections"]))
                out["unread"] = c.execute("SELECT COUNT(*) FROM notifications WHERE user_id = ? AND read_at IS NULL",
                                          (s["user_id"],)).fetchone()[0]
                out["telegram"] = {"school": bool(telegram.token(c)), "bot": db.get(c, "tg_bot"),
                                   "connected": bool(u["tg_chat_id"]), "name": u["tg_name"], "on": bool(u["notify_tg"])}
            return self.send_json(out)
        if path == "/api/notifications":
            s = self.session()
            need(s and s["user_id"], "Please sign in with your account.", 401)
            rows = [dict(r) for r in c.execute("SELECT id, created_at, kind, title, body, read_at FROM notifications "
                                               "WHERE user_id = ? ORDER BY id DESC LIMIT 100", (s["user_id"],))]
            return self.send_json({"items": rows, "unread": sum(1 for r in rows if not r["read_at"])})
        role = self.require("admin", "teacher")
        need(not self.session()["must_change"], "Change your password first.", 403)
        scope = self.scope()
        if path == "/api/day":
            date = q.get("date") or today
            need(DATE_RE.match(date), "Bad date.")
            if q.get("section"):
                self.check_section(q["section"])
            sections = [s for s in reports.day(c, date, q.get("section"))
                        if scope is None or s["id"] in scope]
            sess = self.session()
            me = c.execute("SELECT * FROM users WHERE id = ?", (sess["user_id"],)).fetchone() \
                if sess and sess["user_id"] else None
            if me is not None and scope is not None:
                adv = db.user_advisory(me) or set()
                for s in sections:
                    s["my_role"] = "adviser" if s["id"] in adv else "subject"
            return self.send_json({"date": date, "today": today,
                                   "holiday": reports.holidays(c, date, date).get(date), "sections": sections})
        if path == "/api/sections":
            secs = [dict(r) for r in reports.sections(c) if scope is None or r["id"] in scope]
            return self.send_json({"sections": secs,
                                   "profiles": [dict(r) for r in c.execute("SELECT * FROM profiles ORDER BY name")],
                                   "school_year": db.get(c, "school_year")})
        if path == "/api/risk":
            if q.get("section"):
                self.check_section(q["section"])
            r = reports.risk(c, q.get("section") or None)
            r["students"] = [s for s in r["students"] if scope is None or s["section_id"] in scope]
            return self.send_json(r)
        if path == "/api/announcements":
            sql = ("SELECT sent_by, kind, body, MIN(created_at) AS at, COUNT(*) AS parents, "
                   "SUM(status IN ('sent', 'simulated')) AS done, SUM(status = 'failed') AS failed "
                   "FROM sms_outbox WHERE kind IN ('announce', 'class') ")
            args = []
            if scope is not None:
                sql += "AND sent_by = ? "
                args.append(self.actor)
            sql += "GROUP BY sent_by, body, substr(created_at, 1, 16) ORDER BY at DESC LIMIT 50"
            s = self.session()
            limit = int(db.get(c, "teacher_msg_limit") or 3)
            return self.send_json({"messages": [dict(r) for r in c.execute(sql, args)],
                                   "allowed": role == "admin" or db.get(c, "teacher_messages") == "1",
                                   "limit": None if role == "admin" else limit,
                                   "used_today": self.sent_today(c), "mode": db.get(c, "sms_mode"),
                                   "school": db.get(c, "school_name"), "me": s["name"]})
        if path == "/api/history":
            s = self.check_student(c, q.get("student"))
            return self.send_json(reports.history(c, s["id"]))
        if path in ("/api/monthly.csv", "/api/sf2.xlsx"):
            month = q.get("month") or today[:7]
            need(MONTH_RE.match(month), "Bad month.")
            need(q.get("section", "").isdigit(), "Choose a section.")
            self.check_section(q["section"])
            if path == "/api/sf2.xlsx" and self.scope() is not None:
                # the SF2 is the adviser's form: teachers download it only for their advisory sections
                sess = self.session()
                me = c.execute("SELECT * FROM users WHERE id = ?", (sess["user_id"],)).fetchone() \
                    if sess and sess["user_id"] else None
                need(me is not None and int(q["section"]) in (db.user_advisory(me) or set()),
                     "The SF2 can be downloaded only by the section's adviser.", 403)
            sec = c.execute("SELECT * FROM sections WHERE id = ?", (int(q["section"]),)).fetchone()
            need(sec, "Section not found.")
            db.add_log(c, self.actor, "download", f"{path[5:]} {sec['grade']} {sec['name']} {month}"
                       + (" (from the internet)" if self.remote else ""))
            label = re.sub(r"[^A-Za-z0-9-]+", "-", f"{sec['grade']}-{sec['name']}").strip("-")
            if path == "/api/monthly.csv":
                return self.send_csv(reports.monthly_csv(c, sec["id"], month), f"attendance-{month}-{label}.csv")
            body, _ = sf2.sf2_xlsx(c, sec["id"], month)
            return self.send_download(body, f"SF2-{label}-{month}.xlsx",
                                      "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

        need(role == "admin", "Only the admin can open this.", 403)
        if path == "/api/codes.zip":
            # barcode or QR pictures of ID codes, for IDs printed in the school's own layout
            who = q.get("who") if q.get("who") in ("student", "staff", "guardian") else "student"
            kind = q.get("kind") if q.get("kind") in ("barcode", "qr") else "barcode"
            fmt = q.get("fmt") if q.get("fmt") in ("png", "svg") else "png"
            ids = [int(x) for x in (q.get("ids") or "").split(",") if x.strip().isdigit()][:5000]
            need(ids, "Tick the people to make codes for.")
            need(kind == "barcode" or codes.qr_available(), "QR codes need the segno package. Reinstall Bantay Tap.")
            try:
                body, n = codes.make_zip(c, who, ids, kind, fmt, q.get("size") or "medium")
            except ValueError as e:
                need(False, str(e))
            db.add_log(c, self.actor, "download", f"{n} {'QR codes' if kind == 'qr' else 'barcodes'} ({who})")
            label = {"student": "students", "staff": "staff", "guardian": "pickup-cards"}[who]
            return self.send_download(body, f"{'QR-codes' if kind == 'qr' else 'barcodes'}-{label}-{today}.zip",
                                      "application/zip")
        if path in ("/api/students/template.xlsx", "/api/staff/template.xlsx"):
            kind = "students" if "students" in path else "staff"
            return self.send_download(sheets.template_xlsx(kind), f"Bantay-Tap-{kind}-list.xlsx",
                                      "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        if path == "/api/phones":
            gates = [{"id": r["id"], "name": r["name"], "created_at": r["created_at"], "created_by": r["created_by"],
                      "online": time.time() - (r["last_seen"] or 0) < 90,
                      "last_seen": datetime.fromtimestamp(r["last_seen"]).strftime("%Y-%m-%d %H:%M") if r["last_seen"] else ""}
                     for r in c.execute("SELECT * FROM gate_devices WHERE active = 1 ORDER BY id")]
            return self.send_json(dict(phones.overview(c), gates=gates,
                                       lan=lan_addresses(self.server.server_address[1])))
        if path == "/api/students":
            sql = ("SELECT s.*, sec.grade, sec.name AS section_name FROM students s "
                   "JOIN sections sec ON sec.id = s.section_id WHERE 1 = 1")
            args = []
            if q.get("section", "").isdigit():
                sql += " AND s.section_id = ?"
                args.append(int(q["section"]))
            if q.get("status") in STATUSES:
                sql += " AND s.status = ?"
                args.append(q["status"])
            elif q.get("status") != "all":
                sql += " AND s.active = 1"
            if q.get("q"):
                sql += " AND (s.last_name LIKE ? OR s.first_name LIKE ? OR s.student_no LIKE ? OR s.code LIKE ?)"
                args += [f"%{q['q']}%"] * 4
            sql += " ORDER BY sec.grade, sec.name, s.last_name, s.first_name LIMIT 1000"
            rows = [dict(r) for r in c.execute(sql, args)]
            links = {}
            for r in c.execute("SELECT gs.student_id, g.name FROM guardian_students gs "
                               "JOIN guardians g ON g.id = gs.guardian_id WHERE g.active = 1"):
                links.setdefault(r["student_id"], []).append(r["name"])
            for r in rows:
                r["guardians"] = links.get(r["id"], [])
            return self.send_json({"students": rows})
        if path == "/api/users":
            rows = []
            for u in c.execute("SELECT * FROM users ORDER BY active DESC, role, name"):
                r = {k: u[k] for k in ("id", "username", "name", "email", "role", "sections", "active",
                                       "must_change", "created_at", "last_login")}
                r["has_gate_pin"] = bool(u["gate_pin"])
                r["telegram"] = bool(u["tg_chat_id"])
                r["phone"] = u["phone"]
                r["sms_on"] = bool(u["sms_on"])
                r["section_ids"] = sorted(db.user_sections(u) or [])
                r["advisory_ids"] = sorted(db.user_advisory(u) or [])
                r["subject"] = u["subject"]
                rows.append(r)
            return self.send_json({"users": rows, "remote_ready": bool(rows),
                                   "lan": lan_addresses(self.server.server_address[1]),
                                   "cloud": {"url": db.get(c, "cloud_url"), "token_set": bool(db.get(c, "cloud_token")),
                                             "last_ok": db.get(c, "cloud_last_ok"), "error": db.get(c, "cloud_last_error")}})
        if path == "/api/guardians":
            rows = [dict(r) for r in c.execute("SELECT * FROM guardians ORDER BY active DESC, name")]
            kids = {}
            for r in c.execute("SELECT gs.guardian_id, s.id, s.first_name, s.last_name, sec.grade, "
                               "sec.name AS sec FROM guardian_students gs JOIN students s ON s.id = gs.student_id "
                               "JOIN sections sec ON sec.id = s.section_id ORDER BY s.last_name"):
                kids.setdefault(r["guardian_id"], []).append(
                    {"id": r["id"], "name": f"{r['first_name']} {r['last_name']}", "section": f"{r['grade']} {r['sec']}"})
            for r in rows:
                r["students"] = kids.get(r["id"], [])
            pick = [dict(r) for r in c.execute(
                "SELECT p.time, g.name AS guardian, s.first_name || ' ' || s.last_name AS student FROM pickups p "
                "JOIN guardians g ON g.id = p.guardian_id JOIN students s ON s.id = p.student_id "
                "WHERE p.date = ? ORDER BY p.id DESC LIMIT 200", (today,))]
            return self.send_json({"guardians": rows, "today": pick})
        if path == "/api/staff":
            date = q.get("date") or today
            need(DATE_RE.match(date), "Bad date.")
            return self.send_json({"date": date, "today": today, "attendance": reports.staff_day(c, date),
                                   "staff": [dict(r) for r in c.execute(
                                       "SELECT * FROM staff ORDER BY active DESC, last_name, first_name")],
                                   "late_after": db.get(c, "staff_late_after")})
        if path == "/api/staff.csv":
            month = q.get("month") or today[:7]
            need(MONTH_RE.match(month), "Bad month.")
            return self.send_csv(reports.staff_monthly_csv(c, month), f"staff-attendance-{month}.csv")
        if path == "/api/station/day":
            station = q.get("station")
            need(station in rules.STATIONS, "Unknown station.")
            date = q.get("date") or today
            need(DATE_RE.match(date), "Bad date.")
            return self.send_json(dict(reports.station_day(c, station, date), date=date))
        if path == "/api/station.csv":
            station = q.get("station")
            need(station in rules.STATIONS, "Unknown station.")
            month = q.get("month") or today[:7]
            need(MONTH_RE.match(month), "Bad month.")
            return self.send_csv(reports.station_csv(c, station, month), f"{station}-{month}.csv")
        if path == "/api/holidays":
            return self.send_json({"holidays": [dict(r) for r in c.execute(
                "SELECT * FROM holidays WHERE date >= ? ORDER BY date", ((q.get("from") or today[:4] + "-01-01"),))]})
        if path == "/api/cards":
            kind = q.get("type")
            need(kind in ("guardian", "staff", "student"), "Bad card type.")
            return self.send_json(cards(c, kind, section_list(q.get("ids"))))
        if path == "/api/settings":
            data = {k: db.get(c, k) for k in EDITABLE_SETTINGS}
            for k in SECRET_KEYS:
                data[k] = mask(data[k])
            data["last_backup"] = db.get(c, "last_backup")
            data["sms_last_error"] = db.get(c, "sms_last_error")
            data["backup_dir"] = State.backup_dir
            data["data_dir"] = State.data_dir
            data["sender_preview"] = sms.sender_name(c)
            data["tg_bot"] = db.get(c, "tg_bot")
            data["tg_error"] = db.get(c, "tg_error")
            data["tg_linked"] = c.execute("SELECT COUNT(*) FROM users WHERE tg_chat_id <> '' AND active = 1").fetchone()[0]
            return self.send_json({"settings": data, "local": self.local, "version": VERSION,
                                   "contacts": [dict(r) for r in c.execute("SELECT * FROM contacts ORDER BY name")]})
        if path == "/api/lookup":
            code = rules.clean_code(q.get("code"))
            kind, ident = rules.identify(c, code) if code else (None, None)
            name = ""
            if kind == "student":
                s = rules.student_by_id(c, ident)
                name = f"{rules.full_name(s)} ({s['grade']} {s['section_name']})"
            elif kind == "guardian":
                name = c.execute("SELECT name FROM guardians WHERE id = ?", (ident,)).fetchone()["name"]
            elif kind == "staff":
                p = c.execute("SELECT * FROM staff WHERE id = ?", (ident,)).fetchone()
                name = f"{p['first_name']} {p['last_name']}"
            return self.send_json({"code": code, "kind": kind, "name": name})
        if path == "/api/scanner":
            ports = scanner.list_ports()
            return self.send_json({"ports": ports, "pyserial": ports is not None,
                                   "status": State.serial.status if State.serial else "off",
                                   "raw": list(scanner.Events.raw)})
        if path == "/api/sms":
            rows = c.execute("SELECT * FROM sms_outbox ORDER BY id DESC LIMIT 200").fetchall()
            counts = {r["status"]: r["n"] for r in c.execute(
                "SELECT status, COUNT(*) AS n FROM sms_outbox GROUP BY status")}
            return self.send_json({"messages": [dict(r) for r in rows], "counts": counts,
                                   "mode": db.get(c, "sms_mode"), "error": db.get(c, "sms_last_error")})
        if path == "/api/log":
            return self.send_json({"log": [dict(r) for r in c.execute("SELECT * FROM log ORDER BY id DESC LIMIT 300")]})
        raise ApiError(404, "Not found.")

    # ----- POST routes -----

    def api_post(self, path, d):
        c = conn()
        if path == "/api/setup":
            need(not is_setup(c), "The system is already set up.", 409)
            need(self.local, "Set up the system on the school computer.", 403)
            username = str(d.get("username") or "").strip()
            need(USERNAME_RE.match(username), "The username must be 3 to 40 letters, digits, dots, dashes or @.")
            password = check_new_password(d.get("password"), username)
            name = clean_text(d.get("name"), "Your name")
            gate_pin = clean_gate_pin(d.get("gate_pin")) if str(d.get("gate_pin") or "").strip() else ""
            db.put(c, "school_name", clean_text(d.get("school_name"), "School name"))
            db.put(c, "school_address", clean_text(d.get("school_address"), "School address", False, 200))
            db.put(c, "school_id", clean_text(d.get("school_id"), "School ID", False, 20))
            db.put(c, "school_year", clean_text(d.get("school_year"), "School year", False, 20))
            db.put(c, "sms_sender", sms.clean_sender(d.get("sms_sender") or d.get("school_name")))
            c.execute("DELETE FROM users WHERE username = ?", (username,))   # an earlier, inactive try
            uid = c.execute("INSERT INTO users(username, name, role, pw_hash, gate_pin, must_change, created_at) "
                            "VALUES(?, ?, 'admin', ?, ?, 0, ?)",
                            (username, name, db.hash_password(password), db.hash_pin(gate_pin) if gate_pin else "",
                             datetime.now().strftime("%Y-%m-%d %H:%M"))).lastrowid
            cloud.set_cloud_password(c, uid, password)
            db.add_log(c, name, "setup", "System set up with the first admin account")
            token = new_session(c, "admin", uid, name, self.remote)
            return self.send_json({"ok": True}, headers=self.cookie(token))
        if path == "/api/local/stop":
            need(self.local, "Only on the school computer.", 403)
            key = str(d.get("key") or "")
            if not (key and State.stop_key and secrets.compare_digest(key, State.stop_key)):
                self.require("admin")
            self.send_json({"ok": True})
            threading.Timer(0.5, State.server.shutdown).start()
            return
        need(is_setup(c), "Set up the system first.", 409)

        if path.startswith("/api/smsapp/"):
            need(not self.remote, "Phones must be on the school network.", 403)
            if path == "/api/smsapp/pair":
                try:
                    token = phones.pair(c, d.get("code"), d.get("name"), d.get("model"))
                except ValueError as exc:
                    raise ApiError(403, str(exc))
                return self.send_json({"ok": True, "token": token, "school": db.get(c, "school_name")})
            auth = self.headers.get("Authorization") or ""
            dev = phones.device_for(c, auth[7:].strip() if auth.startswith("Bearer ") else "")
            need(dev is not None, "This phone is not paired, or it was removed. Pair it again.", 401)
            if path == "/api/smsapp/pull":
                info = d.get("info") if isinstance(d.get("info"), dict) else {}
                return self.send_json(dict(phones.pull(c, dev, info, self.ip), school=db.get(c, "school_name")))
            if path == "/api/smsapp/gate":
                # the app's gate screen: a paired device may become a gate without typing a password
                token = secrets.token_urlsafe(32)
                name = f"{dev['name']} (app)"[:40]
                c.execute("INSERT INTO gate_devices(name, token_hash, created_at, created_by, last_seen, ip) "
                          "VALUES(?, ?, ?, ?, ?, ?)", (name, _token_hash(token), datetime.now().strftime("%Y-%m-%d %H:%M"),
                                                     "paired app", time.time(), self.ip))
                db.add_log(c, dev["name"], "gate_device", f"app opened the gate screen ({self.ip})")
                return self.send_json({"ok": True, "token": token, "cookie": "btg", "name": name})
            if path == "/api/smsapp/report":
                results = d.get("results") if isinstance(d.get("results"), list) else []
                return self.send_json(phones.report(c, dev, results))
            raise ApiError(404, "Not found.")
        if path == "/api/gate/register":
            need(not self.remote, "Gate devices must be on the school network.", 403)
            user = account_login(c, self.ip, d.get("username"), d.get("password"))
            need(user["role"] in ("admin", "guard"), "Sign in with an admin or guard account.", 403)
            name = clean_text(d.get("name") or "Gate tablet", "Device name", True, 40)
            token = secrets.token_urlsafe(32)
            c.execute("INSERT INTO gate_devices(name, token_hash, created_at, created_by, last_seen, ip) "
                      "VALUES(?, ?, ?, ?, ?, ?)", (name, _token_hash(token), datetime.now().strftime("%Y-%m-%d %H:%M"),
                                                 user["name"], time.time(), self.ip))
            db.add_log(c, user["name"], "gate_device", f"set up {name} as a gate ({self.ip})")
            cookie = f"btg={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={400 * 86400}"
            return self.send_json({"ok": True, "name": name}, headers={"Set-Cookie": cookie})
        if path == "/api/login":
            area = d.get("area") or "dashboard"
            user = account_login(c, self.ip, d.get("username"), d.get("password"))
            allowed = ("admin", "teacher") if area == "dashboard" else ("admin", "station")
            if user["role"] not in allowed:
                raise ApiError(403, "Guard accounts are used at the gate with the gate PIN."
                               if user["role"] == "guard" else
                               "This account is for the library or canteen station screen (/station)."
                               if user["role"] == "station" else "This account cannot open this screen.")
            need(not (self.remote and area == "station"), "The station screen works only on the school network.", 403)
            token = new_session(c, user["role"], user["id"], user["name"], self.remote)
            db.add_log(c, user["name"], "sign_in", ("from the internet " if self.remote else "") + self.ip)
            return self.send_json({"ok": True, "role": user["role"], "name": user["name"],
                                   "must_change": bool(user["must_change"])}, headers=self.cookie(token))
        if path == "/api/logout":
            c.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(self.cookie_token()),))
            return self.send_json({"ok": True}, headers=self.cookie("", 0))
        if path == "/api/password":
            s = self.session()
            need(s and s["user_id"], "Please sign in with your account.", 401)
            user = c.execute("SELECT * FROM users WHERE id = ?", (s["user_id"],)).fetchone()
            need(db.check_password(str(d.get("current") or ""), user["pw_hash"]), "Your current password is wrong.", 403)
            new = check_new_password(d.get("new"), user["username"])
            c.execute("UPDATE users SET pw_hash = ?, must_change = 0 WHERE id = ?", (db.hash_password(new), user["id"]))
            cloud.set_cloud_password(c, user["id"], new)
            c.execute("DELETE FROM sessions WHERE user_id = ? AND token_hash <> ?", (user["id"], _token_hash(self.cookie_token())))
            db.add_log(c, user["name"], "password_change", "own password")
            return self.send_json({"ok": True})

        if path in ("/api/notifications/read", "/api/me/telegram"):
            s = self.session()
            need(s and s["user_id"], "Please sign in with your account.", 401)
            if path == "/api/notifications/read":
                stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                if d.get("id"):
                    c.execute("UPDATE notifications SET read_at = ? WHERE id = ? AND user_id = ? AND read_at IS NULL",
                              (stamp, int_or(d.get("id")), s["user_id"]))
                else:
                    c.execute("UPDATE notifications SET read_at = ? WHERE user_id = ? AND read_at IS NULL",
                              (stamp, s["user_id"]))
                return self.send_json({"ok": True})
            act = d.get("action")
            if act == "link":
                need(telegram.token(c), "The admin has not set up Telegram yet (Settings > Telegram for teachers).")
                bot = db.get(c, "tg_bot")
                if not bot:
                    try:
                        bot = telegram.check(c)
                    except telegram.TgError as exc:
                        raise ApiError(400, str(exc))
                code = telegram.link_code(c, s["user_id"])
                url = f"https://t.me/{bot}?start={code}"
                return self.send_json({"url": url, "bot": bot, "minutes": telegram.LINK_MINUTES, "qr": qr_svg(url)})
            if act == "unlink":
                telegram.unlink(c, s["user_id"])
            else:
                raise ApiError(400, "Unknown action.")
            return self.send_json({"ok": True})

        # gate actions: only on the school computer
        if path.startswith("/api/gate/") or path == "/api/scan":
            need(self.gate_ok, "GATE_SIGNIN: This device is not set up as a gate yet.", 403)
            if path == "/api/scan":
                code = rules.clean_code(d.get("code"))
                scanner.Events.note_raw("keyboard", code)
                when = scan_time(d.get("at"))
                last_text = c.execute("SELECT COALESCE(MAX(id), 0) FROM sms_outbox").fetchone()[0]
                result = rules.scan(c, code, when)
                if when is not None:
                    result = dict(result, offline=True)
                    if when.date() != datetime.now().date():
                        # a scan from an earlier day: keep it for the record and SF2, but don't text
                        # parents a day late about it
                        c.execute("UPDATE sms_outbox SET status = 'expired', error = ? WHERE id > ? "
                                  "AND status = 'queued' AND created_at < ?",
                                  ("Scan from an earlier day, saved on a gate tablet while the PC was off.",
                                   last_text, datetime.now().strftime("%Y-%m-%d")))
                return self.send_json(result)
            actor = gate_pin_user(c, self.ip, d.get("pin"))
            if path == "/api/gate/early":
                return self.send_json(rules.early_exit(c, int_or(d.get("student_id")),
                                                       clean_text(d.get("reason"), "Reason"), actor))
            if path == "/api/gate/manual":
                return self.send_json(rules.manual_entry(c, int_or(d.get("student_id")),
                                                         str(d.get("action")), actor))
            if path == "/api/gate/emergency":
                return self.send_json(trigger_emergency(c, actor, bool(d.get("parents"))))
            if path == "/api/gate/emergency/cancel":
                return self.send_json(cancel_emergency(c, actor))
            raise ApiError(404, "Not found.")

        if path == "/api/station/scan":
            self.require("station", "admin")
            amount = parse_amount(d.get("amount"))
            return self.send_json(rules.station_scan(c, str(d.get("station")), d.get("code"), amount,
                                                     clean_text(d.get("note"), "Note", False, 80)))

        role = self.require("admin", "teacher")
        s = self.session()
        need(not s["must_change"], "Change your password first.", 403)
        actor = self.actor
        if path == "/api/excuse":
            sid = int_or(d.get("student_id"))
            date = clean_date(d.get("date"), "Date", True)
            self.check_student(c, sid)
            if d.get("remove"):
                c.execute("DELETE FROM excuses WHERE student_id = ? AND date = ?", (sid, date))
            else:
                c.execute("INSERT OR REPLACE INTO excuses(student_id, date, note, by) VALUES(?, ?, ?, ?)",
                          (sid, date, clean_text(d.get("note"), "Note", False, 200), actor))
            db.add_log(c, actor, "excuse_remove" if d.get("remove") else "excuse", f"student {sid} on {date}")
            return self.send_json({"ok": True})
        if path == "/api/announce":
            return self.send_json(self.announce(c, d))
        if path == "/api/afternoon":
            self.check_student(c, d.get("student_id"))
            if role != "admin":           # only the learner's adviser decides, not subject teachers
                sess = self.session()
                me = c.execute("SELECT * FROM users WHERE id = ?", (sess["user_id"],)).fetchone()
                st = c.execute("SELECT section_id FROM students WHERE id = ?", (int_or(d.get("student_id")),)).fetchone()
                need(me is not None and st is not None and st["section_id"] in (db.user_advisory(me) or set()),
                     "Only the learner's adviser can confirm this.", 403)
            date = clean_date(d.get("date"), "Date", True)
            return self.send_json(rules.afternoon_ok(c, int_or(d.get("student_id")), date, actor,
                                                     str(d.get("reason") or ""), bool(d.get("undo"))))
        if path == "/api/manual":
            self.check_student(c, d.get("student_id"))
            return self.send_json(rules.manual_entry(c, int_or(d.get("student_id")), str(d.get("action")), actor))

        need(role == "admin", "Only the admin can do this.", 403)
        return self.admin_post(c, actor, path, d)

    def sent_today(self, c):
        today = datetime.now().strftime("%Y-%m-%d")
        return c.execute("SELECT COUNT(*) FROM log WHERE actor = ? AND action = 'announce' AND at LIKE ?",
                         (self.actor, today + "%")).fetchone()[0]

    def announce(self, c, d):
        """Text the parents of one section (teachers: only their own), or of the whole school (admins).
        With "preview": true nothing is sent; the reply says how many parents and texts it would be."""
        role = self.role()
        body = clean_text(d.get("body"), "Message", limit=320)
        section_id = int_or(d.get("section_id"))
        teacher = role != "admin"
        if teacher:
            need(db.get(c, "teacher_messages") == "1", "Messages to parents are turned off by the admin.", 403)
            need(section_id, "Choose one of your sections.")
        if section_id:
            self.check_section(section_id)
            sec = c.execute("SELECT * FROM sections WHERE id = ?", (section_id,)).fetchone()
            need(sec, "Section not found.")
            label = f"{sec['grade']} {sec['name']}"
        else:
            label = ""
        school = db.get(c, "school_name")
        head = f"{school} ({label})" if label else school
        sign = f" - {self.actor}" if teacher and self.actor else ""
        text = f"{head}: {body}{sign}"
        phones = parent_phones(c, section_id or None)
        parts = max(1, -(-len(text) // sms.MAX_LEN))
        info = {"ok": True, "parents": len(phones), "texts_each": parts, "text": text, "chars": len(text)}
        if d.get("preview"):
            return info
        need(phones, "No parent mobile numbers are saved for that group.")
        if teacher:
            limit = int(db.get(c, "teacher_msg_limit") or 3)
            need(self.sent_today(c) < limit, f"You have reached today's limit of {limit} messages. Ask the admin if you need more.", 429)
        now = datetime.now()
        n = 0
        for p in phones:
            if sms.queue(c, p, text, "class" if section_id else "announce", 3, now, sent_by=self.actor):
                n += 1
        db.add_log(c, self.actor, "announce", f"{n} parents of {label or 'the whole school'}: {body[:60]}", now)
        info.update(queued=n)
        return info

    def admin_post(self, c, role, path, d):
        if path == "/api/telegram/check":
            try:
                bot = telegram.check(c)
            except telegram.TgError as exc:
                raise ApiError(400, str(exc))
            linked = c.execute("SELECT COUNT(*) FROM users WHERE tg_chat_id <> '' AND active = 1").fetchone()[0]
            return self.send_json({"bot": bot, "linked": linked})
        if path == "/api/notify/test":
            u = c.execute("SELECT * FROM users WHERE id = ?", (self.session()["user_id"],)).fetchone()
            need(u is not None, "Sign in with your own admin account to send a test.")
            notify.deliver(c, [u], "test", "Test from Bantay Tap",
                           "If you see this in your portal" + (" and on Telegram" if u["tg_chat_id"] else "") +
                           ", notifications work.")
            return self.send_json({"ok": True, "telegram": bool(u["tg_chat_id"] and telegram.token(c))})
        if path == "/api/phones/pair":
            need(not self.remote, "Pair phones on the school network.", 403)
            code = phones.new_pair_code(c)
            lan = lan_addresses(self.server.server_address[1])
            address = lan[0] if lan else ""
            link = f"bantaytap://pair?h={urllib.parse.quote(address, safe='')}&c={code}" if address else ""
            apk = os.path.isfile(os.path.join(web_dir(), "media", "BantayTapSMS.apk"))
            return self.send_json({"code": code, "address": address, "addresses": lan, "minutes": phones.PAIR_MINUTES,
                                   "qr": qr_svg(link) if link else "",
                                   "apk": f"{address}/static/media/BantayTapSMS.apk" if apk and address else ""})
        if path == "/api/phones/device":
            did = int_or(d.get("id"))
            act = d.get("action")
            if act == "resume":
                phones.resume(c, did, int_or(d.get("slot")))
            elif act == "remove":
                phones.remove(c, did)
                db.add_log(c, role, "sms_phone_removed", str(did))
            elif act == "spread":
                n = phones.spread_again(c)
                db.add_log(c, role, "sms_spread_again", str(n))
            elif act == "rename":
                c.execute("UPDATE sms_devices SET name = ? WHERE id = ?", (clean_text(d.get("name"), "Name", True, 40), did))
            elif act == "remove_gate":
                c.execute("UPDATE gate_devices SET active = 0, token_hash = '' WHERE id = ?", (did,))
                db.add_log(c, role, "gate_device_removed", str(did))
            else:
                raise ApiError(400, "Unknown action.")
            return self.send_json({"ok": True})
        if path == "/api/user":
            uid = int_or(d.get("id"))
            username = str(d.get("username") or "").strip()
            need(USERNAME_RE.match(username), "The username must be 3 to 40 letters, digits, dots, dashes or @.")
            clash = c.execute("SELECT id FROM users WHERE username = ? AND id <> ?", (username, uid)).fetchone()
            need(clash is None, "Another account already uses that username.")
            urole = d.get("role") if d.get("role") in db.ROLES else "teacher"
            secs = sorted({int_or(x) for x in d.get("section_ids") or [] if int_or(x)})
            for sid in secs:
                need(c.execute("SELECT 1 FROM sections WHERE id = ?", (sid,)).fetchone(), "A section was not found.")
            need(urole != "teacher" or secs, "Choose at least one section for a teacher account.")
            if urole != "teacher":
                secs = []
            adv = sorted({int_or(x) for x in d.get("advisory_ids") or [] if int_or(x)} & set(secs)) \
                if "advisory_ids" in d else None              # None: keep (or all, for a new account)
            subject = clean_text(d.get("subject"), "Subject", False, 40)
            pin_in = str(d.get("gate_pin") or "").strip()
            gate_pin = None                       # None = keep, "" = clear, hash = new
            if urole not in ("guard", "admin"):
                gate_pin = ""
            elif pin_in:
                pin_in = clean_gate_pin(pin_in)
                need(not gate_pin_taken(c, pin_in, uid), "Another account already uses that gate PIN.")
                gate_pin = db.hash_pin(pin_in)
            elif d.get("clear_gate_pin"):
                gate_pin = ""
            elif not uid and urole == "guard":
                raise ApiError(400, "Give the guard a gate PIN (4 to 8 digits). They use it at the gate.")
            name = clean_text(d.get("name"), "Name")
            email = clean_text(d.get("email"), "Email", False, 120)
            active = 1 if d.get("active", True) else 0
            phone_in = str(d.get("phone") or "").strip()
            phone = sms.normalize_phone(phone_in) if phone_in else ""
            need(not phone_in or phone, "The mobile number must look like 09171234567.")
            sms_on = 1 if d.get("sms_on") and urole in ("teacher", "admin") else 0
            need(not sms_on or phone, "Enter the mobile number to send this account texts.")
            if uid:
                me = self.session()
                if me and me["user_id"] == uid:
                    need(urole == "admin" and active, "You cannot remove your own admin access.")
                c.execute("UPDATE users SET username = ?, name = ?, email = ?, role = ?, sections = ?, active = ? "
                          "WHERE id = ?", (username, name, email, urole, ",".join(map(str, secs)), active, uid))
                if gate_pin is not None:
                    c.execute("UPDATE users SET gate_pin = ? WHERE id = ?", (gate_pin, uid))
                c.execute("UPDATE users SET phone = ?, sms_on = ?, subject = ? WHERE id = ?", (phone, sms_on, subject, uid))
                if adv is not None:
                    c.execute("UPDATE users SET advisory = ? WHERE id = ?", (",".join(map(str, adv)), uid))
                if me and me["user_id"] != uid:
                    end_sessions(c, uid)          # role or sections may have changed
                if not active:
                    end_sessions(c, uid)
                db.add_log(c, role, "account_edit", f"{username} ({urole})" + ("" if active else " deactivated"))
                return self.send_json({"ok": True, "id": uid})
            pw = temp_password()
            uid = c.execute("INSERT INTO users(username, name, email, role, sections, pw_hash, gate_pin, active, "
                            "must_change, created_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (username, name, email, urole, ",".join(map(str, secs)), db.hash_password(pw),
                             gate_pin or "", active, 1 if urole in ("admin", "teacher") else 0,
                             datetime.now().strftime("%Y-%m-%d %H:%M"))).lastrowid
            cloud.set_cloud_password(c, uid, pw)
            c.execute("UPDATE users SET phone = ?, sms_on = ?, subject = ? WHERE id = ?", (phone, sms_on, subject, uid))
            if adv is not None:
                c.execute("UPDATE users SET advisory = ? WHERE id = ?", (",".join(map(str, adv)), uid))
            db.add_log(c, role, "account_add", f"{username} ({urole})")
            return self.send_json({"ok": True, "id": uid, "temp_password": pw})
        if path == "/api/cloud/script":
            text = cloud.google_script(c)
            db.add_log(c, role, "cloud_script", "copied the Google script")
            return self.send_json({"script": text})
        if path == "/api/cloud/sync":
            need(cloud.enabled(c), "Paste the Google web app link first.")
            try:
                n = cloud.sync(c, force=bool(d.get("force")))
            except cloud.CloudError as exc:
                raise ApiError(400, str(exc))
            return self.send_json({"ok": True, "sent": n, "last_ok": db.get(c, "cloud_last_ok")})
        if path == "/api/user/delete":
            uid = int_or(d.get("id"))
            user = c.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
            need(user, "Account not found.")
            me = self.session()
            need(not (me and me["user_id"] == uid), "You cannot delete your own account.")
            need(not user["active"], "Turn the account off first (Edit, untick Account is active), then delete it.")
            end_sessions(c, uid)
            c.execute("DELETE FROM notifications WHERE user_id = ?", (uid,))
            c.execute("DELETE FROM users WHERE id = ?", (uid,))
            db.add_log(c, role, "account_delete", f"{user['name']} ({user['username']}, {user['role']})")
            return self.send_json({"ok": True})
        if path == "/api/user/reset":
            uid = int_or(d.get("id"))
            user = c.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
            need(user, "Account not found.")
            pw = temp_password()
            c.execute("UPDATE users SET pw_hash = ?, must_change = ? WHERE id = ?",
                      (db.hash_password(pw), 1 if user["role"] in ("admin", "teacher") else 0, uid))
            end_sessions(c, uid)
            cloud.set_cloud_password(c, uid, pw)
            db.add_log(c, role, "account_reset", user["username"])
            return self.send_json({"ok": True, "temp_password": pw})
        if path == "/api/student":
            sid = int_or(d.get("id"))
            status = d.get("status") or "enrolled"
            need(status in STATUSES, "Bad status.")
            student_no = clean_text(d.get("student_no"), "Student number (LRN)", limit=40)
            code = clean_code(c, d.get("code") or student_no, "ID code", ("student", sid) if sid else None)
            section_id = int_or(d.get("section_id"))
            need(c.execute("SELECT 1 FROM sections WHERE id = ?", (section_id,)).fetchone(), "Choose a section.")
            clash = c.execute("SELECT id FROM students WHERE student_no = ? AND id <> ?", (student_no, sid)).fetchone()
            need(clash is None, "Another student already has that student number.")
            status_date = clean_date(d.get("status_date"), "Date of the change")
            if status != "enrolled":
                status_date = status_date or datetime.now().strftime("%Y-%m-%d")
            vals = {
                "student_no": student_no, "code": code,
                "last_name": clean_text(d.get("last_name"), "Last name"),
                "first_name": clean_text(d.get("first_name"), "First name"),
                "middle_name": clean_text(d.get("middle_name"), "Middle name", False),
                "sex": clean_sex(d.get("sex")), "section_id": section_id,
                "parent_name": clean_text(d.get("parent_name"), "Parent name", False),
                "parent_phone": clean_phone(d.get("parent_phone"), "Parent mobile number"),
                "enrolled_on": clean_date(d.get("enrolled_on"), "Enrolled on"),
                "transferred_in": 1 if d.get("transferred_in") else 0,
                "pickup_required": 1 if d.get("pickup_required") else 0,
                "status": status, "status_date": status_date if status != "enrolled" else "",
                "status_reason": clean_text(d.get("status_reason"), "Reason or school", False, 160),
                "active": 1 if status == "enrolled" else 0,
            }
            cols = list(vals)
            if sid:
                old = c.execute("SELECT status FROM students WHERE id = ?", (sid,)).fetchone()
                need(old, "Student not found.")
                c.execute("UPDATE students SET " + ", ".join(f"{k} = ?" for k in cols) + " WHERE id = ?",
                          [vals[k] for k in cols] + [sid])
                if old["status"] != status:
                    db.add_log(c, role, "student_status", f"{vals['last_name']}, {vals['first_name']}: {status}")
            else:
                sid = c.execute(f"INSERT INTO students({', '.join(cols)}) VALUES({', '.join('?' * len(cols))})",
                                [vals[k] for k in cols]).lastrowid
            return self.send_json({"ok": True, "id": sid})
        if path == "/api/student/block":
            sid = int_or(d.get("id"))
            need(rules.student_by_id(c, sid), "Student not found.")
            c.execute("UPDATE students SET blocked = ? WHERE id = ?", (1 if d.get("blocked") else 0, sid))
            db.add_log(c, role, "id_block" if d.get("blocked") else "id_unblock", f"student {sid}")
            return self.send_json({"ok": True})
        if path == "/api/student/delete":
            # removes the learner's profile for good, with their attendance, excuses and pickups, so the
            # record is gone from every screen and report. Pickup-card links and the section history go
            # with it (ON DELETE CASCADE and the trg_section_gone trigger).
            sid = int_or(d.get("id"))
            st = c.execute("SELECT id, student_no, last_name, first_name FROM students WHERE id = ?", (sid,)).fetchone()
            need(st, "Student not found.")
            if State.db_path:                # a copy first: a learner deleted by mistake can be brought back
                jobs.backup_before_delete(c, State.backup_dir)
            c.execute("BEGIN")
            try:
                days = c.execute("DELETE FROM attendance WHERE student_id = ?", (sid,)).rowcount
                c.execute("DELETE FROM excuses WHERE student_id = ?", (sid,))
                c.execute("DELETE FROM pickups WHERE student_id = ?", (sid,))
                c.execute("DELETE FROM station_log WHERE person_type = 'student' AND person_id = ?", (sid,))
                # once-a-day text markers keyed by this id, so a new learner who later gets the same id starts clean
                c.execute("DELETE FROM jobs_done WHERE (job IN ('absent', 'absent_day_sms', 'noout_sms') AND key = ?) "
                          "OR (job = 'warning_student' AND key LIKE ?)", (str(sid), f"{sid}:%"))
                c.execute("DELETE FROM students WHERE id = ?", (sid,))
                db.add_log(c, role, "student_delete",
                           f"{st['last_name']}, {st['first_name']} ({st['student_no']}), {days} attendance day(s)")
                c.execute("COMMIT")
            except Exception:
                c.execute("ROLLBACK")
                raise
            return self.send_json({"ok": True})
        if path == "/api/students/import":
            rows, columns = list_rows(d, "students", c)
            result = dict(import_students(c, rows), columns=columns)
            db.add_log(c, role, "import", f"{result['added']} added, {result['updated']} updated")
            return self.send_json(result)
        if path == "/api/guardian":
            gid = int_or(d.get("id"))
            code = rules.clean_code(d.get("code")) or new_card_code(c, "G")
            owner = db.code_owner(c, code, ("guardian", gid) if gid else None)
            need(owner is None, f"The card code {code} is already used by another record.")
            vals = (clean_text(d.get("name"), "Guardian name"), clean_text(d.get("relation"), "Relation", False, 40),
                    clean_phone(d.get("phone"), "Mobile number"), code, 1 if d.get("active", True) else 0)
            students = [int_or(x) for x in d.get("student_ids") or []]
            need(students, "Link at least one student to this card.")
            if gid:
                c.execute("UPDATE guardians SET name = ?, relation = ?, phone = ?, code = ?, active = ? WHERE id = ?",
                          vals + (gid,))
            else:
                gid = c.execute("INSERT INTO guardians(name, relation, phone, code, active) VALUES(?, ?, ?, ?, ?)",
                                vals).lastrowid
            c.execute("DELETE FROM guardian_students WHERE guardian_id = ?", (gid,))
            for st in students:
                if rules.student_by_id(c, st):
                    c.execute("INSERT OR IGNORE INTO guardian_students(guardian_id, student_id) VALUES(?, ?)", (gid, st))
            db.add_log(c, role, "guardian_save", f"{vals[0]} ({len(students)} students)")
            return self.send_json({"ok": True, "id": gid, "code": code})
        if path == "/api/staff":
            pid = int_or(d.get("id"))
            staff_no = clean_text(d.get("staff_no"), "Employee number", limit=40)
            code = clean_code(c, d.get("code") or staff_no, "ID code", ("staff", pid) if pid else None)
            clash = c.execute("SELECT id FROM staff WHERE staff_no = ? AND id <> ?", (staff_no, pid)).fetchone()
            need(clash is None, "Another staff member already has that employee number.")
            vals = (staff_no, code, clean_text(d.get("last_name"), "Last name"),
                    clean_text(d.get("first_name"), "First name"), clean_text(d.get("position"), "Position", False),
                    clean_phone(d.get("phone"), "Mobile number"), 1 if d.get("active", True) else 0)
            if pid:
                c.execute("UPDATE staff SET staff_no = ?, code = ?, last_name = ?, first_name = ?, position = ?, "
                          "phone = ?, active = ? WHERE id = ?", vals + (pid,))
            else:
                pid = c.execute("INSERT INTO staff(staff_no, code, last_name, first_name, position, phone, active) "
                                "VALUES(?, ?, ?, ?, ?, ?, ?)", vals).lastrowid
            return self.send_json({"ok": True, "id": pid})
        if path == "/api/staff/import":
            rows, columns = list_rows(d, "staff")
            result = dict(import_staff(c, rows), columns=columns)
            db.add_log(c, role, "staff_import", f"{result['added']} added, {result['updated']} updated")
            return self.send_json(result)
        if path == "/api/profile":
            vals = (clean_text(d.get("name"), "Schedule name", limit=40),
                    clean_time(d.get("in_open"), "Gate opens"), clean_time(d.get("late_after"), "Late after"),
                    clean_time(d.get("absent_cutoff"), "Absent alert time"),
                    clean_time(d.get("out_start"), "Dismissal"), int_or(d.get("grace_min")),
                    1 if d.get("lunch_enabled") else 0,
                    clean_time(d.get("lunch_out") or "11:30", "Lunch starts"),
                    clean_time(d.get("lunch_in") or "13:00", "Back from lunch by"),
                    clean_time(d.get("noout_check"), "No tap-out check") if d.get("noout_check") else "")
            need(0 <= vals[5] <= 120, "Grace minutes must be between 0 and 120.")
            need(vals[1] < vals[2] <= vals[3] < vals[4],
                 "The times must be in order: gate opens, late after, absent alert, dismissal.")
            if vals[6]:
                need(vals[3] <= vals[7] < vals[8] <= vals[4],
                     "Lunch must start after the absent alert time and end before dismissal, "
                     "and the lunch start must come before the back-by time.")
            if vals[9]:
                need(vals[4] < vals[9], "The no tap-out check must be after dismissal.")
            pid = int_or(d.get("id"))
            clash = c.execute("SELECT id FROM profiles WHERE name = ? AND id <> ?", (vals[0], pid)).fetchone()
            need(clash is None, "Another schedule already has that name.")
            cols = "name, in_open, late_after, absent_cutoff, out_start, grace_min, lunch_enabled, lunch_out, lunch_in, noout_check"
            if pid:
                c.execute("UPDATE profiles SET " + ", ".join(f"{k.strip()} = ?" for k in cols.split(",")) +
                          " WHERE id = ?", vals + (pid,))
            else:
                pid = c.execute(f"INSERT INTO profiles({cols}) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", vals).lastrowid
            db.add_log(c, role, "schedule_save", vals[0] + (f" lunch {vals[7]}-{vals[8]}" if vals[6] else ""))
            return self.send_json({"ok": True, "id": pid})
        if path == "/api/section":
            vals = (clean_text(d.get("grade"), "Grade", limit=40), clean_text(d.get("name"), "Section name", limit=40),
                    int_or(d.get("profile_id")), clean_text(d.get("adviser_name"), "Adviser name", False),
                    clean_phone(d.get("adviser_phone"), "Adviser mobile number"))
            need(c.execute("SELECT 1 FROM profiles WHERE id = ?", (vals[2],)).fetchone(), "Choose a schedule.")
            sid = int_or(d.get("id"))
            clash = c.execute("SELECT id FROM sections WHERE grade = ? AND name = ? AND id <> ?",
                              (vals[0], vals[1], sid)).fetchone()
            need(clash is None, "That section already exists.")
            if sid:
                c.execute("UPDATE sections SET grade = ?, name = ?, profile_id = ?, adviser_name = ?, "
                          "adviser_phone = ? WHERE id = ?", vals + (sid,))
            else:
                sid = c.execute("INSERT INTO sections(grade, name, profile_id, adviser_name, adviser_phone) "
                                "VALUES(?, ?, ?, ?, ?)", vals).lastrowid
            return self.send_json({"ok": True, "id": sid})
        if path == "/api/override":
            pid = int_or(d.get("profile_id"))
            need(c.execute("SELECT 1 FROM profiles WHERE id = ?", (pid,)).fetchone(), "Choose a schedule.")
            today = datetime.now().strftime("%Y-%m-%d")
            if d.get("out_start"):
                c.execute("INSERT OR REPLACE INTO overrides(date, profile_id, out_start) VALUES(?, ?, ?)",
                          (today, pid, clean_time(d.get("out_start"), "Dismissal today")))
                db.add_log(c, role, "override", f"schedule {pid} dismissal today {d.get('out_start')}")
            else:
                c.execute("DELETE FROM overrides WHERE date = ? AND profile_id = ?", (today, pid))
                db.add_log(c, role, "override_clear", f"schedule {pid}")
            return self.send_json({"ok": True})
        if path == "/api/holiday":
            date = clean_date(d.get("date"), "Date", True)
            if d.get("remove"):
                c.execute("DELETE FROM holidays WHERE date = ?", (date,))
            else:
                c.execute("INSERT OR REPLACE INTO holidays(date, note) VALUES(?, ?)",
                          (date, clean_text(d.get("note"), "Name of the holiday or suspension", True, 80)))
            db.add_log(c, role, "holiday_remove" if d.get("remove") else "holiday", date)
            return self.send_json({"ok": True})
        if path == "/api/promote":
            moves = d.get("moves") or []
            need(isinstance(moves, list) and moves, "Nothing to move.")
            return self.send_json(promote(c, role, moves, d.get("retain") or [], d.get("school_year"),
                                          d.get("exceptions") if isinstance(d.get("exceptions"), list) else []))
        if path == "/api/settings":
            for key in EDITABLE_SETTINGS:
                if key not in d:
                    continue
                value = str(d[key]).strip()
                need(len(value) <= 600, "A setting is too long.")
                if key in SECRET_KEYS and value.startswith("\u2022"):
                    continue  # unchanged, still masked
                if key == "sms_mode":
                    need(value in sms.MODES, "Bad sending mode.")
                if key == "sms_fallback":
                    value = "modem" if value in ("modem", "1", "true", "True") else ""
                if key == "sms_sender":
                    value = sms.clean_sender(value)
                if key == "http_method":
                    need(value.upper() in ("GET", "POST"), "Method must be GET or POST.")
                    value = value.upper()
                if key == "http_format":
                    need(value in ("form", "json"), "Body format must be form or json.")
                if key == "public_url":
                    value = value.rstrip("/")
                    if value.endswith("/app"):
                        value = value[:-4]
                    need(not value or re.match(r"^https://[A-Za-z0-9.-]+(:\d+)?$", value),
                         "The web address must look like https://school.yourdomain.com")
                if key == "staff_late_after" and value:
                    value = clean_time(value, "Staff late after")
                if key == "cloud_url":
                    value = value.strip().split("?")[0].rstrip("/")
                    need(not value.endswith("/dev"), "That is the test link (it ends with /dev). In the script, "
                         "select Deploy > Manage deployments and copy the Web app link that ends with /exec.")
                    need(not value or cloud.URL_RE.match(value),
                         "Paste the Web app link from Google. It looks like https://script.google.com/macros/s/.../exec")
                if key == "tg_token":
                    value = value.strip()
                    need(not value or re.match(r"^\d{5,15}:[A-Za-z0-9_-]{30,60}$", value),
                         "That does not look like a bot token. It looks like 123456789:ABCdef... (from @BotFather).")
                    if value != db.get(c, "tg_token"):
                        db.put(c, "tg_bot", "")
                        db.put(c, "tg_offset", "0")
                if key == "noout_after":
                    need(value.isdigit() and 0 <= int(value) <= 240, "Minutes after dismissal must be 0 to 240.")
                if key in ("notify_morning", "notify_absent_names", "notify_dismissal", "notify_warning", "sms_noout", "sms_noout_teacher"):
                    value = "1" if value in ("1", "true", "True", "on") else "0"
                if key in ("sms_gap_min", "sms_gap_max"):
                    need(value.isdigit() and 2 <= int(value) <= 300, "The gap between texts must be 2 to 300 seconds.")
                if key == "sms_daily_limit":
                    need(value.isdigit() and 1 <= int(value) <= 100000, "The daily limit per SIM must be a number.")
                if key == "sms_pause_after":
                    need(value.isdigit() and 1 <= int(value) <= 100, "Pause after must be 1 to 100 failed texts.")
                if key == "sms_phone_fallback_after":
                    need(value.isdigit() and 1 <= int(value) <= 240, "The backup wait must be 1 to 240 minutes.")
                if key == "sms_phone_fallback":
                    need(value in ("", "semaphore", "http", "modem"), "Bad backup sender.")
                if key in ("sms_quiet_start", "sms_quiet_end"):
                    value = clean_time(value, "Quiet hours") if value else ""
                if key in ("sms_netmatch", "sms_sticky"):
                    value = "0" if value in ("0", "false", "False", "off", "") else "1"
                if key == "teacher_msg_limit":
                    need(value.isdigit() and 1 <= int(value) <= 50, "The daily limit must be 1 to 50.")
                if key in ("warn_streak", "warn_late"):
                    need(value.isdigit() and 1 <= int(value) <= 60, "Early-warning numbers must be 1 to 60.")
                if key == "warn_rate":
                    need(value.isdigit() and 1 <= int(value) <= 100, "The absence rate must be 1 to 100.")
                if key in ("scanner_baud", "modem_baud"):
                    need(value.isdigit(), "Speed must be a number like 9600.")
                if key in BOOL_KEYS:
                    value = "1" if value in ("1", "true", "True", "on") else "0"
                db.put(c, key, value)
            return self.send_json({"ok": True})
        if path == "/api/contact":
            if d.get("delete"):
                c.execute("DELETE FROM contacts WHERE id = ?", (int_or(d.get("id")),))
            else:
                phone = clean_phone(d.get("phone"), "Mobile number")
                need(phone, "Mobile number is required.")
                c.execute("INSERT INTO contacts(name, phone) VALUES(?, ?)", (clean_text(d.get("name"), "Name"), phone))
            return self.send_json({"ok": True})
        if path == "/api/sms/retry":
            c.execute("UPDATE sms_outbox SET status = 'queued', error = NULL, attempts = 0, next_try = NULL "
                      "WHERE status = 'failed' OR (status = 'queued' AND next_try IS NOT NULL)")
            return self.send_json({"ok": True})
        if path == "/api/sms/test":
            try:
                return self.send_json({"ok": True, "message": sms.send_test(c, str(d.get("phone") or ""))})
            except (sms.TemporaryError, sms.PermanentError) as exc:
                raise ApiError(400, str(exc))
        if path == "/api/backup":
            target = jobs.backup(c, State.db_path, State.backup_dir)
            return self.send_json({"ok": True, "file": target})
        if path == "/api/emergency/cancel":
            return self.send_json(cancel_emergency(c, role))
        raise ApiError(404, "Not found.")


def open_gate_window(url, data_dir):
    """Open the gate screen in its own full-screen window (Microsoft Edge app mode on Windows)."""
    candidates = []
    for env in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        root = os.environ.get(env)
        if root:
            candidates.append(os.path.join(root, "Microsoft", "Edge", "Application", "msedge.exe"))
            candidates.append(os.path.join(root, "Google", "Chrome", "Application", "chrome.exe"))
    candidates += [shutil.which("msedge") or "", shutil.which("chrome") or ""]
    for exe in candidates:
        if exe and os.path.isfile(exe):
            try:
                subprocess.Popen([exe, f"--app={url}", "--start-fullscreen",
                                  "--autoplay-policy=no-user-gesture-required",
                                  f"--user-data-dir={os.path.join(data_dir, 'browser')}"])
                return True
            except OSError:
                pass
    return webbrowser.open(url)


OLD_SCAN_DAYS = 7


def parse_amount(value):
    """A canteen amount as typed: "35", "25.50", "25,50", "1,000", "1,250.75" or "₱ 40". None if blank."""
    text = str(value if value is not None else "").replace("₱", "").replace("PHP", "").replace("php", "").strip().replace(" ", "")
    if not text:
        return None
    if "," in text and "." not in text and re.fullmatch(r"\d+,\d{1,2}", text):
        text = text.replace(",", ".")                 # 25,50 written with a decimal comma
    elif re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", text):
        text = text.replace(",", "")                  # 1,000 or 1,250.75: thousands commas
    try:
        amount = round(float(text), 2)
    except ValueError:
        raise ApiError(400, "The amount must be a number, like 35 or 25.50.")
    need(0 <= amount <= 100000 and amount == amount, "The amount is out of range.")
    return amount


def scan_time(value, now=None):
    """The time of a scan that a gate tablet saved while the network or the PC was down (milliseconds
    since 1970). Used when it is from the last OLD_SCAN_DAYS days and not in the future; otherwise
    None (= now). A scan from an earlier day is recorded on that day (see the /api/scan route)."""
    try:
        ms = int(value)
    except (TypeError, ValueError):
        return None
    now = now or datetime.now()
    when = datetime.fromtimestamp(ms / 1000)
    if when > now + timedelta(seconds=5) or (now.date() - when.date()).days > OLD_SCAN_DAYS \
            or now - when < timedelta(seconds=20):
        return None
    return when


def qr_svg(text):
    """A QR code as an SVG picture, or '' when the QR library is missing."""
    try:
        import segno
    except ImportError:
        return ""
    return segno.make(text, error="m").svg_inline(scale=5, border=2)


def lan_addresses(port):
    """The addresses other computers and phones on the school WiFi can use to open Bantay Tap."""
    found = []
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("10.255.255.255", 1))         # sends nothing; only picks the main network card
        found.append(probe.getsockname()[0])
        probe.close()
    except OSError:
        pass
    try:
        found += socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        pass
    out = []
    for ip in found:
        if ip.startswith("127.") or ip.startswith("169.254.") or ip in out:
            continue
        out.append(ip)
    return [f"http://{ip}:{port}" for ip in out]


def make_server(data_dir, port=8765, host="0.0.0.0"):
    os.makedirs(data_dir, exist_ok=True)
    State.data_dir = data_dir
    State.db_path = os.path.join(data_dir, "bantaytap.db")
    State.backup_dir = os.path.join(data_dir, "backups")
    db.init(State.db_path).close()
    State.server = ThreadingHTTPServer((host, port), Handler)
    return State.server


def stop_running(port, data_dir):
    """Ask a running copy to stop (used by the Start menu's "Stop Bantay Tap")."""
    try:
        with open(os.path.join(data_dir, "stop.key")) as f:
            key = f.read().strip()
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/local/stop", method="POST",
                                     data=json.dumps({"key": key}).encode(),
                                     headers={"Content-Type": "application/json"})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never via a proxy
        opener.open(req, timeout=5).read()
        return 0
    except Exception as exc:
        print(f"Could not stop Bantay Tap: {exc}")
        return 1


def main(argv=None):
    parser = argparse.ArgumentParser(description="Bantay Tap school attendance by Kleis Technology")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data", default=None, help="folder for the database and backups")
    parser.add_argument("--no-window", action="store_true", help="do not open the gate window")
    parser.add_argument("--stop", action="store_true", help="stop a running copy and exit")
    args = parser.parse_args(argv)
    data_dir = args.data or default_data_dir()
    if sys.stdout is None or sys.stderr is None:
        # started without a console window (pythonw or the installed app): keep messages in a log file
        try:
            os.makedirs(data_dir, exist_ok=True)
            log = open(os.path.join(data_dir, "bantaytap.log"), "a", encoding="utf-8", buffering=1)
            sys.stdout = sys.stdout or log
            sys.stderr = sys.stderr or log
        except OSError:
            pass
    if args.stop:
        return stop_running(args.port, data_dir)

    try:
        server = make_server(data_dir, args.port)
    except OSError:
        # most likely already running: just show the window
        if not args.no_window:
            open_gate_window(f"http://127.0.0.1:{args.port}/", data_dir)
        return 0
    State.stop_key = secrets.token_urlsafe(24)
    try:
        with open(os.path.join(data_dir, "stop.key"), "w") as f:
            f.write(State.stop_key)
    except OSError:
        pass
    jobs.Worker(State.db_path, State.backup_dir).start()
    State.serial = scanner.SerialReader(State.db_path, handle_serial_code)
    State.serial.start()
    cloud.Syncer(State.db_path).start()
    telegram.Worker(State.db_path).start()
    print(f"Bantay Tap {VERSION} by Kleis Technology is running. Gate screen: http://127.0.0.1:{args.port}/")
    print("Teachers open the dashboard at http://<this computer's IP address>:%d/app" % args.port)
    print("Library and canteen open http://<this computer's IP address>:%d/station" % args.port)
    print(f"Data folder: {data_dir}")
    print("Keep this window open. Close it to stop the system.")
    if not args.no_window:
        threading.Timer(0.8, open_gate_window, (f"http://127.0.0.1:{args.port}/", data_dir)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    State.serial.stop_flag.set()
    return 0


if __name__ == "__main__":
    sys.exit(main())
