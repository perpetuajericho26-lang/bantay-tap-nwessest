"""Checks for the 0.2.0 upgrades. Run from the project folder:  python -m unittest discover tests"""
import http.client
import io
import json
import os
import sys
import tempfile
import threading
import unittest
import zipfile
from datetime import datetime, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bantaytap import app, db, jobs, reports, rules, sf2, sms  # noqa: E402


def at(hhmm, day="2026-11-16"):
    fmt = "%Y-%m-%d %H:%M:%S" if hhmm.count(":") == 2 else "%Y-%m-%d %H:%M"
    return datetime.strptime(f"{day} {hhmm}", fmt)


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "t.db")
        self.c = db.init(self.path)
        db.put(self.c, "school_name", "Test School")
        for f in db.FEATURES:
            db.put(self.c, "feature_" + f, "1")
        self.pid = self.c.execute("SELECT id FROM profiles").fetchone()["id"]
        self.sec = self.c.execute(
            "INSERT INTO sections(grade, name, profile_id, adviser_name, adviser_phone) "
            "VALUES('Grade 7', 'Rizal', ?, 'Ms Cruz', '+639171111111')", (self.pid,)).lastrowid
        self.ids = {}
        for no, last, first, sex, phone in [("S1", "Santos", "Maria", "F", "09171234567"),
                                            ("S2", "Reyes", "Juan", "M", "09181234567"),
                                            ("S3", "Cruz", "Ana", "F", "")]:
            self.ids[no] = self.c.execute(
                "INSERT INTO students(student_no, code, last_name, first_name, sex, section_id, parent_phone) "
                "VALUES(?, ?, ?, ?, ?, ?, ?)", (no, "C" + no, last, first, sex, self.sec,
                                                sms.normalize_phone(phone))).lastrowid

    def tearDown(self):
        self.c.close()
        self.dir.cleanup()

    def outbox(self, kind=None):
        sql = "SELECT * FROM sms_outbox" + (" WHERE kind = ?" if kind else "")
        return self.c.execute(sql, (kind,) if kind else ()).fetchall()


