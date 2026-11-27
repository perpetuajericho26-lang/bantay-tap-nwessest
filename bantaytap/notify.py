"""Notifications for teachers (in their portal, and on Telegram), and the no time-out check.

Twice a school day, for each section:
  1. After the absent cutoff: the count (present, late, absent, excused) to the section's teachers,
     with the names of the absent learners (up to 15, then "+N more").
  2. Some minutes after dismissal: who tapped in but did not tap out, to the teachers, and a text
     to each of those learners' parents, so a learner who missed the afternoon is noticed the same
     day. Advisers also see early exits waiting for their approval.
A teacher's advisory sections come one message each ("ADVISORY · ..."); their subject classes
come together in one message labeled with their subject.
The admin gets one school-wide message for each. Each message is sent once per day.
Nothing is sent on a day when nobody scanned at all (no classes).
"""
from datetime import datetime

from . import db, reports, rules, sms, telegram


def _once(conn, date, job, key):
    return conn.execute("INSERT OR IGNORE INTO jobs_done(date, job, key) VALUES(?, ?, ?)",
                        (date, job, str(key))).rowcount == 1


def _school_day(conn, date):
    return conn.execute("SELECT COUNT(*) FROM attendance WHERE date = ?", (date,)).fetchone()[0] > 0


def teachers_of(conn, section_id):
    out = []
    for u in conn.execute("SELECT * FROM users WHERE active = 1 AND role = 'teacher'"):
        if section_id in (db.user_sections(u) or set()):
            out.append(u)
    return out


def admins(conn):
    return conn.execute("SELECT * FROM users WHERE active = 1 AND role = 'admin'").fetchall()


def deliver(conn, users, kind, title, body, now=None):
    """Save a portal notification for each user, and send it on Telegram to those connected."""
    now = now or datetime.now()
    stamp = now.strftime("%Y-%m-%d %H:%M:%S")
    tg = bool(telegram.token(conn))
    n = 0
    for u in users:
        conn.execute("INSERT INTO notifications(user_id, created_at, kind, title, body) VALUES(?, ?, ?, ?, ?)",
                     (u["id"], stamp, kind, title, body))
        if tg and u["tg_chat_id"]:
            telegram.queue(conn, u["tg_chat_id"], f"{title}\n{body}", now)
        n += 1
    return n


def sms_phones(conn, section_id):
    """Who gets this section's texts: the section's advisers (teacher accounts with this section as
    their advisory) with "send by text" on and a mobile number. Subject teachers get Telegram and
    the portal only. A section with no adviser account yet uses the adviser's number in Sections."""
    teachers = [u for u in teachers_of(conn, section_id) if section_id in (db.user_advisory(u) or set())]
    if teachers:
        return [sms.normalize_phone(u["phone"]) for u in teachers if u["sms_on"] and sms.normalize_phone(u["phone"])]
    sec = conn.execute("SELECT adviser_phone FROM sections WHERE id = ?", (section_id,)).fetchone()
    return [sec["adviser_phone"]] if sec and sec["adviser_phone"] else []


def _label(sec):
    return f"{sec['grade']} {sec['name']}"


def _when(now):
    return now.strftime("%a %b %d").replace(" 0", " ")


NAMES_MAX = 15


def absent_names(sec, limit=NAMES_MAX):
    """The section's absent learners as "Last, First" lines, at most `limit`, then "+N more"."""
    names = [st["name"] for st in sec.get("students", []) if st["status"] == "absent"]
    if not names:
        return ""
    lines = [f"{i}. {n}" for i, n in enumerate(names[:limit], 1)]
    if len(names) > limit:
        lines.append(f"+{len(names) - limit} more (see the portal)")
    return "\n".join(lines)


def _sections_with_students(conn, date, now):
    return [s for s in reports.day(conn, date, None, now) if s["total"]]


# ---------- who gets what ----------
# A teacher's sections are either their advisory (each one gets its own message, labeled
# "ADVISORY") or subject classes (grouped into one message, labeled with the subject they teach),
# so a teacher who advises Rizal and teaches English in three other sections is not confused.

def _teachers(conn):
    return conn.execute("SELECT * FROM users WHERE active = 1 AND role = 'teacher' ORDER BY id").fetchall()


def _roles(u):
    mine = db.user_sections(u) or set()
    adv = db.user_advisory(u) or set()
    return adv, mine - adv


