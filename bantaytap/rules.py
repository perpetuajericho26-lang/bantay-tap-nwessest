"""Scan rules.

A code read at the gate can belong to a student, a guardian's pickup card or a staff member.
Students: one login and one logout a day, an optional lunch break out and back in, time windows
per schedule profile. Guardians: release their linked students at dismissal. Staff: in and out.
Library and canteen stations use station_scan().
"""
import re
from datetime import datetime, timedelta

from . import db, sms

DUPLICATE_SECONDS = 5
CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def hhmm(t):
    return t.strftime("%H:%M")


def minutes(text):
    h, m = text.split(":")[:2]
    return int(h) * 60 + int(m)


def nice_time(text):
    """'16:05' -> '4:05 PM'"""
    return datetime.strptime(text[:5], "%H:%M").strftime("%I:%M %p").lstrip("0")


def clean_code(code):
    """What a scanner sends, without control characters, spaces at the ends or a ']C0' style
    symbology prefix that some scanners add."""
    code = CONTROL.sub("", str(code or "")).strip()
    if re.match(r"^\][A-Za-z]\d", code):
        code = code[3:]
    return code[:64]


def _lookup(conn, table, code):
    """Find a code exactly (ignoring case), then ignoring leading zeros, which RFID readers
    often add or drop."""
    row = conn.execute(f"SELECT id FROM {table} WHERE code = ? COLLATE NOCASE", (code,)).fetchone()
    bare = code.lstrip("0")
    if row is None and bare:
        row = conn.execute(
            f"SELECT id FROM {table} WHERE ltrim(code, '0') = ? COLLATE NOCASE", (bare,)).fetchone()
    return row["id"] if row else None


def identify(conn, code):
    """('student'|'guardian'|'staff', id) or (None, None)."""
    for kind, table in (("student", "students"), ("guardian", "guardians"), ("staff", "staff")):
        found = _lookup(conn, table, code)
        if found:
            return kind, found
    return None, None


def student_by_code(conn, code):
    sid = _lookup(conn, "students", clean_code(code))
    return student_by_id(conn, sid) if sid else None


def student_by_id(conn, student_id):
    return conn.execute(
        "SELECT s.*, sec.grade, sec.name AS section_name, sec.profile_id "
        "FROM students s JOIN sections sec ON sec.id = s.section_id WHERE s.id = ?",
        (student_id,)).fetchone()


def schedule_for(conn, profile_id, date):
    """The profile's times for this date, with any Today Only override applied."""
    p = dict(conn.execute("SELECT * FROM profiles WHERE id = ?", (profile_id,)).fetchone())
    o = conn.execute("SELECT out_start FROM overrides WHERE date = ? AND profile_id = ?",
                     (date, profile_id)).fetchone()
    if o:
        p["out_start"] = o["out_start"]
        p["overridden"] = True
    p["out_open"] = max(0, minutes(p["out_start"]) - int(p["grace_min"]))
    # the no tap-out check: the schedule's own time, kept the same distance after a changed dismissal
    base_out = minutes(conn.execute("SELECT out_start FROM profiles WHERE id = ?", (profile_id,)).fetchone()["out_start"])
    own = minutes(p.get("noout_check") or "") if p.get("noout_check") else None
    if own is not None and own > base_out:
        p["check_min"] = min(24 * 60 - 1, minutes(p["out_start"]) + (own - base_out))
    else:
        try:
            after = max(0, min(240, int(db.get(conn, "noout_after") or 30)))
        except ValueError:
            after = 30
        p["check_min"] = min(24 * 60 - 1, minutes(p["out_start"]) + after)
    p["check_time"] = f"{p['check_min'] // 60:02d}:{p['check_min'] % 60:02d}"
    p["lunch"] = bool(p.get("lunch_enabled")) and minutes(p["lunch_out"]) < minutes(p["lunch_in"]) <= minutes(p["out_start"])
    return p


def full_name(s):
    return f"{s['first_name']} {s['last_name']}"


def _result(ok, action, message, student=None, **extra):
    out = {"ok": ok, "action": action, "message": message}
    if student is not None:
        out["student"] = {
            "id": student["id"], "name": full_name(student),
            "section": f"{student['grade']} {student['section_name']}",
        }
    out.update(extra)
    return out