class UpgradeRules(Base):
    def test_upgrade_old_database(self):
        """A 0.1.0 database opens and gains the new columns."""
        old = os.path.join(self.dir.name, "old.db")
        import sqlite3
        o = sqlite3.connect(old)
        o.executescript("CREATE TABLE students (id INTEGER PRIMARY KEY, student_no TEXT, code TEXT, "
                        "last_name TEXT, first_name TEXT, section_id INTEGER, parent_name TEXT, "
                        "parent_phone TEXT, active INTEGER, blocked INTEGER);")
        o.close()
        c = db.init(old)
        cols = {r["name"] for r in c.execute("PRAGMA table_info(students)")}
        self.assertTrue({"sex", "status", "pickup_required", "middle_name"} <= cols)
        c.close()

    def test_codes_ignore_case_spaces_and_leading_zeros(self):
        self.c.execute("UPDATE students SET code = '0004521987' WHERE id = ?", (self.ids["S1"],))
        self.assertEqual(rules.scan(self.c, "4521987\r", at("07:00"))["action"], "in")
        self.assertEqual(rules.scan(self.c, " cs2 ", at("07:00"))["action"], "in")
        self.assertEqual(rules.scan(self.c, "]C0CS3", at("07:01"))["action"], "in")

    def test_lunch_break(self):
        self.c.execute("UPDATE profiles SET lunch_enabled = 1, lunch_out = '11:30', lunch_in = '13:00'")
        self.assertEqual(rules.scan(self.c, "CS1", at("07:00"))["action"], "in")
        r = rules.scan(self.c, "CS1", at("10:00"))
        self.assertFalse(r["ok"])
        self.assertIn("Lunch break starts at 11:30 AM", r["message"])
        self.assertEqual(rules.scan(self.c, "CS1", at("11:35"))["action"], "lunch_out")
        r = rules.scan(self.c, "CS1", at("13:10"))
        self.assertEqual((r["action"], r["late"]), ("lunch_in", True))
        self.assertFalse(rules.scan(self.c, "CS1", at("14:00"))["ok"])
        self.assertEqual(rules.scan(self.c, "CS1", at("15:50"))["action"], "out")
        day = reports.day(self.c, "2026-11-16", now=at("15:55"))[0]
        maria = [s for s in day["students"] if s["student_no"] == "S1"][0]
        self.assertEqual((maria["lunch_out"], maria["lunch_in"], maria["lunch_late"]), ("11:35", "13:10", True))
        # lunch texts are off by default
        self.assertEqual(len(self.outbox("lunch_out")), 0)

    def test_optional_features_are_off_until_turned_on(self):
        c = db.init(os.path.join(self.dir.name, "fresh.db"))
        self.assertEqual(db.features(c), {"pickup": False, "staff": False, "library": False, "canteen": False})
        c.close()
        g = self.c.execute("INSERT INTO guardians(name, code) VALUES('Lola', 'G1')").lastrowid
        self.c.execute("INSERT INTO guardian_students VALUES(?, ?)", (g, self.ids["S1"]))
        self.c.execute("INSERT INTO staff(staff_no, code, last_name, first_name) VALUES('E1', 'T1', 'Lim', 'Rosa')")
        self.c.execute("UPDATE students SET pickup_required = 1 WHERE id = ?", (self.ids["S1"],))
        for f in db.FEATURES:
            db.put(self.c, "feature_" + f, "0")
        self.assertIn("turned off", rules.scan(self.c, "G1", at("15:50"))["message"])
        self.assertIn("turned off", rules.scan(self.c, "T1", at("07:00"))["message"])
        self.assertIn("turned off", rules.station_scan(self.c, "canteen", "CS1", now=at("12:00"))["message"])
        rules.scan(self.c, "CS1", at("07:00"))
        self.assertEqual(rules.scan(self.c, "CS1", at("15:50"))["action"], "out")  # pickup rule ignored when off

    def test_lunch_settings_are_checked(self):
        sched = rules.schedule_for(self.c, self.pid, "2026-11-16")
        self.assertFalse(sched["lunch"])

    def test_pickup_card(self):
        g = self.c.execute("INSERT INTO guardians(name, relation, code) VALUES('Lola Nena', 'Grandmother', 'G1')").lastrowid
        for k in ("S1", "S2"):
            self.c.execute("INSERT INTO guardian_students VALUES(?, ?)", (g, self.ids[k]))
        self.c.execute("UPDATE students SET pickup_required = 1 WHERE id = ?", (self.ids["S1"],))
        rules.scan(self.c, "CS1", at("07:00"))
        r = rules.scan(self.c, "CS1", at("15:50"))
        self.assertFalse(r["ok"])
        self.assertIn("picked up", r["message"])
        r = rules.scan(self.c, "G1", at("14:00"))
        self.assertFalse(r["ok"])
        self.assertIn("Not yet dismissed", r["students"][0]["state"] + r["students"][1]["state"])
        r = rules.scan(self.c, "G1", at("15:50"))
        self.assertEqual((r["ok"], r["action"]), (True, "pickup"))
        states = {s["name"]: s["state"] for s in r["students"]}
        self.assertEqual(states["Maria Santos"], "Released")
        self.assertEqual(states["Juan Reyes"], "No login today")
        row = self.c.execute("SELECT * FROM attendance WHERE student_id = ?", (self.ids["S1"],)).fetchone()
        self.assertEqual((row["out_method"], row["picked_up_by"]), ("pickup", "Lola Nena"))
        self.assertIn("picked up by Lola Nena", self.outbox("pickup")[0]["body"])
        self.c.execute("UPDATE guardians SET active = 0")
        self.assertFalse(rules.scan(self.c, "G1", at("15:55"))["ok"])

    def test_staff_attendance(self):
        self.c.execute("INSERT INTO staff(staff_no, code, last_name, first_name, position) "
                       "VALUES('E1', 'T100', 'Lim', 'Rosa', 'Teacher I')")
        r = rules.scan(self.c, "T100", at("07:50"))
        self.assertEqual((r["action"], r["late"]), ("staff_in", True))
        self.assertEqual(rules.scan(self.c, "T100", at("07:50:30"))["action"], "duplicate")
        self.assertEqual(rules.scan(self.c, "T100", at("17:00"))["action"], "staff_out")
        self.assertFalse(rules.scan(self.c, "T100", at("17:05"))["ok"])
        self.assertIn("Lim, Rosa", reports.staff_monthly_csv(self.c, "2026-11"))

    def test_library_and_canteen(self):
        r = rules.station_scan(self.c, "library", "CS1", now=at("09:00"))
        self.assertEqual(r["action"], "in")
        self.assertEqual(rules.station_scan(self.c, "library", "CS1", now=at("09:00:02"))["action"], "duplicate")
        self.assertEqual(rules.station_scan(self.c, "library", "CS1", now=at("09:40"))["action"], "out")
        r = rules.station_scan(self.c, "canteen", "CS2", 45.5, now=at("12:00"))
        self.assertEqual((r["action"], r["amount"]), ("served", 45.5))
        # a second purchase seconds later is recorded; the same card read twice with the same amount is not
        r = rules.station_scan(self.c, "canteen", "CS2", 20, now=at("12:00:03"))
        self.assertEqual((r["action"], r["amount"]), ("served", 20))
        self.assertEqual(rules.station_scan(self.c, "canteen", "CS2", 20, now=at("12:00:05"))["action"], "duplicate")
        self.assertEqual(rules.station_scan(self.c, "canteen", "CS2", 20, now=at("12:00:20"))["action"], "served")
        self.assertFalse(rules.station_scan(self.c, "canteen", "nope", now=at("12:01"))["ok"])
        lib = reports.station_day(self.c, "library", "2026-11-16")
        can = reports.station_day(self.c, "canteen", "2026-11-16")
        self.assertEqual((lib["visits"], lib["inside"], can["total"], can["visits"]), (1, 0, 85.5, 3))
        self.assertIn("Reyes, Juan", reports.station_csv(self.c, "canteen", "2026-11"))

    def test_canteen_amounts_as_typed(self):
        from bantaytap.app import parse_amount, ApiError
        for typed, want in (("35", 35), ("25.50", 25.5), ("25,50", 25.5), ("1,000", 1000), ("1,250.75", 1250.75),
                            ("₱ 40", 40), ("", None), (None, None)):
            self.assertEqual(parse_amount(typed), want, typed)
        for bad in ("abc", "-5", "nan", "12,3456"):
            with self.assertRaises(ApiError):
                parse_amount(bad)

    def test_dropout_warning(self):
        start = datetime(2026, 10, 19)
        days = [start + timedelta(days=i) for i in range(28) if (start + timedelta(days=i)).weekday() < 5]
        for i, d in enumerate(days):
            ds = d.strftime("%Y-%m-%d")
            self.c.execute("INSERT INTO attendance(student_id, date, time_in, late, time_out) VALUES(?, ?, '07:00:00', 0, '16:00:00')",
                           (self.ids["S2"], ds))
            if i < len(days) - 5:
                self.c.execute("INSERT INTO attendance(student_id, date, time_in, late, time_out) VALUES(?, ?, '07:00:00', 0, '16:00:00')",
                               (self.ids["S1"], ds))
            if i < 6:
                self.c.execute("INSERT INTO attendance(student_id, date, time_in, late, time_out) VALUES(?, ?, '07:40:00', 1, '16:00:00')",
                               (self.ids["S3"], ds))
        result = reports.risk(self.c, now=at("10:00", "2026-11-16"))
        by = {s["student_no"]: s for s in result["students"]}
        self.assertEqual(by["S1"]["level"], "high")
        self.assertEqual(by["S1"]["streak"], 5)
        self.assertEqual(by["S3"]["level"], "high")
        self.assertNotIn("S2", by)
        self.assertEqual(jobs.early_warning(self.c, at("10:00", "2026-11-16")), 1)
        body = self.outbox("warning")[0]["body"]
        self.assertIn("Santos, Maria", body)
        self.assertEqual(jobs.early_warning(self.c, at("10:00", "2026-11-17")), 0)  # not repeated

    def test_section_history_keeps_past_forms(self):
        other = self.c.execute("INSERT INTO sections(grade, name, profile_id) VALUES('Grade 7', 'Bonifacio', ?)",
                               (self.pid,)).lastrowid
        days = ("2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06")
        for d in days:
            for k in ("S1", "S2"):
                self.c.execute("INSERT INTO attendance(student_id, date, time_in, late, time_out) VALUES(?, ?, '07:00:00', 0, '16:00:00')",
                               (self.ids[k], d))
        hist = lambda sid: self.c.execute("SELECT * FROM section_history WHERE student_id = ? ORDER BY id",  # noqa
                                          (sid,)).fetchall()
        self.assertEqual([(h["section_id"], h["kind"]) for h in hist(self.ids["S1"])], [(self.sec, "start")])
        # Maria moves to Grade 7 Bonifacio on Nov 6 (the trigger uses today's date; set it to Nov 6)
        self.c.execute("UPDATE students SET section_id = ? WHERE id = ?", (other, self.ids["S1"]))
        h = hist(self.ids["S1"])
        self.assertEqual([(x["section_id"], x["kind"], x["end_date"] == "") for x in h],
                         [(self.sec, "start", False), (other, "transfer", True)])
        self.c.execute("UPDATE section_history SET end_date = '2026-11-06' WHERE id = ?", (h[0]["id"],))
        self.c.execute("UPDATE section_history SET start_date = '2026-11-06' WHERE id = ?", (h[1]["id"],))
        now = at("16:00", "2026-11-06")

        old = sf2.build(self.c, self.sec, "2026-11", now)
        maria = [p for p in old["females"] if p["name"].startswith("SANTOS")][0]
        self.assertEqual(maria["marks"][:4], ["", "", "", ""])
        self.assertEqual(maria["present"][:4], [True, True, True, False])     # Nov 6 is in the new section
        self.assertEqual(maria["absent"], 0)
        self.assertEqual(maria["remark"], "T/O 2026-11-06 to Grade 7 Bonifacio (same school)")
        self.assertEqual(old["summary"]["T"]["t_out"], 1)
        self.assertEqual(old["summary"]["T"]["registered"], 2)                 # Juan, Ana
        new = sf2.build(self.c, other, "2026-11", now)
        maria = new["females"][0]
        self.assertEqual(maria["present"][:4], [False, False, False, True])
        self.assertEqual(maria["absent"], 0)                                   # not absent before she came
        self.assertEqual(maria["remark"], "T/I 2026-11-06 from Grade 7 Rizal (same school)")
        csv_old = reports.monthly_csv(self.c, self.sec, "2026-11", now)
        self.assertIn("Moved out 2026-11-06 to Grade 7 Bonifacio", csv_old)
        self.assertIn("Moved in 2026-11-06 from Grade 7 Rizal", reports.monthly_csv(self.c, other, "2026-11", now))
        # October, before the move: Maria is only in Rizal
        self.assertTrue(any(p["name"].startswith("SANTOS") for p in sf2.build(self.c, self.sec, "2026-10", now)["females"]))
        self.assertFalse(sf2.build(self.c, other, "2026-10", now)["females"])

        # the year-end move: November's form for Grade 7 Rizal still lists Juan and Ana, without T/O
        g8 = self.c.execute("INSERT INTO sections(grade, name, profile_id) VALUES('Grade 8', 'Rizal', ?)",
                            (self.pid,)).lastrowid
        app.State.db_path, app.State.backup_dir = self.path, os.path.join(self.dir.name, "bk")
        app.promote(self.c, "admin", [{"section_id": self.sec, "action": "move", "to_section_id": g8}], [], "")
        moved = hist(self.ids["S2"])
        self.assertEqual(moved[-1]["kind"], "move")
        self.assertGreater(moved[-1]["start_date"], datetime.now().strftime("%Y-%m-%d"))   # from tomorrow
        old = sf2.build(self.c, self.sec, "2026-11", now)
        juan = [p for p in old["males"] if p["name"].startswith("REYES")][0]
        self.assertEqual(juan["present"][:4], [True, True, True, True])
        self.assertEqual(juan["remark"], "")
        self.assertIn("CRUZ, ANA", [p["name"] for p in old["females"]])

    def test_sf2_export(self):
        self.c.execute("UPDATE students SET middle_name = 'Lopez' WHERE id = ?", (self.ids["S1"],))
        for d in ("2026-11-03", "2026-11-04", "2026-11-05"):
            self.c.execute("INSERT INTO attendance(student_id, date, time_in, late, time_out) VALUES(?, ?, '07:00:00', ?, '16:00:00')",
                           (self.ids["S1"], d, 1 if d == "2026-11-04" else 0))
            self.c.execute("INSERT INTO attendance(student_id, date, time_in, late, time_out) VALUES(?, ?, '07:00:00', 0, '16:00:00')",
                           (self.ids["S2"], d))
        self.c.execute("INSERT INTO holidays(date, note) VALUES('2026-11-02', 'All Souls')")
        db.put(self.c, "school_id", "301234")
        blob, data = sf2.sf2_xlsx(self.c, self.sec, "2026-11", at("16:00", "2026-11-05"))
        self.assertEqual(data["counted"], ["2026-11-03", "2026-11-04", "2026-11-05"])
        maria = [p for p in data["females"] if p["name"].startswith("SANTOS")][0]
        self.assertEqual(maria["name"], "SANTOS, MARIA LOPEZ")
        self.assertEqual(maria["marks"][:3], ["", sf2.LATE, ""])
        ana = [p for p in data["females"] if p["name"].startswith("CRUZ")][0]
        self.assertEqual((ana["absent"], ana["marks"][:3]), (2, ["x", "x", ""]))   # today: not before dismissal
        data = sf2.build(self.c, self.sec, "2026-11", at("16:40", "2026-11-05"))     # after the dismissal check
        ana = [p for p in data["females"] if p["name"].startswith("CRUZ")][0]
        self.assertEqual((ana["absent"], ana["marks"][:3]), (3, ["x", "x", "x"]))
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            sheet = z.read("xl/worksheets/sheet1.xml").decode()
            self.assertIn("301234", sheet)
            self.assertIn("SANTOS, MARIA LOPEZ", sheet)
            self.assertIn("xl/media/image2.wmf", z.namelist())   # the DepEd logo is kept

    def test_sf2_half_days(self):
        """Two taps a day: no tap-out after the dismissal check = lower half; no morning tap-in
        but a tap-out at dismissal = upper half (afternoon only)."""
        S1, S2, S3 = self.ids["S1"], self.ids["S2"], self.ids["S3"]
        ins = ("INSERT INTO attendance(student_id, date, time_in, time_out, late, in_method, out_method) "
               "VALUES(?, ?, ?, ?, ?, ?, ?)")
        for d in ("2026-11-03", "2026-11-04", "2026-11-05"):
            self.c.execute(ins, (S2, d, "07:00:00", "16:05:00", 0, "scan", "scan"))   # always present
        self.c.execute(ins, (S1, "2026-11-03", "07:00:00", None, 0, "scan", None))      # no tap-out
        self.c.execute(ins, (S1, "2026-11-04", "16:05:00", "16:05:00", 1, "pm_only", "scan"))  # afternoon only
        self.c.execute(ins, (S1, "2026-11-05", "07:50:00", None, 1, "scan", None))      # late, no tap-out
        self.c.execute(ins, (S3, "2026-11-03", "07:00:00", "10:00:00", 0, "scan", "early"))  # early exit
        self.c.execute(ins, (S3, "2026-11-04", "07:00:00", None, 0, "scan", None))      # forgot, then fixed
        self.c.execute(ins, (S3, "2026-11-05", "07:00:00", None, 0, "scan", None))      # no tap-out, today
        row = lambda data, start: [p for p in data["females"] + data["males"] if p["name"].startswith(start)][0]  # noqa
        # Nov 5 at 4:10 PM: the dismissal check (4:00 PM + 30 minutes) has not run, so today is not marked
        data = sf2.build(self.c, self.sec, "2026-11", at("16:10", "2026-11-05"))
        self.assertEqual(row(data, "SANTOS")["marks"][:3], [sf2.CUT, sf2.LATE, sf2.LATE])
        self.assertEqual(row(data, "SANTOS")["tardy"], 3)
        self.assertEqual(row(data, "SANTOS")["remark"], "")
        self.assertEqual(row(data, "CRUZ")["marks"][:3], [sf2.CUT, sf2.CUT, ""])   # early exit is not cleared by itself
        # after the dismissal check, today counts too
        data = sf2.build(self.c, self.sec, "2026-11", at("16:40", "2026-11-05"))
        self.assertEqual(row(data, "CRUZ")["marks"][:3], [sf2.CUT, sf2.CUT, sf2.CUT])
        self.assertEqual(row(data, "SANTOS")["remark"], "")          # not a DepEd remark
        self.assertIn("No tap-out or left early: 3, 5", reports.monthly_csv(self.c, self.sec, "2026-11", at("16:40", "2026-11-05")))
        self.assertEqual(row(data, "REYES")["marks"][:3], ["", "", ""])
        # the adviser decides: an approved early exit, and a forgotten tap-out; no text to the parent
        self.assertTrue(rules.afternoon_ok(self.c, S3, "2026-11-03", "adviser", "early")["ok"])
        self.assertTrue(rules.afternoon_ok(self.c, S3, "2026-11-04", "adviser", "forgot")["ok"])
        self.assertFalse(rules.afternoon_ok(self.c, S3, "2026-11-04", "adviser", "forgot")["ok"])  # already
        self.assertFalse(rules.afternoon_ok(self.c, S3, "2026-11-05", "adviser", "early")["ok"])   # no early exit
        self.assertFalse(rules.afternoon_ok(self.c, S2, "2026-11-03", "adviser", "forgot")["ok"])  # tapped out
        self.assertFalse(rules.afternoon_ok(self.c, S2, "2026-11-20", "adviser", "forgot")["ok"])  # no tap-in
        data = sf2.build(self.c, self.sec, "2026-11", at("16:40", "2026-11-05"))
        self.assertEqual(row(data, "CRUZ")["marks"][:3], ["", "", sf2.CUT])
        self.assertTrue(rules.afternoon_ok(self.c, S3, "2026-11-04", "adviser", "", undo=True)["ok"])
        data = sf2.build(self.c, self.sec, "2026-11", at("16:40", "2026-11-05"))
        self.assertEqual(row(data, "CRUZ")["marks"][:3], ["", sf2.CUT, sf2.CUT])
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM sms_outbox").fetchone()[0], 0)

    def test_year_end_move(self):
        g8 = self.c.execute("INSERT INTO sections(grade, name, profile_id) VALUES('Grade 8', 'Rizal', ?)",
                            (self.pid,)).lastrowid
        old8 = self.c.execute("INSERT INTO students(student_no, code, last_name, first_name, section_id) "
                              "VALUES('S9', 'C9', 'Old', 'Eight', ?)", (g8,)).lastrowid
        app.State.db_path, app.State.backup_dir = self.path, os.path.join(self.dir.name, "bk")
        r = app.promote(self.c, "admin", [
            {"section_id": self.sec, "action": "move", "to_section_id": g8},
            {"section_id": g8, "action": "move", "new_grade": "Grade 9", "new_name": "Rizal"},
        ], [self.ids["S3"]], "2027-2028")
        self.assertEqual((r["moved"], r["retained"]), (3, 1))
        sec_of = lambda sid: self.c.execute("SELECT section_id FROM students WHERE id = ?", (sid,)).fetchone()[0]  # noqa
        self.assertEqual(sec_of(self.ids["S1"]), g8)
        self.assertEqual(sec_of(self.ids["S3"]), self.sec)
        g9 = self.c.execute("SELECT id FROM sections WHERE grade = 'Grade 9'").fetchone()[0]
        self.assertEqual(sec_of(old8), g9)
        self.assertEqual(db.get(self.c, "school_year"), "2027-2028")
        self.assertTrue(os.path.isfile(r["backup"]))
        # learners who don't follow their section: a repeater put in another section, and one learner
        # moving to a different section than the rest of their class
        g9b = self.c.execute("INSERT INTO sections(grade, name, profile_id) VALUES('Grade 9', 'Mabini', ?)",
                             (self.pid,)).lastrowid
        g7b = self.c.execute("INSERT INTO sections(grade, name, profile_id) VALUES('Grade 7', 'Bonifacio', ?)",
                             (self.pid,)).lastrowid
        r = app.promote(self.c, "admin", [{"section_id": g8, "action": "move", "to_section_id": g9}], [], "",
                        [{"id": self.ids["S1"], "to_section_id": g9b},      # goes to Grade 9 Mabini
                         {"id": self.ids["S2"], "to_section_id": g7b},      # repeats, in Grade 7 Bonifacio
                         {"id": self.ids["S3"]}])                           # stays where they are
        self.assertEqual((r["retained"], r["transferred"]), (1, 2))
        self.assertEqual(sec_of(self.ids["S1"]), g9b)
        self.assertEqual(sec_of(self.ids["S2"]), g7b)
        self.assertEqual(sec_of(self.ids["S3"]), self.sec)
        with self.assertRaises(app.ApiError):
            app.promote(self.c, "admin", [{"section_id": g8, "action": "stay"}], [], "",
                        [{"id": self.ids["S1"], "to_section_id": 99999}])
        r = app.promote(self.c, "admin", [{"section_id": g9, "action": "graduate"}], [], "")
        self.assertEqual(r["graduated"], 1)
        self.assertEqual(self.c.execute("SELECT status FROM students WHERE id = ?", (old8,)).fetchone()[0], "graduated")