def _subject_head(u):
    subj = (u["subject"] or "").strip()
    return (subj.upper() if subj else "SUBJECT CLASSES") + " · Your subject classes"


def _send_by_role(conn, kind, job, date, due, full, short, when_title, now, tail=""):
    """Advisory sections one by one, subject classes grouped, each once per teacher and day."""
    sent = 0
    order = list(due)
    for u in _teachers(conn):
        adv, subj = _roles(u)
        for sid in order:
            if sid in adv and _once(conn, date, job, f"{u['id']}:{sid}"):
                title, body = full(due[sid])
                sent += deliver(conn, [u], kind, "ADVISORY · " + title, body, now)
        group = [sid for sid in order if sid in subj and _once(conn, date, job, f"{u['id']}:{sid}")]
        if group:
            body = "\n\n".join(short(due[sid]) for sid in group) + tail
            sent += deliver(conn, [u], kind, f"{_subject_head(u)}: {when_title}", body, now)
    return sent


# ---------- 1. the count after the absent cutoff ----------

def _names_inline(sec, limit=10):
    names = [st["name"] for st in sec.get("students", []) if st["status"] == "absent"]
    out = "; ".join(names[:limit])
    return out + (f" +{len(names) - limit} more" if len(names) > limit else "")


def morning_counts(conn, now=None):
    now = now or datetime.now()
    date = now.strftime("%Y-%m-%d")
    if db.get(conn, "notify_morning") != "1" or not _school_day(conn, date):
        return 0
    t = now.hour * 60 + now.minute
    secs = _sections_with_students(conn, date, now)
    names_on = db.get(conn, "notify_absent_names") != "0"
    due = {}
    for sec in secs:
        sched = rules.schedule_for(conn, conn.execute("SELECT profile_id FROM sections WHERE id = ?",
                                                      (sec["id"],)).fetchone()["profile_id"], date)
        if t >= rules.minutes(sched["absent_cutoff"]):
            due[sec["id"]] = sec
    as_of = f"As of {rules.nice_time(rules.hhmm(now))}"

    def full(sec):
        c = sec["counts"]
        body = (f"Present: {c['present'] + c['late']} (late: {c['late']})\n"
                f"Absent: {c['absent']}" + (f"\nExcused: {c['excused']}" if c["excused"] else "") +
                f"\nTotal: {sec['total']} learners\n{as_of}")
        if c["absent"] and names_on:
            body += "\n\nAbsent learners:\n" + absent_names(sec)
        return f"{_label(sec)}: attendance {_when(now)}", body

    def short(sec):
        c = sec["counts"]
        line = f"{_label(sec)}: {c['present'] + c['late']} present ({c['late']} late), {c['absent']} absent"
        if c["absent"] and names_on:
            line += "\nAbsent: " + _names_inline(sec)
        return line

    sent = _send_by_role(conn, "count", "n_morning", date, due, full, short,
                         f"attendance {_when(now)}", now, "\n\n" + as_of) if due else 0
    if secs and len(due) == len(secs) and _once(conn, date, "n_morning", "school"):
        lines, tot = [], {"p": 0, "l": 0, "a": 0, "e": 0, "n": 0}
        for sec in secs:
            c = sec["counts"]
            tot["p"] += c["present"] + c["late"]
            tot["l"] += c["late"]
            tot["a"] += c["absent"]
            tot["e"] += c["excused"]
            tot["n"] += sec["total"]
            lines.append(f"{_label(sec)}: {c['present'] + c['late']} present ({c['late']} late), {c['absent']} absent")
        body = (f"Present: {tot['p']} (late: {tot['l']})\nAbsent: {tot['a']}" +
                (f"\nExcused: {tot['e']}" if tot["e"] else "") + f"\nTotal: {tot['n']} learners\n\n" + "\n".join(lines[:40]))
        sent += deliver(conn, admins(conn), "count", f"Whole school: attendance {_when(now)}", body, now)
    return sent


# ---------- 2. who did not tap out ----------

def _no_out(conn, section_id, date):
    return conn.execute(
        "SELECT s.*, a.time_in, a.lunch_out, a.lunch_in FROM attendance a JOIN students s ON s.id = a.student_id "
        "WHERE a.date = ? AND s.section_id = ? AND s.active = 1 AND a.time_out IS NULL AND a.pm_ok = 0 "
        "AND NOT EXISTS (SELECT 1 FROM excuses e WHERE e.student_id = s.id AND e.date = a.date) "
        "ORDER BY s.last_name, s.first_name", (date, section_id)).fetchall()


