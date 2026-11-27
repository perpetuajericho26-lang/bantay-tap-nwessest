"""Attendance views and exports: today's list, monthly sheet, early warning, staff,
library and canteen."""
import calendar
import csv
import io
from datetime import date as Date, datetime, timedelta

from . import db, rules


def sections(conn):
    return conn.execute(
        "SELECT sec.*, p.name AS profile_name, "
        "(SELECT COUNT(*) FROM students s WHERE s.section_id = sec.id AND s.active = 1) AS students "
        "FROM sections sec JOIN profiles p ON p.id = sec.profile_id ORDER BY sec.grade, sec.name"
    ).fetchall()


def holidays(conn, start, end):
    return {r["date"]: r["note"] for r in conn.execute(
        "SELECT * FROM holidays WHERE date BETWEEN ? AND ?", (start, end))}


def school_days(conn, start, end):
    """Dates between start and end (inclusive) on which classes were held: at least one
    student scanned in, and the date is not marked as a holiday or suspension."""
    off = holidays(conn, start, end)
    return [r["date"] for r in conn.execute(
        "SELECT DISTINCT date FROM attendance WHERE date BETWEEN ? AND ? ORDER BY date", (start, end))
        if r["date"] not in off]


def status_for(att, excused, date, now, sched):
    """One of: present, late, excused, absent, waiting (before the absent cutoff)."""
    if att is not None:
        return "late" if att["late"] else "present"
    if excused:
        return "excused"
    today = now.strftime("%Y-%m-%d")
    if date > today:
        return "waiting"
    if date == today and (now.hour * 60 + now.minute) < rules.minutes(sched["absent_cutoff"]):
        return "waiting"
    return "absent"


def day(conn, date, section_id=None, now=None):
    """Every active student's status for one date, grouped by section."""
    now = now or datetime.now()
    out = []
    for sec in sections(conn):
        if section_id and sec["id"] != int(section_id):
            continue
        sched = rules.schedule_for(conn, sec["profile_id"], date)
        rows = conn.execute(
            "SELECT s.id, s.student_no, s.last_name, s.first_name, s.blocked, "
            "a.time_in, a.time_out, a.late, a.in_method, a.out_method, a.out_reason, "
            "a.lunch_out, a.lunch_in, a.lunch_late, a.picked_up_by, a.pm_ok, a.pm_ok_note, "
            "e.note AS excuse_note, e.student_id AS excused "
            "FROM students s "
            "LEFT JOIN attendance a ON a.student_id = s.id AND a.date = ? "
            "LEFT JOIN excuses e ON e.student_id = s.id AND e.date = ? "
            "WHERE s.section_id = ? AND s.active = 1 ORDER BY s.last_name, s.first_name",
            (date, date, sec["id"])).fetchall()
        try:
            after = max(0, min(240, int(db.get(conn, "noout_after") or 30)))
        except ValueError:
            after = 30
        today = now.strftime("%Y-%m-%d")
        closed = date < today or (date == today and now.hour * 60 + now.minute >= sched["check_min"])
        students = []
        counts = {"present": 0, "late": 0, "excused": 0, "absent": 0, "waiting": 0, "inside": 0, "lunch": 0}
        for r in rows:
            att = r if r["time_in"] else None
            st = status_for(att, r["excused"] is not None, date, now, sched)
            counts[st] += 1
            at_lunch = bool(att is not None and r["lunch_out"] and not r["lunch_in"] and not r["time_out"])
            if att is not None and not r["time_out"] and not at_lunch:
                counts["inside"] += 1
            if at_lunch:
                counts["lunch"] += 1
            students.append({
                "id": r["id"], "student_no": r["student_no"],
                "name": f"{r['last_name']}, {r['first_name']}", "status": st,
                "time_in": (r["time_in"] or "")[:5], "time_out": (r["time_out"] or "")[:5],
                "lunch_out": (r["lunch_out"] or "")[:5], "lunch_in": (r["lunch_in"] or "")[:5],
                "lunch_late": bool(r["lunch_late"]), "at_lunch": at_lunch,
                "in_method": r["in_method"] or "", "out_method": r["out_method"] or "",
                "out_reason": r["out_reason"] or "", "excuse_note": r["excuse_note"] or "",
                "picked_up_by": r["picked_up_by"] or "",
                "pm_ok": bool(r["pm_ok"]), "pm_ok_note": r["pm_ok_note"] or "",
                # SF2 shades the lower half for this day unless the adviser confirms the afternoon
                "pm_missing": bool(att is not None and closed and not r["pm_ok"] and r["excused"] is None and (
                    not r["time_out"] or r["out_method"] == "early")),
            })
        out.append({
            "id": sec["id"], "grade": sec["grade"], "name": sec["name"],
            "adviser_name": sec["adviser_name"], "out_start": sched["out_start"],
            "overridden": bool(sched.get("overridden")), "lunch": sched["lunch"], "closed": closed,
            "counts": counts, "total": len(students), "students": students,
        })
    return out