class FakeResponse:
    def __init__(self, status, body):
        self.status, self.body = status, body

    def read(self):
        return self.body.encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class SmsProviders(Base):
    def setUp(self):
        super().setUp()
        db.put(self.c, "sms_quiet_start", "")      # these tests send at the real clock time

    def test_sender_name(self):
        db.put(self.c, "school_name", "San Isidro National High School")
        self.assertEqual(sms.sender_name(self.c), "San Isidro")
        db.put(self.c, "sms_sender", "SINHS-Gate!")
        self.assertEqual(sms.sender_name(self.c), "SINHSGate")

    def test_semaphore_sends_with_school_sender(self):
        db.put(self.c, "sms_mode", "semaphore")
        db.put(self.c, "semaphore_apikey", "KEY123")
        db.put(self.c, "sms_sender", "SINHS")
        sms.queue(self.c, "09171234567", "Hello", "test")
        seen = {}

        def fake(req, timeout=0):
            seen["url"], seen["data"] = req.full_url, req.data.decode()
            return FakeResponse(200, json.dumps([{"message_id": 77, "status": "Queued"}]))
        with mock.patch("urllib.request.urlopen", fake):
            self.assertEqual(sms.send_pending(self.c), 1)
        self.assertIn("sendername=SINHS", seen["data"])
        self.assertIn("number=639171234567", seen["data"])
        row = self.outbox()[0]
        self.assertEqual((row["status"], row["channel"]), ("sent", "semaphore"))

    def test_no_internet_keeps_message_queued(self):
        import urllib.error
        db.put(self.c, "sms_mode", "semaphore")
        db.put(self.c, "semaphore_apikey", "KEY123")
        sms.queue(self.c, "09171234567", "Hello", "test")

        def down(req, timeout=0):
            raise urllib.error.URLError("no route")
        with mock.patch("urllib.request.urlopen", down):
            self.assertEqual(sms.send_pending(self.c, now=at("08:00")), 0)
        row = self.outbox()[0]
        self.assertEqual((row["status"], row["attempts"]), ("queued", 1))
        self.assertTrue(row["next_try"] > "2026-11-16 08:00:00")
        # not due yet
        with mock.patch("urllib.request.urlopen", down):
            self.assertEqual(sms.send_pending(self.c, now=at("08:00:30")), 0)
        self.assertEqual(self.outbox()[0]["attempts"], 1)

    def test_service_that_refuses_with_200(self):
        db.put(self.c, "sms_mode", "http")
        db.put(self.c, "http_url", "https://textbelt.com/text")
        db.put(self.c, "http_body", "phone={phone}&message={message}&key=textbelt")
        sms.queue(self.c, "09171234567", "Hello", "test")
        with mock.patch("urllib.request.urlopen",
                        lambda req, timeout=0: FakeResponse(200, '{"success": false, "error": "Out of quota"}')):
            sms.send_pending(self.c)
        row = self.outbox()[0]
        self.assertEqual(row["status"], "failed")
        self.assertIn("Out of quota", row["error"])

    def test_custom_http_service_json(self):
        db.put(self.c, "sms_mode", "http")
        db.put(self.c, "http_url", "https://sms.example.com/send")
        db.put(self.c, "http_format", "json")
        db.put(self.c, "http_body", '{"to": "{phone09}", "text": "{message}", "from": "{sender}"}')
        db.put(self.c, "http_headers", "Authorization: Bearer {apikey}")
        db.put(self.c, "http_apikey", "TOKEN")
        sms.queue(self.c, "+639171234567", 'Quote " test', "test")
        seen = {}

        def fake(req, timeout=0):
            seen["data"], seen["auth"] = json.loads(req.data.decode()), req.get_header("Authorization")
            return FakeResponse(200, "ok")
        with mock.patch("urllib.request.urlopen", fake):
            self.assertEqual(sms.send_pending(self.c), 1)
        self.assertEqual(seen["data"], {"to": "09171234567", "text": 'Quote " test', "from": "Test School"})
        self.assertEqual(seen["auth"], "Bearer TOKEN")


