"""Database: one SQLite file on the school computer.

init() creates a new database or upgrades an older one in place (new tables and columns are
added; nothing is removed), so a school can install a new version over an old one.
"""
import hashlib
import os
import secrets
import sqlite3
from datetime import datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS profiles (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE,
  in_open TEXT NOT NULL, late_after TEXT NOT NULL, absent_cutoff TEXT NOT NULL,
  out_start TEXT NOT NULL, grace_min INTEGER NOT NULL DEFAULT 15);
CREATE TABLE IF NOT EXISTS sections (
  id INTEGER PRIMARY KEY, grade TEXT NOT NULL, name TEXT NOT NULL,
  profile_id INTEGER NOT NULL REFERENCES profiles(id),
  adviser_name TEXT NOT NULL DEFAULT '', adviser_phone TEXT NOT NULL DEFAULT '',
  UNIQUE(grade, name));
CREATE TABLE IF NOT EXISTS students (
  id INTEGER PRIMARY KEY, student_no TEXT NOT NULL UNIQUE, code TEXT NOT NULL UNIQUE,
  last_name TEXT NOT NULL, first_name TEXT NOT NULL,
  section_id INTEGER NOT NULL REFERENCES sections(id),
  parent_name TEXT NOT NULL DEFAULT '', parent_phone TEXT NOT NULL DEFAULT '',
  active INTEGER NOT NULL DEFAULT 1, blocked INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS attendance (
  id INTEGER PRIMARY KEY, student_id INTEGER NOT NULL REFERENCES students(id),
  date TEXT NOT NULL, time_in TEXT NOT NULL, time_out TEXT,
  late INTEGER NOT NULL DEFAULT 0,
  in_method TEXT NOT NULL DEFAULT 'scan', out_method TEXT, out_reason TEXT,
  in_by TEXT NOT NULL DEFAULT '', out_by TEXT,
  UNIQUE(student_id, date));
CREATE TABLE IF NOT EXISTS excuses (
  student_id INTEGER NOT NULL REFERENCES students(id), date TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '', by TEXT NOT NULL DEFAULT '',
  PRIMARY KEY(student_id, date));
CREATE TABLE IF NOT EXISTS overrides (
  date TEXT NOT NULL, profile_id INTEGER NOT NULL REFERENCES profiles(id),
  out_start TEXT NOT NULL, PRIMARY KEY(date, profile_id));
CREATE TABLE IF NOT EXISTS sms_outbox (
  id INTEGER PRIMARY KEY, phone TEXT NOT NULL, body TEXT NOT NULL, kind TEXT NOT NULL,
  priority INTEGER NOT NULL DEFAULT 5, status TEXT NOT NULL DEFAULT 'queued',
  created_at TEXT NOT NULL, sent_at TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS contacts (id INTEGER PRIMARY KEY, name TEXT NOT NULL, phone TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS log (
  id INTEGER PRIMARY KEY, at TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS jobs_done (
  date TEXT NOT NULL, job TEXT NOT NULL, key TEXT NOT NULL, PRIMARY KEY(date, job, key));

CREATE TABLE IF NOT EXISTS guardians (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, relation TEXT NOT NULL DEFAULT '',
  phone TEXT NOT NULL DEFAULT '', code TEXT NOT NULL UNIQUE, active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS guardian_students (
  guardian_id INTEGER NOT NULL REFERENCES guardians(id) ON DELETE CASCADE,
  student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
  PRIMARY KEY(guardian_id, student_id));
CREATE TABLE IF NOT EXISTS pickups (
  id INTEGER PRIMARY KEY, guardian_id INTEGER NOT NULL REFERENCES guardians(id),
  student_id INTEGER NOT NULL REFERENCES students(id), date TEXT NOT NULL, time TEXT NOT NULL,
  by TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS staff (
  id INTEGER PRIMARY KEY, staff_no TEXT NOT NULL UNIQUE, code TEXT NOT NULL UNIQUE,
  last_name TEXT NOT NULL, first_name TEXT NOT NULL, position TEXT NOT NULL DEFAULT '',
  phone TEXT NOT NULL DEFAULT '', active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS staff_attendance (
  id INTEGER PRIMARY KEY, staff_id INTEGER NOT NULL REFERENCES staff(id),
  date TEXT NOT NULL, time_in TEXT NOT NULL, time_out TEXT, late INTEGER NOT NULL DEFAULT 0,
  UNIQUE(staff_id, date));
CREATE TABLE IF NOT EXISTS station_log (
  id INTEGER PRIMARY KEY, station TEXT NOT NULL, person_type TEXT NOT NULL,
  person_id INTEGER NOT NULL, date TEXT NOT NULL, time TEXT NOT NULL, action TEXT NOT NULL,
  amount REAL, note TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS holidays (date TEXT PRIMARY KEY, note TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE, name TEXT NOT NULL,
  email TEXT NOT NULL DEFAULT '', role TEXT NOT NULL DEFAULT 'teacher', sections TEXT NOT NULL DEFAULT '',
  pw_hash TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1, must_change INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL DEFAULT '', last_login TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS cloud_parts (part TEXT PRIMARY KEY, hash TEXT NOT NULL, uploaded_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL DEFAULT 0, role TEXT NOT NULL,
  name TEXT NOT NULL DEFAULT '', expires REAL NOT NULL, remote INTEGER NOT NULL DEFAULT 0);

CREATE INDEX IF NOT EXISTS idx_att_date ON attendance(date);
CREATE TABLE IF NOT EXISTS sms_devices (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, model TEXT NOT NULL DEFAULT '', token_hash TEXT NOT NULL,
  created_at TEXT NOT NULL, last_seen REAL NOT NULL DEFAULT 0, ip TEXT NOT NULL DEFAULT '',
  info TEXT NOT NULL DEFAULT '{}', active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS sms_sims (
  device_id INTEGER NOT NULL, slot INTEGER NOT NULL, carrier TEXT NOT NULL DEFAULT '',
  network TEXT NOT NULL DEFAULT '', present INTEGER NOT NULL DEFAULT 1, day TEXT NOT NULL DEFAULT '',
  sent_today INTEGER NOT NULL DEFAULT 0, failed_today INTEGER NOT NULL DEFAULT 0,
  fail_streak INTEGER NOT NULL DEFAULT 0, next_at REAL NOT NULL DEFAULT 0, paused_until REAL NOT NULL DEFAULT 0,
  paused_reason TEXT NOT NULL DEFAULT '', last_ok TEXT, last_error TEXT,
  PRIMARY KEY(device_id, slot));
CREATE TABLE IF NOT EXISTS notifications (
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, created_at TEXT NOT NULL, kind TEXT NOT NULL DEFAULT '',
  title TEXT NOT NULL, body TEXT NOT NULL DEFAULT '', read_at TEXT);
CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id, id);
CREATE TABLE IF NOT EXISTS tg_outbox (
  id INTEGER PRIMARY KEY, chat_id TEXT NOT NULL, text TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'queued',
  attempts INTEGER NOT NULL DEFAULT 0, next_try TEXT, created_at TEXT NOT NULL, sent_at TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS gate_devices (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, token_hash TEXT NOT NULL, created_at TEXT NOT NULL,
  created_by TEXT NOT NULL DEFAULT '', last_seen REAL NOT NULL DEFAULT 0, ip TEXT NOT NULL DEFAULT '',
  active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS sms_sticky (
  phone TEXT PRIMARY KEY, device_id INTEGER NOT NULL, slot INTEGER NOT NULL, since TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS idx_sms_status ON sms_outbox(status, priority, id);
CREATE INDEX IF NOT EXISTS idx_station ON station_log(station, date);
CREATE INDEX IF NOT EXISTS idx_staff_att ON staff_attendance(date);
"""

# Columns added after version 0.1.0: (table, column, definition)
COLUMNS = [
    ("students", "middle_name", "TEXT NOT NULL DEFAULT ''"),
    ("students", "sex", "TEXT NOT NULL DEFAULT ''"),                 # M or F (needed for SF2)
    ("students", "status", "TEXT NOT NULL DEFAULT 'enrolled'"),      # enrolled|dropped|transferred_out|graduated
    ("students", "status_date", "TEXT NOT NULL DEFAULT ''"),
    ("students", "status_reason", "TEXT NOT NULL DEFAULT ''"),
    ("students", "enrolled_on", "TEXT NOT NULL DEFAULT ''"),
    ("students", "transferred_in", "INTEGER NOT NULL DEFAULT 0"),
    ("students", "pickup_required", "INTEGER NOT NULL DEFAULT 0"),
    ("profiles", "lunch_enabled", "INTEGER NOT NULL DEFAULT 0"),
    ("profiles", "noout_check", "TEXT NOT NULL DEFAULT ''"),   # no tap-out check time; blank = dismissal + noout_after
    ("profiles", "lunch_out", "TEXT NOT NULL DEFAULT '11:30'"),
    ("profiles", "lunch_in", "TEXT NOT NULL DEFAULT '13:00'"),
    ("attendance", "lunch_out", "TEXT"),
    ("attendance", "lunch_in", "TEXT"),
    ("attendance", "lunch_late", "INTEGER NOT NULL DEFAULT 0"),
    ("attendance", "picked_up_by", "TEXT"),
    # the adviser confirmed the afternoon (forgot to tap out, or an approved early exit), so SF2
    # does not shade the lower half; note says which, by says who
    ("attendance", "pm_ok", "INTEGER NOT NULL DEFAULT 0"),
    ("attendance", "pm_ok_note", "TEXT NOT NULL DEFAULT ''"),
    ("attendance", "pm_ok_by", "TEXT NOT NULL DEFAULT ''"),
    ("sms_outbox", "attempts", "INTEGER NOT NULL DEFAULT 0"),
    ("sms_outbox", "next_try", "TEXT"),
    ("sms_outbox", "channel", "TEXT"),
    ("users", "gate_pin", "TEXT NOT NULL DEFAULT ''"),     # personal PIN for guard actions at the gate
    ("sms_outbox", "sent_by", "TEXT NOT NULL DEFAULT ''"),   # who wrote an announcement
    ("users", "cloud_hash", "TEXT NOT NULL DEFAULT ''"),     # password check for the online copy
    ("users", "tg_chat_id", "TEXT NOT NULL DEFAULT ''"),     # the teacher's Telegram chat with the school's bot
    ("users", "tg_name", "TEXT NOT NULL DEFAULT ''"),
    ("users", "tg_code", "TEXT NOT NULL DEFAULT ''"),        # one-time code of the Connect Telegram link
    ("users", "tg_code_expires", "REAL NOT NULL DEFAULT 0"),
    ("users", "notify_tg", "INTEGER NOT NULL DEFAULT 1"),    # (not used: Telegram always gets the messages)
    ("users", "phone", "TEXT NOT NULL DEFAULT ''"),          # the teacher's mobile, for texts
    ("users", "sms_on", "INTEGER NOT NULL DEFAULT 0"),       # also send this teacher's notifications by text
    # which of the teacher's sections are their advisory ('*' = all of them, as before 0.8.0); the
    # others are subject classes. subject = what they teach there, for the message label
    ("users", "advisory", "TEXT NOT NULL DEFAULT '*'"),
    ("users", "subject", "TEXT NOT NULL DEFAULT ''"),
    ("sms_outbox", "device_id", "INTEGER"),                  # the phone sending it (Bantay Tap SMS app)
    ("sms_outbox", "sim_slot", "INTEGER"),
    ("sms_outbox", "claimed_at", "REAL"),
]

DEFAULTS = {
    # teachers: notifications in the portal and on Telegram
    "tg_token": "",                  # the school's bot, from @BotFather
    "tg_bot": "",
    "tg_offset": "0",
    "tg_error": "",
    "notify_morning": "1",           # the count after the absent cutoff
    "notify_absent_names": "1",      # ...with the absent learners' names
    "notify_dismissal": "1",         # who did not time out, after dismissal
    "notify_warning": "1",           # early warning (high dropout risk) to the section's teachers
    "noout_after": "30",             # minutes after dismissal for the time-out check (schedules without their own time)
    "notify_lunch": "1",             # teachers get a lunch check after the back-by time (lunch taps are not texted)
    "sms_noout": "1",                # text parents when their child did not time out
    "sms_absent_day": "1",           # after dismissal: text parents when their child was absent all day
    "sms_noout_teacher": "1",        # text the no time-out list to teachers who get texts
    "tpl_noout_teacher": "{school} {section}: {count} did not tap out today (dismissal {dismissal}): {names}. Please contact their parents.",
    "tpl_noout": "{school}: {name} tapped in at {time} but did not tap out at dismissal. Your child may have missed the afternoon or forgot to tap out. Please contact the adviser.",
    # sending through the Bantay Tap SMS app on Android phones and tablets
    "sms_gap_min": "7",              # seconds between texts on one SIM, when many are waiting
    "sms_gap_max": "12",             # ... and when few are waiting
    "sms_daily_limit": "600",        # texts per SIM per day (emergencies go over it)
    "sms_pause_after": "5",          # failed texts in a row before a SIM is paused for 30 minutes
    "sms_sticky": "1",               # each parent always gets texts from the same SIM, parents split evenly
    "sms_netmatch": "1",             # send from a SIM on the parent's network when one is free
    "sms_quiet_start": "19:00",      # quiet hours: only emergency texts (every sending mode)
    "sms_quiet_end": "05:30",
    "sms_phone_fallback": "",        # '' | semaphore | http | modem when the phones cannot keep up
    "sms_phone_fallback_after": "10",  # minutes a text may wait before the backup sends it
    "school_name": "",
    "school_address": "",
    "school_id": "",
    "school_year": "",
    "school_head": "",
    "emergency_contact": "",
    # text messages
    "sms_mode": "simulate",          # simulate | semaphore | http | modem
    "sms_sender": "",                # sender name shown on the parent's phone (online services)
    "sms_fallback": "",              # '' or 'modem': use the SIM when the online service cannot be reached
    "semaphore_apikey": "",
    "http_url": "",
    "http_method": "POST",
    "http_format": "form",           # form | json
    "http_body": "apikey={apikey}&number={phone}&message={message}&sendername={sender}",
    "http_headers": "",
    "http_apikey": "",
    "modem_port": "COM3",
    "modem_baud": "115200",
    "sms_in": "1", "sms_late": "1", "sms_out": "1", "sms_absent": "1", "sms_count": "1",
    "sms_lunch": "0", "sms_pickup": "1", "sms_warning": "1",
    # optional features, all off until the admin turns them on in Settings > Features
    "feature_pickup": "0", "feature_staff": "0", "feature_library": "0", "feature_canteen": "0",
    # scanners
    "scanner_serial": "0",           # 1 = also read scanners that appear as a COM port
    "scanner_port": "auto",
    "scanner_baud": "9600",
    # staff
    "staff_late_after": "07:45",
    "public_url": "",
    "cloud_url": "",                 # online copy, e.g. https://online.example.com/sinhs
    "cloud_token": "",
    "teacher_messages": "1",         # teachers may text the parents of their own sections
    "teacher_msg_limit": "3",        # announcements per teacher per day
    # early warning thresholds
    "warn_streak": "3",              # consecutive absences
    "warn_rate": "20",               # percent absent in the last 20 school days
    "warn_late": "5",                # late arrivals in the last 20 school days
    # message wording
    "tpl_in": "{school}: {name} arrived at school at {time}.",
    "tpl_late": "{school}: {name} arrived LATE at {time}.",
    "tpl_out": "{school}: {name} left school at {time}.",
    "tpl_pm_only": "{school}: {name} had no morning tap-in today and tapped out at {time}. Recorded as present in the afternoon only.",
    "tpl_early": "{school}: {name} left school early at {time}. Reason: {reason}.",
    "tpl_absent": "{school}: {name} has not tapped in as of {time} and is marked absent this morning. Please contact the adviser.",
    "tpl_absent_day": "{school}: {name} did not tap in or out today and is marked absent the whole day. Please contact the adviser.",
    "tpl_count": "{school} {section}: {present} present ({late} late), {absent} absent as of {time}.",
    "tpl_lunch_out": "{school}: {name} went out for lunch at {time}.",
    "tpl_lunch_in": "{school}: {name} is back from lunch at {time}.",
    "tpl_pickup": "{school}: {name} was picked up by {guardian} at {time}.",
    "tpl_warning": "{school} early warning for {section}: {names}. Please follow up.",
    "tpl_emergency": "EMERGENCY at {school}, {address}. Please respond. Contact: {contact}.",
    "tpl_false_alarm": "FALSE ALARM at {school}. No response needed.",
    "tpl_parents_emergency": "{school}: There is an emergency at the school. Please wait for further advice.",
}

ROLES = ("admin", "teacher", "guard", "station")
ROLE_LABELS = {"admin": "Admin", "teacher": "Teacher", "guard": "Guard", "station": "Library or canteen staff"}


def connect(path):
    """Open the database. Each thread should use its own connection."""
    conn = sqlite3.connect(path, timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


# Which section each learner was in, and from when to when, so a past month's SF2 and monthly
# sheet list the learners who were in that section then, even after a transfer or a year-end move.
# A period covers start_date <= day < end_date ('' = no limit). The first period of a learner has no
# start. Triggers keep this up to date whenever a learner's section changes, from any screen.
# kind of a period: 'start' (first), 'transfer' (moved during the year), 'move' (year-end move).
SECTION_HISTORY = """
CREATE TABLE IF NOT EXISTS section_history (
  id INTEGER PRIMARY KEY, student_id INTEGER NOT NULL, section_id INTEGER NOT NULL,
  start_date TEXT NOT NULL DEFAULT '', end_date TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL DEFAULT 'start');
CREATE INDEX IF NOT EXISTS idx_section_history ON section_history(section_id, student_id);
CREATE INDEX IF NOT EXISTS idx_section_history_student ON section_history(student_id);
CREATE TRIGGER IF NOT EXISTS trg_section_new AFTER INSERT ON students BEGIN
  INSERT INTO section_history(student_id, section_id, start_date, end_date, kind)
  VALUES(NEW.id, NEW.section_id, '', '', 'start');
END;
CREATE TRIGGER IF NOT EXISTS trg_section_change AFTER UPDATE OF section_id ON students
WHEN OLD.section_id IS NOT NEW.section_id BEGIN
  UPDATE section_history SET end_date = date('now', 'localtime')
    WHERE student_id = NEW.id AND end_date = '';
  DELETE FROM section_history
    WHERE student_id = NEW.id AND start_date <> '' AND start_date >= end_date AND end_date <> '';
  INSERT INTO section_history(student_id, section_id, start_date, end_date, kind)
  VALUES(NEW.id, NEW.section_id, date('now', 'localtime'), '', 'transfer');
END;
CREATE TRIGGER IF NOT EXISTS trg_section_gone AFTER DELETE ON students BEGIN
  DELETE FROM section_history WHERE student_id = OLD.id;
END;
"""


def _columns(conn, table):
    return {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}


def init(path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = connect(path)
    conn.executescript(SCHEMA)
    for table, column, definition in COLUMNS:
        if column not in _columns(conn, table):
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_sms_next ON sms_outbox(status, next_try)")
    conn.executescript(SECTION_HISTORY)
    # every learner has an open period in their current section (learners from before 0.7.0 too)
    conn.execute("INSERT INTO section_history(student_id, section_id, start_date, end_date, kind) "
                 "SELECT id, section_id, '', '', 'start' FROM students "
                 "WHERE id NOT IN (SELECT student_id FROM section_history WHERE end_date = '')")
    # before 0.8.2 one switch (sms_in) covered on-time and late arrivals: keep a school's choice
    if conn.execute("SELECT 1 FROM settings WHERE key = 'sms_late'").fetchone() is None:
        old = conn.execute("SELECT value FROM settings WHERE key = 'sms_in'").fetchone()
        if old is not None:
            conn.execute("INSERT INTO settings(key, value) VALUES('sms_late', ?)", (old["value"],))
    for k, v in DEFAULTS.items():
        conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES(?, ?)", (k, v))
    if conn.execute("SELECT COUNT(*) FROM profiles").fetchone()[0] == 0:
        conn.execute(
            "INSERT INTO profiles(name, in_open, late_after, absent_cutoff, out_start, grace_min) "
            "VALUES('Regular', '05:30', '07:30', '08:00', '16:00', 15)")
    return conn


FEATURES = ("pickup", "staff", "library", "canteen")


def feature(conn, name):
    return get(conn, "feature_" + name) == "1"


def features(conn):
    return {f: feature(conn, f) for f in FEATURES}


def get(conn, key, default=""):
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def put(conn, key, value):
    conn.execute(
        "INSERT INTO settings(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))


def add_log(conn, actor, action, detail="", now=None):
    at = (now or datetime.now()).strftime("%Y-%m-%d %H:%M:%S")
    conn.execute("INSERT INTO log(at, actor, action, detail) VALUES(?, ?, ?, ?)",
                 (at, actor, action, detail))


def hash_pin(pin, salt=None):
    salt = salt or secrets.token_hex(8)
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode(), salt.encode(), 100_000).hex()
    return salt + "$" + digest


def check_pin(pin, stored):
    if not stored or "$" not in stored:
        return False
    salt = stored.split("$", 1)[0]
    return secrets.compare_digest(hash_pin(pin, salt), stored)


def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 200_000).hex()
    return "p2$" + salt + "$" + digest


def check_password(password, stored):
    parts = (stored or "").split("$")
    if len(parts) != 3 or parts[0] != "p2":
        return False
    return secrets.compare_digest(hash_password(password, parts[1]), stored)


def user_sections(user):
    """Section ids a teacher account may see. Admin accounts see everything (None)."""
    if user["role"] == "admin":
        return None
    return {int(x) for x in (user["sections"] or "").split(",") if x.strip().isdigit()}


def user_advisory(user):
    """The teacher's advisory section ids (a subset of user_sections). The rest are subject classes."""
    secs = user_sections(user)
    if secs is None:
        return None
    adv = user["advisory"] if "advisory" in user.keys() else "*"
    if (adv or "").strip() == "*":
        return set(secs)
    return {int(x) for x in adv.split(",") if x.strip().isdigit()} & secs


def code_owner(conn, code, skip=None):
    """Who already uses this ID code: ('student'|'guardian'|'staff', id) or None.

    skip=('student', 5) ignores that record, for edits."""
    code = (code or "").strip()
    for kind, table in (("student", "students"), ("guardian", "guardians"), ("staff", "staff")):
        row = conn.execute(f"SELECT id FROM {table} WHERE code = ? COLLATE NOCASE", (code,)).fetchone()
        if row and (kind, row["id"]) != skip:
            return kind, row["id"]
    return None