def month_range(month):
    year, mon = (int(x) for x in month.split("-"))
    last = calendar.monthrange(year, mon)[1]
    return year, mon, f"{year:04d}-{mon:02d}-01", f"{year:04d}-{mon:02d}-{last:02d}"


class Periods:
    """When each learner was in one section during a date range (from section_history)."""

    def __init__(self, conn, section_id, first, last):
        self.by_student = {}
        for r in conn.execute(
                "SELECT * FROM section_history WHERE section_id = ? AND (start_date = '' OR start_date <= ?) "
                "AND (end_date = '' OR end_date > ?) ORDER BY id", (section_id, last, first)):
            self.by_student.setdefault(r["student_id"], []).append(r)
        self.conn, self.section_id, self.first, self.last = conn, section_id, first, last

    def ids(self):
        return list(self.by_student)

    def has(self, student_id, day):
        return any((p["start_date"] == "" or p["start_date"] <= day) and (p["end_date"] == "" or day < p["end_date"])
                   for p in self.by_student.get(student_id, []))

    def started_before(self, student_id, day):
        """In this section on or before `day` (for "enrolled at the start of the year")."""
        return any(p["start_date"] == "" or p["start_date"] <= day for p in self.by_student.get(student_id, []))

    def _label(self, section_id):
        s = self.conn.execute("SELECT grade, name FROM sections WHERE id = ?", (section_id,)).fetchone()
        return f"{s['grade']} {s['name']}" if s else "another section"

    def moves(self, student_id):
        """(moved_in, moved_out) during the range for transfers inside the school, as
        (date, other section's name), or None. Year-end moves are not transfers."""
        moved_in = moved_out = None
        for p in self.by_student.get(student_id, []):
            if p["kind"] == "transfer" and self.first <= p["start_date"] <= self.last:
                prev = self.conn.execute(
                    "SELECT section_id FROM section_history WHERE student_id = ? AND id < ? AND end_date = ? "
                    "ORDER BY id DESC LIMIT 1", (student_id, p["id"], p["start_date"])).fetchone()
                moved_in = (p["start_date"], self._label(prev["section_id"]) if prev else "another section")
            if p["end_date"] and self.first < p["end_date"] <= self.last:
                nxt = self.conn.execute(
                    "SELECT section_id, kind FROM section_history WHERE student_id = ? AND id > ? AND start_date = ? "
                    "ORDER BY id LIMIT 1", (student_id, p["id"], p["end_date"])).fetchone()
                if nxt and nxt["kind"] == "transfer":
                    moved_out = (p["end_date"], self._label(nxt["section_id"]))
        return moved_in, moved_out


def _marks(n):
    return ",".join("?" * n)