class ApiUpgrades(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        app.State.fails.clear()          # another test class may have locked out 127.0.0.1
        cls.server = app.make_server(cls.dir.name, 0, "127.0.0.1")
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.cookie = ""

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def call(self, method, path, data=None, cookie=True):
        h = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Content-Type": "application/json"}
        if cookie and ApiUpgrades.cookie:
            headers["Cookie"] = ApiUpgrades.cookie
        h.request(method, path, json.dumps(data) if data is not None else None, headers)
        resp = h.getresponse()
        raw = resp.read()
        set_cookie = resp.getheader("Set-Cookie")
        ctype = resp.getheader("Content-Type") or ""
        h.close()
        if "json" in ctype:
            return resp.status, json.loads(raw), set_cookie
        return resp.status, raw, set_cookie

    def login(self, username, password, area="dashboard"):
        status, body, cookie = self.call("POST", "/api/login", {"username": username, "password": password,
                                                                "area": area}, cookie=False)
        if status == 200:
            ApiUpgrades.cookie = cookie.split(";")[0]
        return status, body

    def test_flow(self):
        self.assertEqual(self.call("POST", "/api/setup", {
            "school_name": "San Isidro National High School", "school_id": "301234", "school_year": "2026-2027",
            "name": "Admin", "username": "admin", "password": "Admin-pass-1"})[0], 200)
        self.login("admin", "Admin-pass-1")
        self.assertEqual(self.call("POST", "/api/settings", {f"feature_{f}": "1" for f in db.FEATURES})[0], 200)
        s = self.call("GET", "/api/settings")[1]["settings"]
        self.assertEqual((s["sms_sender"], s["school_id"]), ("San Isidro", "301234"))

        # secrets are masked and a masked value does not overwrite
        self.call("POST", "/api/settings", {"semaphore_apikey": "abcdef123456", "sms_sender": "SINHS"})
        masked = self.call("GET", "/api/settings")[1]["settings"]["semaphore_apikey"]
        self.assertTrue(masked.endswith("3456") and masked.startswith("•"))
        self.call("POST", "/api/settings", {"semaphore_apikey": masked})
        c = db.connect(os.path.join(self.dir.name, "bantaytap.db"))
        self.assertEqual(db.get(c, "semaphore_apikey"), "abcdef123456")
        self.assertEqual(self.call("POST", "/api/settings", {"sms_mode": "carrier-pigeon"})[0], 400)

        pid = self.call("GET", "/api/sections")[1]["profiles"][0]["id"]
        bad_lunch = {"id": pid, "name": "Regular", "in_open": "05:30", "late_after": "07:30", "absent_cutoff": "08:00",
                     "out_start": "16:00", "grace_min": 15, "lunch_enabled": True, "lunch_out": "13:00", "lunch_in": "12:00"}
        self.assertEqual(self.call("POST", "/api/profile", bad_lunch)[0], 400)
        self.assertEqual(self.call("POST", "/api/profile", dict(bad_lunch, lunch_out="11:30", lunch_in="13:00"))[0], 200)
        self.assertEqual(self.call("GET", "/api/sections")[1]["profiles"][0]["lunch_enabled"], 1)

        sec = self.call("POST", "/api/section", {"grade": "Grade 7", "name": "Rizal", "profile_id": pid})[1]["id"]
        csv_text = ("student_no,last_name,first_name,middle_name,sex,grade,section,parent_phone\n"
                    "100,Santos,Maria,Lopez,F,Grade 7,Rizal,09171234567\n"
                    "101,Reyes,Juan,,male,Grade 7,Rizal,\n")
        r = self.call("POST", "/api/students/import", {"csv": csv_text})[1]
        self.assertEqual(r["added"], 2)
        students = self.call("GET", "/api/students")[1]["students"]
        self.assertEqual(sorted(s["sex"] for s in students), ["F", "M"])
        maria = [s for s in students if s["student_no"] == "100"][0]

        # one code space for students, guardians and staff
        r = self.call("POST", "/api/staff", {"staff_no": "100", "last_name": "Lim", "first_name": "Rosa"})
        self.assertEqual(r[0], 400)
        r = self.call("POST", "/api/staff", {"staff_no": "E1", "last_name": "Lim", "first_name": "Rosa",
                                             "position": "Teacher I"})
        self.assertEqual(r[0], 200)
        r = self.call("POST", "/api/guardian", {"name": "Lola Nena", "relation": "Grandmother",
                                                "student_ids": [maria["id"]]})[1]
        self.assertTrue(r["code"].startswith("G"))
        g = self.call("GET", "/api/guardians")[1]["guardians"][0]
        self.assertEqual(g["students"][0]["name"], "Maria Santos")
        cards = self.call("GET", f"/api/cards?type=guardian&ids={g['id']}")[1]
        self.assertEqual(cards["cards"][0]["extra"], ["Maria Santos (Grade 7 Rizal)"])

        # status change: dropped students leave the active list but stay on the SF2 for that month
        edit = dict(maria, status="dropped", status_reason="b.6 Lack of interest", status_date="2026-11-10")
        self.assertEqual(self.call("POST", "/api/student", edit)[0], 200)
        self.assertEqual(len(self.call("GET", "/api/students")[1]["students"]), 1)
        self.assertEqual(len(self.call("GET", "/api/students?status=dropped")[1]["students"]), 1)
        status, body, _ = self.call("GET", f"/api/sf2.xlsx?section={sec}&month=2026-11")
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(body)) as z:
            self.assertIn("DROPPED 2026-11-10", z.read("xl/worksheets/sheet1.xml").decode())

        self.assertEqual(self.call("POST", "/api/holiday", {"date": "2026-12-25", "note": "Christmas"})[0], 200)
        self.assertEqual(len(self.call("GET", "/api/holidays?from=2026-01-01")[1]["holidays"]), 1)
        self.assertEqual(self.call("GET", "/api/risk")[0], 200)
        self.assertEqual(self.call("GET", "/api/scanner")[0], 200)

        # station account: works on /station, not on the dashboard
        st_pw = self.call("POST", "/api/user", {"username": "canteen1", "name": "Canteen", "role": "station"})[1]["temp_password"]
        self.assertEqual(self.login("canteen1", st_pw)[0], 403)
        self.assertEqual(self.login("canteen1", st_pw, "station")[0], 200)
        r = self.call("POST", "/api/station/scan", {"station": "canteen", "code": "E1", "amount": "35"})[1]
        self.assertEqual((r["ok"], r["amount"]), (True, 35.0))
        self.assertEqual(self.call("GET", "/api/station/state?station=canteen")[1]["total"], 35.0)
        self.assertEqual(self.call("GET", "/api/day")[0], 403)

        # SMS test with test mode on explains itself
        self.login("admin", "Admin-pass-1")
        r = self.call("POST", "/api/sms/test", {"phone": "09171234567"})[1]
        self.assertIn("Test mode", r["message"])
        self.assertEqual(self.call("GET", "/api/gate/events?after=0")[1]["events"], [])
        for page in ("/gate", "/app", "/station", "/print", "/static/img/kleis-logo.png"):
            self.assertEqual(self.call("GET", page)[0], 200, page)