def _queue_parent(conn, student, template_key, toggle_key, now, priority=5, **fields):
    if toggle_key and db.get(conn, toggle_key) != "1":
        return
    if not student["parent_phone"]:
        return
    body = sms.render(conn, template_key, name=full_name(student),
                      time=nice_time(hhmm(now)), **fields)
    sms.queue(conn, student["parent_phone"], body, template_key.replace("tpl_", ""), priority, now)


def _since(date, hms, now):
    if not hms:
        return timedelta(days=1)
    return now - datetime.strptime(date + " " + hms, "%Y-%m-%d %H:%M:%S")


def scan(conn, code, now=None, actor="gate"):
    """Decide what a gate scan means and record it. Returns a dict for the gate screen."""
    now = now or datetime.now()
    code = clean_code(code)
    if not code:
        return _result(False, None, "No code read. Scan again.")
    kind, ident = identify(conn, code)
    if kind == "guardian":
        if not db.feature(conn, "pickup"):
            return _result(False, None, "Pickup cards are turned off. See the guard.", code=code)
        return pickup(conn, ident, now, actor)
    if kind == "staff":
        if not db.feature(conn, "staff"):
            return _result(False, None, "Staff attendance is turned off.", code=code)
        return staff_scan(conn, ident, now)
    if kind is None:
        return _result(False, None, "Unknown ID. See the guard.", code=code)
    return student_scan(conn, student_by_id(conn, ident), now, actor)


def student_scan(conn, s, now, actor="gate"):
    if not s["active"] or s["status"] != "enrolled":
        return _result(False, None, "This student is not enrolled.", s)
    if s["blocked"]:
        return _result(False, None, "This ID is blocked. See the guard.", s)

    date = now.strftime("%Y-%m-%d")
    stamp = now.strftime("%H:%M:%S")
    sched = schedule_for(conn, s["profile_id"], date)
    t = now.hour * 60 + now.minute
    row = conn.execute("SELECT * FROM attendance WHERE student_id = ? AND date = ?",
                       (s["id"], date)).fetchone()

    if row is None:
        if t < minutes(sched["in_open"]):
            return _result(False, None, f"Too early. Gate opens at {nice_time(sched['in_open'])}.", s)
        if t >= sched["out_open"]:
            # no tap-in this morning, tapping out at dismissal: present in the afternoon only
            # (SF2 shades the upper half, like a late comer)
            if s["pickup_required"] and db.feature(conn, "pickup"):
                return _result(False, None, "Must be picked up by an authorized guardian.", s)
            conn.execute(
                "INSERT INTO attendance(student_id, date, time_in, time_out, late, in_method, in_by, "
                "out_method, out_by) VALUES(?, ?, ?, ?, 1, 'pm_only', ?, 'scan', ?)",
                (s["id"], date, stamp, stamp, actor, actor))
            _queue_parent(conn, s, "tpl_pm_only", "sms_out", now)
            return _result(True, "out", "Recorded: afternoon only. Goodbye!", s, pm_only=True)
        late = 1 if t > minutes(sched["late_after"]) else 0
        conn.execute(
            "INSERT INTO attendance(student_id, date, time_in, late, in_method, in_by) "
            "VALUES(?, ?, ?, ?, 'scan', ?)", (s["id"], date, stamp, late, actor))
        _queue_parent(conn, s, "tpl_late" if late else "tpl_in", "sms_late" if late else "sms_in", now)
        return _result(True, "in", "Late arrival recorded." if late else "Welcome!", s, late=bool(late))

    if row["time_out"]:
        return _result(False, None, "Already logged out today.", s)
    last = min(_since(date, row["time_in"], now), _since(date, row["lunch_out"], now),
               _since(date, row["lunch_in"], now))
    if last < timedelta(seconds=DUPLICATE_SECONDS):
        return _result(True, "duplicate", "Already recorded.", s)

    if sched["lunch"] and t < sched["out_open"]:
        l_out, l_in = minutes(sched["lunch_out"]), minutes(sched["lunch_in"])
        if not row["lunch_out"] and l_out <= t < l_in:
            conn.execute("UPDATE attendance SET lunch_out = ? WHERE id = ?", (stamp, row["id"]))
            return _result(True, "lunch_out", f"Enjoy your lunch. Be back by {nice_time(sched['lunch_in'])}.", s)
        if row["lunch_out"] and not row["lunch_in"]:
            late = 1 if t > l_in else 0
            conn.execute("UPDATE attendance SET lunch_in = ?, lunch_late = ? WHERE id = ?",
                         (stamp, late, row["id"]))
            return _result(True, "lunch_in", "Late from lunch." if late else "Welcome back!", s, late=bool(late))
        if not row["lunch_out"] and t < l_out:
            return _result(False, None, f"Already logged in. Lunch break starts at {nice_time(sched['lunch_out'])}.", s)

    if t < sched["out_open"]:
        return _result(False, None,
                       f"Already logged in. Dismissal is at {nice_time(sched['out_start'])}.", s)
    if s["pickup_required"] and db.feature(conn, "pickup"):
        return _result(False, None, "Must be picked up by an authorized guardian.", s)

    conn.execute("UPDATE attendance SET time_out = ?, out_method = 'scan', out_by = ? WHERE id = ?",
                 (stamp, actor, row["id"]))
    _queue_parent(conn, s, "tpl_out", "sms_out", now)
    return _result(True, "out", "Goodbye!", s)