def monthly_csv(conn, section_id, month, now=None):
    """Monthly sheet for one section: a row per student, a column per school day.
    Marks: blank = present, L = late, x = absent, E = excused."""
    now = now or datetime.now()
    year, mon, first, last = month_range(month)
    sec = conn.execute("SELECT * FROM sections WHERE id = ?", (section_id,)).fetchone()
    if sec is None:
        return ""
    days = [d for d in range(1, calendar.monthrange(year, mon)[1] + 1)
            if datetime(year, mon, d).weekday() < 5]
    dates = [f"{year:04d}-{mon:02d}-{d:02d}" for d in days]
    held = set(school_days(conn, first, last))
    per = Periods(conn, section_id, first, last)
    ids = per.ids()
    # learners who were in this section during the month (also those moved out since), and active
    # learners of the section now
    students = conn.execute(
        f"SELECT * FROM students WHERE id IN ({_marks(len(ids))}) "
        "AND (active = 1 OR (status <> 'enrolled' AND status_date >= ?)) ORDER BY last_name, first_name",
        ids + [first]).fetchall() if ids else []
    att = {(r["student_id"], r["date"]): r for r in conn.execute(
        f"SELECT * FROM attendance WHERE student_id IN ({_marks(len(ids))}) AND date BETWEEN ? AND ?",
        ids + [first, last])} if ids else {}
    exc = {(r["student_id"], r["date"]) for r in conn.execute(
        f"SELECT * FROM excuses WHERE student_id IN ({_marks(len(ids))}) AND date BETWEEN ? AND ?",
        ids + [first, last])} if ids else set()
    today = now.strftime("%Y-%m-%d")
    sched = rules.schedule_for(conn, sec["profile_id"], today)
    if (now.hour * 60 + now.minute) < rules.minutes(sched["absent_cutoff"]):
        held.discard(today)  # too early to call anyone absent today
    try:
        after = max(0, min(240, int(db.get(conn, "noout_after") or 30)))
    except ValueError:
        after = 30
    today_closed = now.hour * 60 + now.minute >= sched["check_min"]

    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow([f"Monthly attendance: {sec['grade']} {sec['name']}", f"{calendar.month_name[mon]} {year}"])
    w.writerow(["Blank = present", "L = late", "x = absent", "E = excused", "- = no classes recorded"])
    w.writerow(["Student no.", "Name"] + [str(d) for d in days] + ["Present", "Late", "Absent", "Excused", "Remarks"])
    for s in students:
        marks, present, late, absent, excused = [], 0, 0, 0, 0
        no_out = []
        for d in dates:
            if not per.has(s["id"], d):
                marks.append("")          # not in this section that day
                continue
            if d > today or d not in held:
                marks.append("-" if d <= today else "")
                continue
            a = att.get((s["id"], d))
            if a is not None:
                present += 1
                if (not a["pm_ok"] and (d < today or today_closed)
                        and (not a["time_out"] or a["out_method"] == "early")):
                    no_out.append(str(int(d[8:])))
                if a["late"]:
                    late += 1
                    marks.append("L")
                else:
                    marks.append("")
            elif (s["id"], d) in exc:
                excused += 1
                marks.append("E")
            else:
                absent += 1
                marks.append("x")
        moved_in, moved_out = per.moves(s["id"])
        remark = "; ".join(x for x in (
            f"Moved in {moved_in[0]} from {moved_in[1]}" if moved_in else "",
            f"Moved out {moved_out[0]} to {moved_out[1]}" if moved_out else "",
            "No tap-out or left early: " + ", ".join(no_out) if no_out else "") if x)
        w.writerow([s["student_no"], f"{s['last_name']}, {s['first_name']}"] + marks
                   + [present, late, absent, excused, remark])
    return buf.getvalue()


# ---------- dropout early warning ----------

WINDOW = 20  # school days looked at


def risk(conn, section_id=None, now=None):
    """Students who may be at risk of dropping out, judged on the last 20 school days:
    consecutive absences, share of days absent, and late arrivals. Excused days are counted
    as absences but shown separately, since a long illness is still worth a home visit."""
    now = now or datetime.now()
    today = now.strftime("%Y-%m-%d")
    start = (now - timedelta(days=60)).strftime("%Y-%m-%d")
    days = [d for d in school_days(conn, start, today) if d < today][-WINDOW:]
    streak_min = int(db.get(conn, "warn_streak") or 3)
    rate_min = float(db.get(conn, "warn_rate") or 20)
    late_min = int(db.get(conn, "warn_late") or 5)
    if not days:
        return {"days": 0, "students": []}
    sql = ("SELECT s.*, sec.grade, sec.name AS section_name, sec.adviser_name FROM students s "
           "JOIN sections sec ON sec.id = s.section_id WHERE s.active = 1")
    args = []
    if section_id:
        sql += " AND s.section_id = ?"
        args.append(int(section_id))
    att = {}
    for r in conn.execute("SELECT student_id, date, late FROM attendance WHERE date BETWEEN ? AND ?",
                          (days[0], days[-1])):
        att[(r["student_id"], r["date"])] = r["late"]
    exc = {(r["student_id"], r["date"]) for r in conn.execute(
        "SELECT student_id, date FROM excuses WHERE date BETWEEN ? AND ?", (days[0], days[-1]))}
    out = []
    for s in conn.execute(sql, args):
        own = [d for d in days if not s["enrolled_on"] or d >= s["enrolled_on"]]
        if not own:
            continue
        absent = [d for d in own if (s["id"], d) not in att]
        excused = [d for d in absent if (s["id"], d) in exc]
        lates = sum(1 for d in own if att.get((s["id"], d)))
        streak = 0
        for d in reversed(own):
            if (s["id"], d) in att:
                break
            streak += 1
        rate = round(100.0 * len(absent) / len(own), 1)
        reasons, level = [], 0
        if streak >= max(5, streak_min):
            reasons.append(f"{streak} school days absent in a row")
            level = 2
        elif streak >= streak_min:
            reasons.append(f"{streak} school days absent in a row")
            level = max(level, 1)
        if rate >= max(rate_min * 1.5, 30):
            reasons.append(f"absent {rate:g}% of the last {len(own)} school days")
            level = 2
        elif rate >= rate_min:
            reasons.append(f"absent {rate:g}% of the last {len(own)} school days")
            level = max(level, 1)
        if lates >= late_min:
            reasons.append(f"late {lates} times")
            level = max(level, 1)
        if not level:
            continue
        out.append({
            "id": s["id"], "student_no": s["student_no"], "name": f"{s['last_name']}, {s['first_name']}",
            "section_id": s["section_id"], "section": f"{s['grade']} {s['section_name']}",
            "adviser": s["adviser_name"], "parent_name": s["parent_name"], "parent_phone": s["parent_phone"],
            "level": "high" if level == 2 else "watch", "streak": streak, "absent": len(absent),
            "excused": len(excused), "late": lates, "days": len(own), "rate": rate,
            "last_seen": max((d for d in own if (s["id"], d) in att), default=""),
            "reasons": reasons,
        })
    out.sort(key=lambda x: (x["level"] != "high", -x["streak"], -x["rate"], x["name"]))
    return {"days": len(days), "students": out}


