"""Background work: sending texts, absent alerts, teacher counts, daily backup."""
import os
import sqlite3
import threading
import time
from datetime import datetime

from . import db, notify, reports, rules, sms

KEEP_BACKUPS = 30


def _once(conn, date, job, key):
    """True the first time this job runs for this key on this date."""
    cur = conn.execute("INSERT OR IGNORE INTO jobs_done(date, job, key) VALUES(?, ?, ?)",
                       (date, job, str(key)))
    return cur.rowcount == 1


def absent_alerts(conn, now=None):
    """After each profile's cutoff, text parents of students with no login, once per day.

    Nothing is sent on a day when no student in the school has scanned at all, because
    that is almost always a day without classes.
    """
    now = now or datetime.now()
    date = now.strftime("%Y-%m-%d")
    if conn.execute("SELECT COUNT(*) FROM attendance WHERE date = ?", (date,)).fetchone()[0] == 0:
        return 0
    t = now.hour * 60 + now.minute
    sent = 0
    for sec in reports.sections(conn):
        sched = rules.schedule_for(conn, sec["profile_id"], date)
        if not (rules.minutes(sched["absent_cutoff"]) <= t < sched["out_open"]):
            continue
        missing = conn.execute(
            "SELECT s.*, ? AS grade, ? AS section_name FROM students s "
            "WHERE s.section_id = ? AND s.active = 1 "
            "AND NOT EXISTS (SELECT 1 FROM attendance a WHERE a.student_id = s.id AND a.date = ?) "
            "AND NOT EXISTS (SELECT 1 FROM excuses e WHERE e.student_id = s.id AND e.date = ?)",
            (sec["grade"], sec["name"], sec["id"], date, date)).fetchall()
        if db.get(conn, "sms_absent") == "1":
            for s in missing:
                if _once(conn, date, "absent", s["id"]) and s["parent_phone"]:
                    body = sms.render(conn, "tpl_absent", name=rules.full_name(s),
                                      time=rules.nice_time(rules.hhmm(now)))
                    if sms.queue(conn, s["parent_phone"], body, "absent", 2, now):
                        sent += 1
        if db.get(conn, "sms_count") == "1":
            phones = notify.sms_phones(conn, sec["id"])
            if phones and _once(conn, date, "count", sec["id"]):
                c = reports.day(conn, date, sec["id"], now)[0]["counts"]
                body = sms.render(conn, "tpl_count", section=f"{sec['grade']} {sec['name']}",
                                  present=c["present"] + c["late"], late=c["late"],
                                  absent=c["absent"] + c["excused"],
                                  time=rules.nice_time(rules.hhmm(now)))
                for phone in phones:
                    sms.queue(conn, phone, body, "count", 4, now)
    return sent


def early_warning(conn, now=None):
    """Once a day, after the absent alert time, text each adviser the students in their
    section who newly reached the high-risk level. Each student is reported once per streak."""
    now = now or datetime.now()
    date = now.strftime("%Y-%m-%d")
    by_text = db.get(conn, "sms_warning") == "1"
    by_portal = db.get(conn, "notify_warning") == "1"          # portal + Telegram
    if now.hour < 9 or not (by_text or by_portal):
        return 0
    if not _once(conn, date, "warning", "run"):
        return 0
    found = reports.risk(conn, now=now)["students"]
    by_section = {}
    for s in found:
        if s["level"] != "high":
            continue
        key = f"{s['id']}:{s['streak']}:{s['last_seen']}"
        if not _once(conn, "-", "warning_student", key):
            continue
        by_section.setdefault(s["section_id"], []).append(s)
    sent = 0
    for sec_id, people in by_section.items():
        sec = conn.execute("SELECT * FROM sections WHERE id = ?", (sec_id,)).fetchone()
        if not sec:
            continue
        if by_portal:
            lines = "\n".join(f"- {p['name']}" + (f" ({p['streak']} school days absent in a row)" if p.get("streak") else "")
                              for p in people[:40])
            sent += notify.deliver(conn, notify.teachers_of(conn, sec_id), "warning",
                                   f"{sec['grade']} {sec['name']}: early warning",
                                   "These learners are at high risk of dropping out. Please follow up.\n" + lines, now)
        if not by_text:
            continue
        names = ", ".join(p["name"] for p in people[:6]) + (f" and {len(people) - 6} more" if len(people) > 6 else "")
        body = sms.render(conn, "tpl_warning", section=f"{sec['grade']} {sec['name']}", names=names)
        for phone in notify.sms_phones(conn, sec_id):
            if sms.queue(conn, phone, body, "warning", 4, now):
                sent += 1
    return sent


def backup(conn, db_path, backup_dir, now=None):
    """Copy the whole database to the backup folder. Returns the new file's path."""
    now = now or datetime.now()
    os.makedirs(backup_dir, exist_ok=True)
    target = os.path.join(backup_dir, f"bantaytap-{now:%Y-%m-%d-%H%M}.db")
    dest = sqlite3.connect(target)
    try:
        conn.backup(dest)
    finally:
        dest.close()
    files = sorted(f for f in os.listdir(backup_dir) if f.startswith("bantaytap-") and f.endswith(".db"))
    for old in files[:-KEEP_BACKUPS]:
        try:
            os.remove(os.path.join(backup_dir, old))
        except OSError:
            pass
    db.put(conn, "last_backup", now.strftime("%Y-%m-%d %H:%M"))
    return target


def daily_backup(conn, db_path, backup_dir, now=None):
    now = now or datetime.now()
    if now.hour >= 12 and _once(conn, now.strftime("%Y-%m-%d"), "backup", "daily"):
        return backup(conn, db_path, backup_dir, now)
    return None


class Worker(threading.Thread):
    def __init__(self, db_path, backup_dir, interval=10):
        super().__init__(daemon=True)
        self.db_path, self.backup_dir, self.interval = db_path, backup_dir, interval
        self.stop_flag = threading.Event()

    def run(self):
        conn = db.connect(self.db_path)
        while not self.stop_flag.is_set():
            try:
                absent_alerts(conn)
                notify.run(conn)
                early_warning(conn)
                sms.send_pending(conn)
                daily_backup(conn, self.db_path, self.backup_dir)
            except Exception as exc:  # keep the gate running whatever happens here
                try:
                    db.put(conn, "worker_last_error", f"{datetime.now():%Y-%m-%d %H:%M} {exc}")
                except Exception:
                    pass
            self.stop_flag.wait(self.interval)


KEEP_DELETE_BACKUPS = 20


def backup_before_delete(conn, backup_dir, now=None):
    """A copy made just before a learner is deleted, kept apart from the daily backups so a row of
    deletes never pushes those out. The newest KEEP_DELETE_BACKUPS are kept."""
    now = now or datetime.now()
    os.makedirs(backup_dir, exist_ok=True)
    target = os.path.join(backup_dir, f"before-delete-{now:%Y-%m-%d-%H%M%S}.db")
    dest = sqlite3.connect(target)
    try:
        conn.backup(dest)
    finally:
        dest.close()
    files = sorted(f for f in os.listdir(backup_dir) if f.startswith("before-delete-") and f.endswith(".db"))
    for old in files[:-KEEP_DELETE_BACKUPS]:
        try:
            os.remove(os.path.join(backup_dir, old))
        except OSError:
            pass
    return target