def pickup(conn, guardian_id, now, actor="gate"):
    """A guardian's pickup card was scanned: release every linked student who is inside and
    whose dismissal window is open."""
    g = conn.execute("SELECT * FROM guardians WHERE id = ?", (guardian_id,)).fetchone()
    if not g["active"]:
        return _result(False, None, "This pickup card is no longer valid. See the guard.",
                       guardian={"name": g["name"], "relation": g["relation"]})
    date = now.strftime("%Y-%m-%d")
    stamp = now.strftime("%H:%M:%S")
    t = now.hour * 60 + now.minute
    kids = conn.execute(
        "SELECT s.*, sec.grade, sec.name AS section_name, sec.profile_id FROM guardian_students gs "
        "JOIN students s ON s.id = gs.student_id JOIN sections sec ON sec.id = s.section_id "
        "WHERE gs.guardian_id = ? AND s.active = 1 ORDER BY s.last_name, s.first_name", (g["id"],)).fetchall()
    released, listing = 0, []
    for s in kids:
        row = conn.execute("SELECT * FROM attendance WHERE student_id = ? AND date = ?",
                           (s["id"], date)).fetchone()
        sched = schedule_for(conn, s["profile_id"], date)
        who = full_name(s)
        if row is None:
            listing.append({"name": who, "state": "No login today"})
        elif row["time_out"]:
            listing.append({"name": who, "state": "Already out " + nice_time(row["time_out"])})
        elif t < sched["out_open"]:
            listing.append({"name": who, "state": "Not yet dismissed (" + nice_time(sched["out_start"]) + ")"})
        else:
            conn.execute("UPDATE attendance SET time_out = ?, out_method = 'pickup', out_by = ?, "
                         "picked_up_by = ? WHERE id = ?", (stamp, actor, g["name"], row["id"]))
            conn.execute("INSERT INTO pickups(guardian_id, student_id, date, time, by) VALUES(?, ?, ?, ?, ?)",
                         (g["id"], s["id"], date, stamp, actor))
            _queue_parent(conn, s, "tpl_pickup", "sms_pickup", now, guardian=g["name"])
            released += 1
            listing.append({"name": who, "state": "Released", "released": True})
    guardian = {"name": g["name"], "relation": g["relation"]}
    if not kids:
        return _result(False, None, "No students are linked to this card.", guardian=guardian, students=[])
    if released:
        return _result(True, "pickup", f"{released} released to {g['name']}.", guardian=guardian, students=listing)
    return _result(False, None, "No student can be released now.", guardian=guardian, students=listing)