# ---------- staff ----------

def staff_day(conn, date):
    rows = conn.execute(
        "SELECT p.*, a.time_in, a.time_out, a.late FROM staff p "
        "LEFT JOIN staff_attendance a ON a.staff_id = p.id AND a.date = ? "
        "WHERE p.active = 1 ORDER BY p.last_name, p.first_name", (date,)).fetchall()
    return [{"id": r["id"], "staff_no": r["staff_no"], "name": f"{r['last_name']}, {r['first_name']}",
             "position": r["position"], "time_in": (r["time_in"] or "")[:5], "time_out": (r["time_out"] or "")[:5],
             "late": bool(r["late"]), "status": ("late" if r["late"] else "present") if r["time_in"] else "absent"}
            for r in rows]


def staff_monthly_csv(conn, month):
    year, mon, first, last = month_range(month)
    days = [f"{year:04d}-{mon:02d}-{d:02d}" for d in range(1, calendar.monthrange(year, mon)[1] + 1)
            if Date(year, mon, d).weekday() < 6]
    att = {(r["staff_id"], r["date"]): r for r in conn.execute(
        "SELECT * FROM staff_attendance WHERE date BETWEEN ? AND ?", (first, last))}
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow([f"Staff attendance {calendar.month_name[mon]} {year}"])
    w.writerow(["Each day shows time in - time out. L = late."])
    w.writerow(["Staff no.", "Name", "Position"] + [d[8:] for d in days] + ["Days present", "Late"])
    for p in conn.execute("SELECT * FROM staff WHERE active = 1 ORDER BY last_name, first_name"):
        cells, present, late = [], 0, 0
        for d in days:
            a = att.get((p["id"], d))
            if a is None:
                cells.append("")
                continue
            present += 1
            late += a["late"]
            cells.append(f"{a['time_in'][:5]}-{(a['time_out'] or '')[:5]}" + (" L" if a["late"] else ""))
        w.writerow([p["staff_no"], f"{p['last_name']}, {p['first_name']}", p["position"]] + cells + [present, late])
    return buf.getvalue()


# ---------- library and canteen ----------

def _person_names(conn):
    names = {}
    for r in conn.execute("SELECT s.id, s.first_name, s.last_name, s.student_no, sec.grade, sec.name AS sec "
                          "FROM students s JOIN sections sec ON sec.id = s.section_id"):
        names[("student", r["id"])] = (f"{r['last_name']}, {r['first_name']}", f"{r['grade']} {r['sec']}", r["student_no"])
    for r in conn.execute("SELECT * FROM staff"):
        names[("staff", r["id"])] = (f"{r['last_name']}, {r['first_name']}", r["position"] or "Staff", r["staff_no"])
    return names