if __name__ == "__main__":
    unittest.main()


class AccountsAndRemote(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        app.State.fails.clear()
        cls.server = app.make_server(cls.dir.name, 0, "127.0.0.1")
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def call(self, method, path, data=None, cookie="", remote=False):
        h = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Content-Type": "application/json"}
        if cookie:
            headers["Cookie"] = cookie
        if remote:
            headers.update({"CF-Connecting-IP": "203.0.113.9", "X-Forwarded-Proto": "https", "Cf-Ray": "abc"})
        h.request(method, path, json.dumps(data) if data is not None else None, headers)
        r = h.getresponse()
        raw = r.read()
        sc = r.getheader("Set-Cookie") or ""
        ctype = r.getheader("Content-Type") or ""
        h.close()
        body = json.loads(raw) if "json" in ctype else raw
        return r.status, body, sc.split(";")[0], sc

    def test_teacher_accounts_and_remote_rules(self):
        self.assertEqual(self.call("POST", "/api/setup", {"school_name": "S", "name": "Boss", "username": "boss",
                                                          "password": "Boss-pass-1"}, remote=True)[0], 403)
        self.assertEqual(self.call("POST", "/api/setup", {"school_name": "S", "name": "Boss", "username": "boss",
                                                          "password": "Boss-pass-1"})[0], 200)
        _, _, admin, _ = self.call("POST", "/api/login", {"username": "boss", "password": "Boss-pass-1"})
        pid = self.call("GET", "/api/sections", cookie=admin)[1]["profiles"][0]["id"]
        a = self.call("POST", "/api/section", {"grade": "G7", "name": "A", "profile_id": pid}, admin)[1]["id"]
        b = self.call("POST", "/api/section", {"grade": "G7", "name": "B", "profile_id": pid}, admin)[1]["id"]
        sa = self.call("POST", "/api/student", {"student_no": "1", "last_name": "Ana", "first_name": "A", "section_id": a}, admin)[1]["id"]
        sb = self.call("POST", "/api/student", {"student_no": "2", "last_name": "Ben", "first_name": "B", "section_id": b}, admin)[1]["id"]

        self.assertEqual(self.call("POST", "/api/user", {"username": "x", "name": "X", "section_ids": [a]}, admin)[0], 400)
        self.assertEqual(self.call("POST", "/api/user", {"username": "mcruz", "name": "Maria Cruz"}, admin)[0], 400)
        r = self.call("POST", "/api/user", {"username": "mcruz", "name": "Maria Cruz", "section_ids": [a]}, admin)[1]
        temp = r["temp_password"]

        # from the internet: the gate is closed, the account works; gate PINs are personal
        self.call("POST", "/api/user", {"username": "guard1", "name": "Guard Uno", "role": "guard", "gate_pin": "5555"}, admin)
        self.assertEqual(self.call("POST", "/api/user", {"username": "guard2", "name": "Guard Dos", "role": "guard",
                                                         "gate_pin": "5555"}, admin)[0], 400)
        self.assertEqual(self.call("POST", "/api/gate/manual", {"pin": "5555", "student_id": sa, "action": "in"},
                                   remote=True)[0], 403)
        r = self.call("POST", "/api/gate/manual", {"pin": "5555", "student_id": sa, "action": "in"})
        self.assertTrue(r[1].get("ok"), r)
        log = self.call("GET", "/api/log", cookie=admin)[1]["log"]
        self.assertTrue(any(l["actor"] == "Guard Uno" and l["action"] == "manual_in" for l in log))
        self.assertEqual(self.call("POST", "/api/scan", {"code": "1"}, remote=True)[0], 403)
        self.assertEqual(self.call("GET", "/api/gate/state", remote=True)[0], 403)
        self.assertEqual(self.call("GET", "/gate", remote=True)[0], 302)
        self.assertEqual(self.call("POST", "/api/login", {"username": "mcruz", "password": "wrong"}, remote=True)[0], 403)
        st, body, t, raw = self.call("POST", "/api/login", {"username": "MCRUZ", "password": temp}, remote=True)
        self.assertEqual((st, body["must_change"]), (200, True))
        self.assertIn("Secure", raw)
        self.assertEqual(self.call("GET", "/api/day", cookie=t, remote=True)[0], 403)   # must change first
        self.assertEqual(self.call("POST", "/api/password", {"current": temp, "new": "short"}, t, True)[0], 400)
        self.assertEqual(self.call("POST", "/api/password", {"current": temp, "new": "Mabuhay-2026"}, t, True)[0], 200)

        day = self.call("GET", "/api/day", cookie=t, remote=True)[1]
        self.assertEqual([s["id"] for s in day["sections"]], [a])
        self.assertEqual([s["id"] for s in self.call("GET", "/api/sections", cookie=t, remote=True)[1]["sections"]], [a])
        self.assertEqual(self.call("GET", f"/api/day?section={b}", cookie=t, remote=True)[0], 403)
        self.assertEqual(self.call("GET", f"/api/sf2.xlsx?section={b}&month=2026-11", cookie=t, remote=True)[0], 403)
        self.assertEqual(self.call("GET", f"/api/sf2.xlsx?section={a}&month=2026-11", cookie=t, remote=True)[0], 200)
        self.assertEqual(self.call("GET", f"/api/history?student={sb}", cookie=t, remote=True)[0], 403)
        self.assertEqual(self.call("GET", f"/api/history?student={sa}", cookie=t, remote=True)[0], 200)
        self.assertEqual(self.call("POST", "/api/excuse", {"student_id": sb, "date": "2026-11-16"}, t, True)[0], 403)
        self.assertEqual(self.call("GET", "/api/students", cookie=t, remote=True)[0], 403)
        log = self.call("GET", "/api/log", cookie=admin)[1]["log"]
        self.assertTrue(any(l["actor"] == "Maria Cruz" and l["action"] == "download" for l in log))

        # sessions survive in the database; deactivating the account ends them
        self.assertEqual(self.call("GET", "/api/me", cookie=t, remote=True)[1]["name"], "Maria Cruz")
        uid = [u for u in self.call("GET", "/api/users", cookie=admin)[1]["users"] if u["username"] == "mcruz"][0]["id"]
        self.call("POST", "/api/user", {"id": uid, "username": "mcruz", "name": "Maria Cruz", "section_ids": [a],
                                        "active": False}, admin)
        self.assertEqual(self.call("GET", "/api/me", cookie=t, remote=True)[0], 401)
        # reset gives a new temporary password
        self.call("POST", "/api/user", {"id": uid, "username": "mcruz", "name": "Maria Cruz", "section_ids": [a]}, admin)
        temp2 = self.call("POST", "/api/user/reset", {"id": uid}, admin)[1]["temp_password"]
        self.assertEqual(self.call("POST", "/api/login", {"username": "mcruz", "password": temp2})[0], 200)


    def test_zz_online_copy_link_and_script(self):
        # runs after test_teacher_accounts_and_remote_rules, which set the school up
        _, _, admin, _ = self.call("POST", "/api/login", {"username": "boss", "password": "Boss-pass-1"})
        st, body, _, _ = self.call("POST", "/api/settings", {"cloud_url": "https://online.example.com/sinhs"}, admin)
        self.assertEqual(st, 400)
        dev = "https://script.google.com/macros/s/" + "A" * 40 + "/dev"
        st, body, _, _ = self.call("POST", "/api/settings", {"cloud_url": dev}, admin)
        self.assertIn("/exec", body["error"])
        good = "https://script.google.com/a/macros/deped.gov.ph/s/" + "B" * 40 + "/exec"
        self.assertEqual(self.call("POST", "/api/settings", {"cloud_url": good + "?usp=sharing"}, admin)[0], 200)
        self.assertEqual(self.call("GET", "/api/users", cookie=admin)[1]["cloud"]["url"], good)
        st, body, _, _ = self.call("POST", "/api/cloud/script", {}, admin)
        self.assertEqual(st, 200)
        self.assertIn("function doPost(e)", body["script"])
        self.assertNotIn("__UPLOAD_KEY__", body["script"])
        again = self.call("POST", "/api/cloud/script", {}, admin)[1]["script"]
        self.assertEqual(body["script"], again)                 # the same key every time
        self.assertEqual(self.call("POST", "/api/cloud/script", {}, remote=True)[0], 401)


class TeacherMessages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        app.State.fails.clear()
        cls.server = app.make_server(cls.dir.name, 0, "127.0.0.1")
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    call = AccountsAndRemote.call

    def test_teacher_texts_own_parents_only(self):
        self.call("POST", "/api/setup", {"school_name": "SINHS", "name": "Boss", "username": "boss", "password": "Boss-pass-1"})
        _, _, admin, _ = self.call("POST", "/api/login", {"username": "boss", "password": "Boss-pass-1"})
        pid = self.call("GET", "/api/sections", cookie=admin)[1]["profiles"][0]["id"]
        a = self.call("POST", "/api/section", {"grade": "Grade 7", "name": "Rizal", "profile_id": pid}, admin)[1]["id"]
        b = self.call("POST", "/api/section", {"grade": "Grade 8", "name": "Mabini", "profile_id": pid}, admin)[1]["id"]
        for no, sec, phone in (("1", a, "09171111111"), ("2", a, "09171111111"), ("3", a, "09172222222"), ("4", b, "09173333333")):
            self.call("POST", "/api/student", {"student_no": no, "last_name": "L" + no, "first_name": "F",
                                               "section_id": sec, "parent_phone": phone}, admin)
        temp = self.call("POST", "/api/user", {"username": "mcruz", "name": "Ms Cruz", "section_ids": [a]}, admin)[1]["temp_password"]
        _, _, t, _ = self.call("POST", "/api/login", {"username": "mcruz", "password": temp})
        self.call("POST", "/api/password", {"current": temp, "new": "Teacher-pass-1"}, t)

        prev = self.call("POST", "/api/announce", {"section_id": a, "body": "PTA meeting Friday 3 PM, Room 5.", "preview": True}, t)[1]
        self.assertEqual(prev["parents"], 2)                       # siblings share one number
        self.assertEqual(prev["text"], "SINHS (Grade 7 Rizal): PTA meeting Friday 3 PM, Room 5. - Ms Cruz")
        self.assertEqual(self.call("GET", "/api/announcements", cookie=t)[1]["used_today"], 0)
        self.assertEqual(self.call("POST", "/api/announce", {"section_id": b, "body": "Hi"}, t)[0], 403)
        self.assertEqual(self.call("POST", "/api/announce", {"body": "Hi everyone"}, t)[0], 400)
        r = self.call("POST", "/api/announce", {"section_id": a, "body": "PTA meeting Friday 3 PM, Room 5."}, t)[1]
        self.assertEqual(r["queued"], 2)
        lst = self.call("GET", "/api/announcements", cookie=t)[1]
        self.assertEqual((lst["used_today"], lst["messages"][0]["parents"], lst["messages"][0]["sent_by"]), (1, 2, "Ms Cruz"))

        self.call("POST", "/api/settings", {"teacher_msg_limit": "1"}, admin)
        self.assertEqual(self.call("POST", "/api/announce", {"section_id": a, "body": "Again"}, t)[0], 429)
        self.call("POST", "/api/settings", {"teacher_messages": "0", "teacher_msg_limit": "5"}, admin)
        self.assertEqual(self.call("POST", "/api/announce", {"section_id": a, "body": "Again"}, t)[0], 403)
        # the admin can still text the whole school
        self.assertEqual(self.call("POST", "/api/announce", {"body": "No classes Monday."}, admin)[1]["queued"], 3)


GAS_URL = "https://script.google.com/macros/s/AKfycbx" + "A" * 40 + "/exec"


class OnlineCopy(Base):
    def capture(self, sent, answer=None):
        def fake(req, timeout=0):
            self.assertEqual(req.full_url, GAS_URL)
            body = json.loads(req.data)
            self.assertEqual(body["key"], db.get(self.c, "cloud_token"))
            sent.append(req.data.decode())
            return FakeResponse(200, json.dumps(answer or {"ok": True, "saved": len(body["parts"])}))
        return mock.patch("urllib.request.OpenerDirector.open", lambda self_, req, timeout=0: fake(req, timeout))

    @staticmethod
    def parts(sent):
        return [p for body in sent for p in json.loads(body)["parts"]]

    def test_sync_sends_only_changes_and_safe_users(self):
        from bantaytap import cloud
        import hashlib as hl
        self.c.execute("INSERT INTO users(username, name, role, sections, pw_hash, must_change, cloud_hash) "
                       "VALUES('MCruz', 'Ms Cruz', 'teacher', ?, 'x', 0, ?)", (str(self.sec), cloud.cloud_hash("Teacher-pass-1")))
        self.c.execute("INSERT INTO users(username, name, role, pw_hash, gate_pin) VALUES('guard1', 'Guard', 'guard', 'x', 'y')")
        self.assertEqual(cloud.sync(self.c), 0)            # not set up: nothing happens
        script = cloud.google_script(self.c)              # makes the upload key
        key = db.get(self.c, "cloud_token")
        self.assertGreater(len(key), 30)
        self.assertIn(f"var UPLOAD_KEY = '{key}';", script)
        db.put(self.c, "cloud_url", GAS_URL)
        rules.scan(self.c, "CS1", at("07:00"))
        sent = []
        with self.capture(sent):
            cloud.sync(self.c, now=at("08:30"))
            parts = [p["p"] for p in self.parts(sent)]
            self.assertEqual(parts[0], "users")
            self.assertIn(f"sec:{self.sec}", parts)
            self.assertIn(f"sf2:{self.sec}:2026-11", parts)
            self.assertEqual(parts[-1], "meta")
            data = {p["p"]: p["d"] for p in self.parts(sent)}
            users = json.loads(data["users"])
            self.assertEqual([u["u"] for u in users], ["mcruz"])          # guards are never sent
            salt, digest = users[0]["h"].split("$")[1:]
            self.assertEqual(hl.pbkdf2_hmac("sha256", b"Teacher-pass-1", bytes.fromhex(salt), 10000).hex(), digest)
            sec = json.loads(data[f"sec:{self.sec}"])
            self.assertEqual(sec["day"]["counts"]["present"], 1)
            import base64
            self.assertEqual(base64.b64decode(data[f"sf2:{self.sec}:2026-11"])[:2], b"PK")
            sent.clear()
            cloud.sync(self.c, now=at("08:35"))
            self.assertEqual([p["p"] for p in self.parts(sent)], ["meta"])      # nothing else changed
            sent.clear()
            rules.scan(self.c, "CS2", at("08:36"))
            cloud.sync(self.c, now=at("08:40"))
            self.assertEqual([p["p"] for p in self.parts(sent)], [f"sec:{self.sec}", "meta"])
        self.assertEqual(db.get(self.c, "cloud_last_ok"), "2026-11-16 08:40")

    def test_nothing_is_lost_without_internet(self):
        from bantaytap import cloud
        import urllib.error
        cloud.upload_key(self.c)
        db.put(self.c, "cloud_url", GAS_URL)
        sent = []
        with self.capture(sent):
            cloud.sync(self.c, now=at("08:00"))
        rules.scan(self.c, "CS1", at("08:01"))

        def offline(self_, req, timeout=0):
            raise urllib.error.URLError("no internet")
        with mock.patch("urllib.request.OpenerDirector.open", offline):
            with self.assertRaises(cloud.CloudError):
                cloud.sync(self.c, now=at("08:05"))
        self.assertIn("No internet", db.get(self.c, "cloud_last_error"))
        sent.clear()
        with self.capture(sent):                           # internet back: the change is sent then
            cloud.sync(self.c, now=at("08:10"))
        self.assertIn(f"sec:{self.sec}", [p["p"] for p in self.parts(sent)])
        self.assertEqual(db.get(self.c, "cloud_last_error"), "")
        with self.capture([], {"ok": False, "error": "wrong-key"}):
            with self.assertRaises(cloud.CloudError) as ctx:
                cloud.sync(self.c, now=at("08:15"), force=True)
        self.assertIn("different upload key", str(ctx.exception))

    def test_google_script_end_to_end(self):
        import shutil
        import subprocess
        from bantaytap import cloud
        if not shutil.which("node"):
            self.skipTest("node is not installed")
        self.c.execute("INSERT INTO users(username, name, role, sections, pw_hash, must_change, cloud_hash) "
                       "VALUES('MCruz', 'Ms Cruz', 'teacher', ?, 'x', 0, ?)", (str(self.sec), cloud.cloud_hash("Teacher-pass-1")))
        other = self.c.execute("INSERT INTO sections(grade, name, profile_id) VALUES('Grade 8', 'Rizal', ?)", (self.pid,)).lastrowid
        script = cloud.google_script(self.c)
        db.put(self.c, "cloud_url", GAS_URL)
        rules.scan(self.c, "CS1", at("07:00"))
        sent = []
        with self.capture(sent):
            cloud.sync(self.c, now=at("08:30"))
        path = os.path.join(self.tmp, "gs.js") if hasattr(self, "tmp") else os.path.join(tempfile.mkdtemp(), "gs.js")
        with open(path, "w", encoding="utf-8") as f:
            f.write(script)
        steps = [["post", b] for b in sent] + [
            ["post", json.dumps({"key": "wrong", "parts": []})],
            ["call", "apiMe", "nothing"],
            ["call", "apiLogin", "mcruz", "wrong-pass"],
            ["call", "apiLogin", "MCruz", "Teacher-pass-1"],
            ["call", "apiMe", "$token"],
            ["call", "apiSection", "$token", self.sec],
            ["call", "apiSection", "$token", other],
            ["call", "apiSf2", "$token", self.sec, "2026-11"],
            ["get"]]
        res = subprocess.run(["node", os.path.join(os.path.dirname(__file__), "gas_harness.js"), path],
                             input=json.dumps(steps), capture_output=True, text=True, timeout=120)
        self.assertEqual(res.returncode, 0, res.stderr)
        out = json.loads(res.stdout)[len(sent):]
        self.assertEqual(out[0], {"ok": False, "error": "wrong-key"})
        self.assertIn("SIGNIN", out[1]["error"])
        self.assertEqual(out[2]["error"], "Wrong username or password.")
        self.assertIn("token", out[3])
        me = out[4]
        self.assertEqual(me["name"], "Ms Cruz")
        self.assertEqual([s["id"] for s in me["sections"]], [self.sec])
        self.assertEqual(me["sf2"], {str(self.sec): ["2026-11"]})
        self.assertEqual(json.loads(out[5])["day"]["counts"]["present"], 1)
        self.assertIn("not assigned", out[6]["error"])
        import base64
        self.assertTrue(out[7]["name"].endswith("2026-11.xlsx"))
        self.assertEqual(base64.b64decode(out[7]["data"])[:2], b"PK")
        self.assertIn("Bantay Tap Online", out[8]["title"])
        self.assertGreater(out[8]["size"], 20000)