def staff_scan(conn, staff_id, now):
    p = conn.execute("SELECT * FROM staff WHERE id = ?", (staff_id,)).fetchone()
    person = {"name": f"{p['first_name']} {p['last_name']}", "position": p["position"]}
    if not p["active"]:
        return _result(False, None, "This staff ID is not active.", staff=person)
    date = now.strftime("%Y-%m-%d")
    stamp = now.strftime("%H:%M:%S")
    row = conn.execute("SELECT * FROM staff_attendance WHERE staff_id = ? AND date = ?",
                       (staff_id, date)).fetchone()
    if row is None:
        late_after = db.get(conn, "staff_late_after", "")
        late = 1 if late_after and hhmm(now) > late_after else 0
        conn.execute("INSERT INTO staff_attendance(staff_id, date, time_in, late) VALUES(?, ?, ?, ?)",
                     (staff_id, date, stamp, late))
        return _result(True, "staff_in", "Late time in." if late else "Good day!", staff=person, late=bool(late))
    if row["time_out"]:
        return _result(False, None, "Already timed out today.", staff=person)
    if _since(date, row["time_in"], now) < timedelta(minutes=1):
        return _result(True, "duplicate", "Already recorded.", staff=person)
    conn.execute("UPDATE staff_attendance SET time_out = ? WHERE id = ?", (stamp, row["id"]))
    return _result(True, "staff_out", "Time out recorded. Ingat!", staff=person)


STATIONS = ("library", "canteen")


def station_scan(conn, station, code, amount=None, note="", now=None):
    """Library: alternate in and out per person per day. Canteen: one record per scan."""
    now = now or datetime.now()
    code = clean_code(code)
    if station not in STATIONS:
        return _result(False, None, "Unknown station.")
    if not db.feature(conn, station):
        return _result(False, None, f"The {station} station is turned off in Settings > Features.")
    if not code:
        return _result(False, None, "No code read. Scan again.")
    kind, ident = identify(conn, code)
    if kind == "student":
        s = student_by_id(conn, ident)
        if not s["active"] or s["status"] != "enrolled":
            return _result(False, None, "This student is not enrolled.", s)
        if s["blocked"]:
            return _result(False, None, "This ID is blocked.", s)
        person = {"name": full_name(s), "detail": f"{s['grade']} {s['section_name']}"}
    elif kind == "staff" and db.feature(conn, "staff"):
        p = conn.execute("SELECT * FROM staff WHERE id = ?", (ident,)).fetchone()
        if not p["active"]:
            return _result(False, None, "This staff ID is not active.")
        person = {"name": f"{p['first_name']} {p['last_name']}", "detail": p["position"] or "Staff"}
    elif kind == "guardian":
        return _result(False, None, "Pickup cards are only for the gate.")
    else:
        return _result(False, None, "Unknown ID.", code=code)

    date = now.strftime("%Y-%m-%d")
    stamp = now.strftime("%H:%M:%S")
    last = conn.execute(
        "SELECT * FROM station_log WHERE station = ? AND person_type = ? AND person_id = ? AND date = ? "
        "ORDER BY id DESC LIMIT 1", (station, kind, ident, date)).fetchone()
    if last and _since(date, last["time"], now) < timedelta(seconds=DUPLICATE_SECONDS):
        # the same card read twice in a row. At the canteen a different amount is a second purchase,
        # so only the same amount (or none) counts as a double scan.
        if station == "library" or last["amount"] == amount:
            return _result(True, "duplicate", "Already recorded." + (
                " For another purchase of the same amount, scan again after a few seconds." if station == "canteen" else ""),
                person=person)
    if station == "library":
        action = "out" if last and last["action"] == "in" else "in"
        message = "Welcome to the library!" if action == "in" else "Thank you for visiting!"
        amount = None
    else:
        action = "served"
        message = "Recorded. Enjoy your meal!"
    conn.execute("INSERT INTO station_log(station, person_type, person_id, date, time, action, amount, note) "
                 "VALUES(?, ?, ?, ?, ?, ?, ?, ?)", (station, kind, ident, date, stamp, action, amount, note or ""))
    return _result(True, action, message, person=person, amount=amount)


def early_exit(conn, student_id, reason, actor, now=None):
    """Guard or admin lets a student leave before dismissal, with a reason."""
    now = now or datetime.now()
    s = student_by_id(conn, student_id)
    if s is None:
        return _result(False, None, "Student not found.")
    reason = (reason or "").strip()
    if not reason:
        return _result(False, None, "A reason is required.", s)
    date = now.strftime("%Y-%m-%d")
    row = conn.execute("SELECT * FROM attendance WHERE student_id = ? AND date = ?",
                       (s["id"], date)).fetchone()
    if row is None:
        return _result(False, None, "This student has no login today.", s)
    if row["time_out"]:
        return _result(False, None, "Already logged out today.", s)
    conn.execute(
        "UPDATE attendance SET time_out = ?, out_method = 'early', out_reason = ?, out_by = ? WHERE id = ?",
        (now.strftime("%H:%M:%S"), reason, actor, row["id"]))
    db.add_log(conn, actor, "early_exit", f"{full_name(s)} ({s['student_no']}): {reason}", now)
    _queue_parent(conn, s, "tpl_early", None, now, priority=3, reason=reason)
    return _result(True, "out", "Early exit recorded.", s)