def _early(conn, section_id, date):
    return conn.execute(
        "SELECT s.*, a.time_out, a.out_reason FROM attendance a JOIN students s ON s.id = a.student_id "
        "WHERE a.date = ? AND s.section_id = ? AND s.active = 1 AND a.out_method = 'early' AND a.pm_ok = 0 "
        "ORDER BY s.last_name, s.first_name", (date, section_id)).fetchall()


def _why(r):
    if r["lunch_out"] and not r["lunch_in"]:
        return f"went out for lunch at {rules.nice_time(r['lunch_out'])} and did not come back"
    return f"tapped in {rules.nice_time(r['time_in'])}"


def dismissal_check(conn, now=None):
    now = now or datetime.now()
    date = now.strftime("%Y-%m-%d")
    teachers_on = db.get(conn, "notify_dismissal") == "1"
    parents_on = db.get(conn, "sms_noout") == "1"
    absent_on = db.get(conn, "sms_absent_day") == "1"
    if not (teachers_on or parents_on or absent_on) or not _school_day(conn, date):
        return 0
    t = now.hour * 60 + now.minute
    secs = _sections_with_students(conn, date, now)
    due, sent, school = {}, 0, []
    for sec in secs:
        sched = rules.schedule_for(conn, conn.execute("SELECT profile_id FROM sections WHERE id = ?",
                                                      (sec["id"],)).fetchone()["profile_id"], date)
        if t < sched["check_min"]:
            continue
        missing = _no_out(conn, sec["id"], date)
        early = _early(conn, sec["id"], date)
        timed_in = sum(1 for s in sec["students"] if s["time_in"])
        dismissal = rules.nice_time(sched["out_start"])
        due[sec["id"]] = {"sec": sec, "missing": missing, "early": early, "in": timed_in, "dismissal": dismissal}
        school.append((sec, timed_in, missing))
        if teachers_on and missing and db.get(conn, "sms_noout_teacher") == "1" and \
                _once(conn, date, "n_dismissal_sms", sec["id"]):
            names = ", ".join(f"{r['first_name']} {r['last_name']}" for r in missing[:8]) + \
                (f" and {len(missing) - 8} more" if len(missing) > 8 else "")
            text = sms.render(conn, "tpl_noout_teacher", section=_label(sec), count=len(missing),
                              dismissal=dismissal, names=names)
            for phone in sms_phones(conn, sec["id"]):
                sms.queue(conn, phone, text, "noout_teacher", 4, now)
        if absent_on:
            for r in conn.execute(
                    "SELECT s.* FROM students s WHERE s.section_id = ? AND s.active = 1 "
                    "AND NOT EXISTS (SELECT 1 FROM attendance a WHERE a.student_id = s.id AND a.date = ?) "
                    "AND NOT EXISTS (SELECT 1 FROM excuses e WHERE e.student_id = s.id AND e.date = ?)",
                    (sec["id"], date, date)):
                if r["parent_phone"] and _once(conn, date, "absent_day_sms", r["id"]):
                    if sms.queue(conn, r["parent_phone"], sms.render(conn, "tpl_absent_day", name=rules.full_name(r)),
                                 "absent_day", 3, now):
                        sent += 1
        if parents_on:
            for r in missing:
                if r["parent_phone"] and _once(conn, date, "noout_sms", r["id"]):
                    text = sms.render(conn, "tpl_noout", name=rules.full_name(r),
                                      time=rules.nice_time(r["time_in"]), dismissal=dismissal)
                    if sms.queue(conn, r["parent_phone"], text, "noout", 3, now):
                        sent += 1

    def full(d):
        missing, early = d["missing"], d["early"]
        body = (f"Tapped in today: {d['in']}\nTapped out: {d['in'] - len(missing)}\n"
                f"Did not tap out: {len(missing)}")
        if missing:
            body += "\n" + "\n".join(f"- {r['last_name']}, {r['first_name']} ({_why(r)})" for r in missing[:40])
            if len(missing) > 40:
                body += f"\n...and {len(missing) - 40} more"
            body += ("\n\nThey may have missed the afternoon, or forgot to tap out. Please contact their "
                     "parents. If one was in class and forgot, mark it in the portal (Today).")
        if early:
            body += "\n\nLeft early (approve in the portal if allowed):\n" + "\n".join(
                f"- {r['last_name']}, {r['first_name']} ({rules.nice_time(r['time_out'])}"
                + (f": {r['out_reason']}" if r["out_reason"] else "") + ")" for r in early[:20])
        return f"{_label(d['sec'])}: dismissal check ({d['dismissal']})", body

    def short(d):
        missing = d["missing"]
        if not missing:
            return f"{_label(d['sec'])}: everyone who came in tapped out"
        return (f"{_label(d['sec'])}: {len(missing)} did not tap out\n" +
                "; ".join(f"{r['last_name']}, {r['first_name']}" for r in missing[:10]) +
                (f" +{len(missing) - 10} more" if len(missing) > 10 else ""))

    if teachers_on and due:
        sent += _send_by_role(conn, "no_timeout", "n_dismissal", date, due, full, short,
                              f"dismissal check {_when(now)}", now,
                              "\n\nThe adviser follows up with the parents.")
    if teachers_on and secs and len(due) == len(secs) and _once(conn, date, "n_dismissal", "school"):
        total_missing = sum(len(m) for _, _, m in school)
        lines = [f"{_label(sec)}: {len(m)} of {ti} did not tap out" for sec, ti, m in school if m]
        body = (f"Did not tap out: {total_missing} learner{'s' if total_missing != 1 else ''}" +
                ("\n\n" + "\n".join(lines[:40]) if lines else "\nEveryone who came in tapped out."))
        sent += deliver(conn, admins(conn), "no_timeout", f"Whole school: dismissal check {_when(now)}", body, now)
    return sent