def station_day(conn, station, date):
    names = _person_names(conn)
    rows = conn.execute("SELECT * FROM station_log WHERE station = ? AND date = ? ORDER BY id DESC",
                        (station, date)).fetchall()
    events = []
    inside = {}
    total = 0.0
    for r in reversed(rows):
        key = (r["person_type"], r["person_id"])
        if r["action"] == "in":
            inside[key] = r["time"]
        elif r["action"] == "out":
            inside.pop(key, None)
        total += r["amount"] or 0
    for r in rows[:300]:
        n = names.get((r["person_type"], r["person_id"]), ("(removed)", "", ""))
        events.append({"time": r["time"][:5], "name": n[0], "detail": n[1], "action": r["action"],
                       "amount": r["amount"], "note": r["note"]})
    people = len({(r["person_type"], r["person_id"]) for r in rows})
    return {"events": events, "visits": sum(1 for r in rows if r["action"] in ("in", "served")),
            "people": people, "inside": len(inside), "total": round(total, 2)}


def station_csv(conn, station, month):
    year, mon, first, last = month_range(month)
    names = _person_names(conn)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow([f"{station.title()} log {calendar.month_name[mon]} {year}"])
    w.writerow(["Date", "Time", "ID no.", "Name", "Grade/section or position", "Type", "Action", "Amount", "Note"])
    for r in conn.execute("SELECT * FROM station_log WHERE station = ? AND date BETWEEN ? AND ? ORDER BY date, time",
                          (station, first, last)):
        n = names.get((r["person_type"], r["person_id"]), ("(removed)", "", ""))
        w.writerow([r["date"], r["time"][:5], n[2], n[0], n[1], r["person_type"], r["action"],
                    "" if r["amount"] is None else f"{r['amount']:.2f}", r["note"]])
    return buf.getvalue()


def history(conn, student_id, days=60, now=None):
    """One student's last school days: status, times and notes, newest first, with totals."""
    now = now or datetime.now()
    today = now.strftime("%Y-%m-%d")
    start = (now - timedelta(days=days)).strftime("%Y-%m-%d")
    s = conn.execute("SELECT s.*, sec.grade, sec.name AS section_name, sec.profile_id FROM students s "
                     "JOIN sections sec ON sec.id = s.section_id WHERE s.id = ?", (student_id,)).fetchone()
    sched = rules.schedule_for(conn, s["profile_id"], today)
    held = school_days(conn, start, today)
    if held and held[-1] == today and (now.hour * 60 + now.minute) < rules.minutes(sched["absent_cutoff"]):
        if not conn.execute("SELECT 1 FROM attendance WHERE student_id = ? AND date = ?", (student_id, today)).fetchone():
            held = held[:-1]
    att = {r["date"]: r for r in conn.execute(
        "SELECT * FROM attendance WHERE student_id = ? AND date BETWEEN ? AND ?", (student_id, start, today))}
    exc = {r["date"]: r["note"] for r in conn.execute(
        "SELECT * FROM excuses WHERE student_id = ? AND date BETWEEN ? AND ?", (student_id, start, today))}
    rows, totals = [], {"present": 0, "late": 0, "absent": 0, "excused": 0}
    for d in reversed(held):
        if s["enrolled_on"] and d < s["enrolled_on"]:
            continue
        a = att.get(d)
        if a is not None:
            st = "late" if a["late"] else "present"
        else:
            st = "excused" if d in exc else "absent"
        totals[st] += 1
        notes = []
        if a is not None:
            if a["out_method"] == "early":
                notes.append("Early exit: " + (a["out_reason"] or ""))
            if a["out_method"] == "pickup":
                notes.append("Picked up by " + (a["picked_up_by"] or ""))
            if a["lunch_out"] and not a["lunch_in"]:
                notes.append("Out at lunch, did not come back")
            elif a["lunch_late"]:
                notes.append("Late from lunch")
            if a["in_method"] == "manual":
                notes.append("Manual login")
        if d in exc and exc[d]:
            notes.append(exc[d])
        rows.append({"date": d, "status": st, "time_in": (a["time_in"] if a is not None else "")[:5],
                     "time_out": ((a["time_out"] or "") if a is not None else "")[:5], "note": ". ".join(notes)})
    return {"student": {"id": s["id"], "name": f"{s['last_name']}, {s['first_name']}", "student_no": s["student_no"],
                        "section": f"{s['grade']} {s['section_name']}", "parent_name": s["parent_name"],
                        "parent_phone": s["parent_phone"]},
            "days": rows, "totals": totals}