PM_OK_NOTES = {"forgot": "Forgot to tap out", "early": "Approved early exit"}


def afternoon_ok(conn, student_id, date, actor, reason, undo=False, now=None):
    """The adviser confirms a learner's afternoon: they forgot to tap out, or their early exit was
    approved. SF2 then does not shade the lower half. Nothing is texted. undo=True takes it back."""
    now = now or datetime.now()
    s = student_by_id(conn, student_id)
    if s is None:
        return _result(False, None, "Student not found.")
    row = conn.execute("SELECT * FROM attendance WHERE student_id = ? AND date = ?", (s["id"], date)).fetchone()
    if row is None:
        return _result(False, None, "This learner has no tap-in that day.", s)
    if undo:
        conn.execute("UPDATE attendance SET pm_ok = 0, pm_ok_note = '', pm_ok_by = '' WHERE id = ?", (row["id"],))
        db.add_log(conn, actor, "afternoon_undo", f"{full_name(s)} ({s['student_no']}) on {date}", now)
        return _result(True, "afternoon_undo", "Removed.", s)
    if reason not in PM_OK_NOTES:
        return _result(False, None, "Choose a reason.", s)
    if row["pm_ok"]:
        return _result(False, None, "Already confirmed.", s)
    if reason == "early" and row["out_method"] != "early":
        return _result(False, None, "This learner has no early exit that day.", s)
    if reason == "forgot" and row["time_out"]:
        return _result(False, None, "This learner tapped out that day.", s)
    conn.execute("UPDATE attendance SET pm_ok = 1, pm_ok_note = ?, pm_ok_by = ? WHERE id = ?",
                 (PM_OK_NOTES[reason], actor, row["id"]))
    db.add_log(conn, actor, "afternoon_ok", f"{full_name(s)} ({s['student_no']}) on {date}: {PM_OK_NOTES[reason]}", now)
    return _result(True, "afternoon_ok", PM_OK_NOTES[reason] + ": saved.", s)


def manual_entry(conn, student_id, action, actor, now=None):
    """Guard or adviser records a student who has no ID with them."""
    now = now or datetime.now()
    s = student_by_id(conn, student_id)
    if s is None:
        return _result(False, None, "Student not found.")
    date = now.strftime("%Y-%m-%d")
    sched = schedule_for(conn, s["profile_id"], date)
    t = now.hour * 60 + now.minute
    row = conn.execute("SELECT * FROM attendance WHERE student_id = ? AND date = ?",
                       (s["id"], date)).fetchone()
    if action == "in":
        if row is not None:
            return _result(False, None, "Already logged in today.", s)
        late = 1 if t > minutes(sched["late_after"]) else 0
        conn.execute(
            "INSERT INTO attendance(student_id, date, time_in, late, in_method, in_by) "
            "VALUES(?, ?, ?, ?, 'manual', ?)", (s["id"], date, now.strftime("%H:%M:%S"), late, actor))
        db.add_log(conn, actor, "manual_in", f"{full_name(s)} ({s['student_no']})", now)
        _queue_parent(conn, s, "tpl_late" if late else "tpl_in", "sms_late" if late else "sms_in", now)
        return _result(True, "in", "Manual login recorded.", s, late=bool(late))
    if action == "out":
        if row is None:
            return _result(False, None, "This student has no login today.", s)
        if row["time_out"]:
            return _result(False, None, "Already logged out today.", s)
        conn.execute(
            "UPDATE attendance SET time_out = ?, out_method = 'manual', out_by = ? WHERE id = ?",
            (now.strftime("%H:%M:%S"), actor, row["id"]))
        db.add_log(conn, actor, "manual_out", f"{full_name(s)} ({s['student_no']})", now)
        _queue_parent(conn, s, "tpl_out", "sms_out", now)
        return _result(True, "out", "Manual logout recorded.", s)
    return _result(False, None, "Unknown action.", s)