# ---------- 3. lunch check, for teachers only (lunch taps are never texted to parents) ----------

def lunch_check(conn, now=None):
    now = now or datetime.now()
    date = now.strftime("%Y-%m-%d")
    if db.get(conn, "notify_lunch") == "0" or not _school_day(conn, date):
        return 0
    t = now.hour * 60 + now.minute
    due = {}
    for sec in conn.execute("SELECT * FROM sections ORDER BY grade, name").fetchall():
        sched = rules.schedule_for(conn, sec["profile_id"], date)
        if not sched["lunch"] or t < rules.minutes(sched["lunch_in"]) or t >= sched["out_open"]:
            continue
        rows = conn.execute(
            "SELECT s.last_name, s.first_name, a.lunch_out, a.lunch_in, a.lunch_late FROM attendance a "
            "JOIN students s ON s.id = a.student_id WHERE a.date = ? AND s.section_id = ? AND s.active = 1 "
            "AND a.lunch_out IS NOT NULL ORDER BY s.last_name, s.first_name", (date, sec["id"])).fetchall()
        out = [r for r in rows if not r["lunch_in"]]
        late = [r for r in rows if r["lunch_in"] and r["lunch_late"]]
        if not (out or late):
            continue
        due[sec["id"]] = {"sec": sec, "went": len(rows), "out": out, "late": late,
                          "back_by": rules.nice_time(sched["lunch_in"])}
    if not due:
        return 0

    def names(rs, limit=30):
        return "\n".join(f"- {r['last_name']}, {r['first_name']}" for r in rs[:limit]) + \
            (f"\n...and {len(rs) - limit} more" if len(rs) > limit else "")

    def full(d):
        body = f"Went out for lunch: {d['went']}\nNot back yet: {len(d['out'])}\nBack late: {len(d['late'])}"
        if d["out"]:
            body += "\n\nNot back yet:\n" + names(d["out"])
        if d["late"]:
            body += "\n\nBack late:\n" + "\n".join(
                f"- {r['last_name']}, {r['first_name']} ({rules.nice_time(r['lunch_in'])})" for r in d["late"][:30])
        return f"{_label(d['sec'])}: lunch check (back by {d['back_by']})", body

    def short(d):
        return (f"{_label(d['sec'])}: {len(d['out'])} not back from lunch" +
                ("\n" + "; ".join(f"{r['last_name']}, {r['first_name']}" for r in d["out"][:10]) if d["out"] else "") +
                (f"\n{len(d['late'])} back late" if d["late"] else ""))

    return _send_by_role(conn, "lunch", "n_lunch", date, due, full, short, f"lunch check {_when(now)}", now)


def run(conn, now=None):
    return morning_counts(conn, now) + lunch_check(conn, now) + dismissal_check(conn, now)
