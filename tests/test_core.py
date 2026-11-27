"""Automated checks. Run from the project folder:  python -m unittest discover tests"""
import http.client
import json
import os
import sys
import tempfile
import threading
import unittest
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bantaytap import app, db, jobs, reports, rules, sms  # noqa: E402


def at(hhmm, day="2026-11-16"):
    return datetime.strptime(f"{day} {hhmm}", "%Y-%m-%d %H:%M:%S" if hhmm.count(":") == 2 else "%Y-%m-%d %H:%M")


class RulesTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "t.db")
        self.c = db.init(self.path)
        db.put(self.c, "school_name", "Test School")
        pid = self.c.execute("SELECT id FROM profiles").fetchone()["id"]
        self.sec = self.c.execute(
            "INSERT INTO sections(grade, name, profile_id, adviser_name, adviser_phone) "
            "VALUES('Grade 7', 'Rizal', ?, 'Ms Cruz', '+639171111111')", (pid,)).lastrowid
        self.pid = pid
        for no, last, first, phone in [("S1", "Santos", "Maria", "09171234567"),
                                       ("S2", "Reyes", "Juan", "09181234567"),
                                       ("S3", "Cruz", "Ana", "")]:
            self.c.execute(
                "INSERT INTO students(student_no, code, last_name, first_name, section_id, parent_phone) "
                "VALUES(?, ?, ?, ?, ?, ?)", (no, "C" + no, last, first, self.sec, sms.normalize_phone(phone)))

    def tearDown(self):
        self.c.close()
        self.dir.cleanup()

    def outbox(self, kind=None):
        sql = "SELECT * FROM sms_outbox" + (" WHERE kind = ?" if kind else "")
        return self.c.execute(sql, (kind,) if kind else ()).fetchall()

    def test_normal_day(self):
        r = rules.scan(self.c, "CS1", at("05:00"))
        self.assertFalse(r["ok"])
        self.assertIn("Too early", r["message"])
        r = rules.scan(self.c, "CS1", at("07:00:00"))
        self.assertEqual((r["ok"], r["action"], r["late"]), (True, "in", False))
        self.assertEqual(rules.scan(self.c, "CS1", at("07:00:03"))["action"], "duplicate")
        r = rules.scan(self.c, "CS1", at("10:00"))
        self.assertFalse(r["ok"])
        self.assertIn("Already logged in", r["message"])
        self.assertIn("4:00 PM", r["message"])
        self.assertFalse(rules.scan(self.c, "CS1", at("15:44"))["ok"])
        r = rules.scan(self.c, "CS1", at("15:45"))          # grace window opens 15 minutes early
        self.assertEqual((r["ok"], r["action"]), (True, "out"))
        r = rules.scan(self.c, "CS1", at("15:50"))
        self.assertIn("Already logged out", r["message"])
        bodies = [m["body"] for m in self.outbox()]
        self.assertEqual(len(bodies), 2)
        self.assertIn("Maria Santos arrived at school at 7:00 AM", bodies[0])
        self.assertIn("left school at 3:45 PM", bodies[1])

    def test_late_unknown_blocked_and_no_login(self):
        r = rules.scan(self.c, "CS2", at("07:45"))
        self.assertTrue(r["late"])
        self.assertIn("LATE", self.outbox("late")[0]["body"])
        self.assertIn("Unknown ID", rules.scan(self.c, "NOPE", at("07:00"))["message"])
        self.c.execute("UPDATE students SET blocked = 1 WHERE student_no = 'S3'")
        self.assertIn("blocked", rules.scan(self.c, "CS3", at("07:00"))["message"])
        self.c.execute("UPDATE students SET blocked = 0 WHERE student_no = 'S3'")
        r = rules.scan(self.c, "CS3", at("16:10"))         # no tap-in, taps out at dismissal
        self.assertTrue(r["ok"] and r.get("pm_only"))
        self.assertIn("afternoon only", r["message"])
        a = self.c.execute("SELECT * FROM attendance a JOIN students s ON s.id = a.student_id "
                           "WHERE s.code = 'CS3' AND a.date = ?", (at("16:10").strftime("%Y-%m-%d"),)).fetchone()
        self.assertEqual((a["in_method"], a["late"], bool(a["time_out"])), ("pm_only", 1, True))
        self.assertFalse(rules.scan(self.c, "CS3", at("16:20"))["ok"])   # already out

    def test_no_parent_phone_sends_nothing(self):
        self.assertTrue(rules.scan(self.c, "CS3", at("07:00"))["ok"])
        self.assertEqual(len(self.outbox()), 0)

    def test_override_and_early_exit(self):
        rules.scan(self.c, "CS1", at("07:00"))
        rules.scan(self.c, "CS2", at("07:00"))
        self.c.execute("INSERT INTO overrides(date, profile_id, out_start) VALUES('2026-11-16', ?, '12:00')",
                       (self.pid,))
        self.assertEqual(rules.scan(self.c, "CS1", at("11:50"))["action"], "out")
        sid = self.c.execute("SELECT id FROM students WHERE student_no = 'S2'").fetchone()["id"]
        self.assertFalse(rules.early_exit(self.c, sid, "  ", "guard", at("09:00"))["ok"])
        self.assertTrue(rules.early_exit(self.c, sid, "Fever", "guard", at("09:00"))["ok"])
        self.assertIn("Reason: Fever", self.outbox("early")[0]["body"])
        self.assertFalse(rules.early_exit(self.c, sid, "Again", "guard", at("09:05"))["ok"])
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM log WHERE action = 'early_exit'").fetchone()[0], 1)

    def test_new_day_starts_clean(self):
        rules.scan(self.c, "CS1", at("07:00"))               # never logs out
        r = rules.scan(self.c, "CS1", at("07:00", "2026-11-17"))
        self.assertEqual(r["action"], "in")

    def test_manual_entry(self):
        sid = self.c.execute("SELECT id FROM students WHERE student_no = 'S1'").fetchone()["id"]
        self.assertTrue(rules.manual_entry(self.c, sid, "in", "guard", at("07:10"))["ok"])
        self.assertFalse(rules.manual_entry(self.c, sid, "in", "guard", at("07:11"))["ok"])
        row = self.c.execute("SELECT * FROM attendance WHERE student_id = ?", (sid,)).fetchone()
        self.assertEqual(row["in_method"], "manual")
        self.assertTrue(rules.manual_entry(self.c, sid, "out", "teacher", at("16:00"))["ok"])

    def test_absent_alerts_and_teacher_count(self):
        self.assertEqual(jobs.absent_alerts(self.c, at("08:05")), 0)   # nobody scanned: no classes
        rules.scan(self.c, "CS1", at("07:00"))
        self.assertEqual(jobs.absent_alerts(self.c, at("07:55")), 0)   # before the cutoff
        self.assertEqual(jobs.absent_alerts(self.c, at("08:05")), 1)   # S2 has a phone, S3 has none
        self.assertEqual(jobs.absent_alerts(self.c, at("08:06")), 0)   # never twice
        self.assertIn("Juan Reyes has not tapped in as of", self.outbox("absent")[0]["body"])
        count = self.outbox("count")
        self.assertEqual(len(count), 1)
        self.assertIn("Grade 7 Rizal: 1 present (0 late), 2 absent", count[0]["body"])

    def test_excused_student_gets_no_alert(self):
        rules.scan(self.c, "CS1", at("07:00"))
        sid = self.c.execute("SELECT id FROM students WHERE student_no = 'S2'").fetchone()["id"]
        self.c.execute("INSERT INTO excuses(student_id, date, note) VALUES(?, '2026-11-16', 'Sick')", (sid,))
        self.assertEqual(jobs.absent_alerts(self.c, at("08:05")), 0)
        day = reports.day(self.c, "2026-11-16", now=at("09:00"))[0]
        self.assertEqual(day["counts"]["excused"], 1)
        self.assertEqual(day["counts"]["absent"], 1)
        self.assertEqual(day["counts"]["inside"], 1)

    def test_monthly_sheet(self):
        rules.scan(self.c, "CS1", at("07:00"))
        rules.scan(self.c, "CS2", at("07:45"))
        rules.scan(self.c, "CS1", at("16:05"))
        text = reports.monthly_csv(self.c, self.sec, "2026-11", now=at("17:00"))
        lines = text.strip().split("\r\n")
        header = lines[2].split(",")
        col = header.index("16")
        rows = {line.split(",")[0]: line for line in lines[3:]}
        self.assertEqual(rows["S2"].split('"')[2].split(",")[col - 1], "L")
        self.assertTrue(rows["S3"].endswith(",0,0,1,0,"))
        self.assertTrue(rows["S1"].endswith(",1,0,0,0,"))
        self.assertTrue(rows["S2"].endswith("No tap-out or left early: 16"))     # CS2 never tapped out

    def test_sms_simulate_and_phone(self):
        self.assertEqual(sms.normalize_phone("0917 123 4567"), "+639171234567")
        self.assertEqual(sms.normalize_phone("+63 917 123 4567"), "+639171234567")
        self.assertEqual(sms.normalize_phone("12345"), "")
        rules.scan(self.c, "CS1", at("07:00"))
        self.assertEqual(sms.send_pending(self.c, now=at("07:01")), 1)
        self.assertEqual(self.outbox()[0]["status"], "simulated")

    def test_exceptions_only_texts(self):
        """Arrival on time and late arrival have their own switches: exceptions only = no text for
        an on-time arrival or a normal departure, but still one for a late arrival."""
        db.put(self.c, "sms_in", "0")
        db.put(self.c, "sms_out", "0")
        rules.scan(self.c, "CS1", at("07:00"))            # on time: no text
        rules.scan(self.c, "CS2", at("07:45"))            # late: text
        rules.scan(self.c, "CS1", at("16:10"))            # normal departure: no text
        kinds = [r["kind"] for r in self.outbox()]
        self.assertEqual(kinds, ["late"])
        db.put(self.c, "sms_late", "0")
        rules.scan(self.c, "CS3", at("07:50"))
        self.assertEqual(len(self.outbox()), 1)

    def test_old_arrival_switch_is_kept(self):
        """A school that turned arrivals off before 0.8.2 keeps late texts off too after updating."""
        self.c.execute("DELETE FROM settings WHERE key = 'sms_late'")
        db.put(self.c, "sms_in", "0")
        self.c.commit()
        self.c.close()
        self.c = db.init(self.path)
        self.assertEqual(db.get(self.c, "sms_late"), "0")

    def test_backup(self):
        target = jobs.backup(self.c, self.path, os.path.join(self.dir.name, "bk"), at("12:30"))
        self.assertTrue(os.path.getsize(target) > 0)


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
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
        if cookie and ApiTest.cookie:
            headers["Cookie"] = ApiTest.cookie
        h.request(method, path, json.dumps(data) if data is not None else None, headers)
        resp = h.getresponse()
        raw = resp.read()
        set_cookie = resp.getheader("Set-Cookie")
        h.close()
        try:
            body = json.loads(raw)
        except ValueError:
            body = raw.decode("utf-8", "replace")
        return resp.status, body, set_cookie

    def test_full_flow(self):
        self.assertFalse(self.call("GET", "/api/status")[1]["setup"])
        self.assertEqual(self.call("POST", "/api/scan", {"code": "X"})[0], 409)
        bad = {"school_name": "Demo School", "name": "Admin", "username": "admin", "password": "short"}
        self.assertEqual(self.call("POST", "/api/setup", bad)[0], 400)
        good = dict(bad, password="Admin-pass-1")
        self.assertEqual(self.call("POST", "/api/setup", good)[0], 200)
        self.assertEqual(self.call("POST", "/api/setup", good)[0], 409)

        self.assertEqual(self.call("GET", "/api/day", cookie=False)[0], 401)
        self.assertEqual(self.call("POST", "/api/login", {"username": "admin", "password": "nope"}, cookie=False)[0], 403)
        status, body, cookie = self.call("POST", "/api/login", {"username": "admin", "password": "Admin-pass-1"})
        self.assertEqual((status, body["role"]), (200, "admin"))
        ApiTest.cookie = cookie.split(";")[0]
        r = self.call("POST", "/api/user", {"username": "guard1", "name": "Guard One", "role": "guard"})
        self.assertEqual(r[0], 400)                                   # a guard needs a gate PIN
        r = self.call("POST", "/api/user", {"username": "guard1", "name": "Guard One", "role": "guard", "gate_pin": "2222"})
        self.assertEqual(r[0], 200)
        guard_pw = r[1]["temp_password"]
        self.assertEqual(self.call("POST", "/api/login", {"username": "guard1", "password": guard_pw}, cookie=False)[0], 403)
        # delete an account: only once it is turned off, never your own
        r = self.call("POST", "/api/user", {"username": "oops1", "name": "Made By Mistake", "role": "guard", "gate_pin": "3333"})
        oops = r[1]["id"]
        self.assertEqual(self.call("POST", "/api/user/delete", {"id": oops})[0], 400)          # still active
        self.call("POST", "/api/user", {"id": oops, "username": "oops1", "name": "Made By Mistake", "role": "guard",
                                       "active": False})
        self.assertEqual(self.call("POST", "/api/user/delete", {"id": oops})[0], 200)
        self.assertNotIn("oops1", [u["username"] for u in self.call("GET", "/api/users")[1]["users"]])
        me = [u for u in self.call("GET", "/api/users")[1]["users"] if u["username"] == "admin"][0]
        self.assertEqual(self.call("POST", "/api/user/delete", {"id": me["id"]})[0], 400)       # not yourself
        r = self.call("POST", "/api/user", {"username": "teach1", "name": "Teacher One", "role": "teacher",
                                            "section_ids": []})
        self.assertEqual(r[0], 400)                                   # a teacher needs sections

        profiles = self.call("GET", "/api/sections")[1]["profiles"]
        status, body, _ = self.call("POST", "/api/section", {
            "grade": "Grade 7", "name": "Rizal", "profile_id": profiles[0]["id"],
            "adviser_name": "Ms Cruz", "adviser_phone": "09171111111"})
        self.assertEqual(status, 200)
        section_id = body["id"]
        status, body, _ = self.call("POST", "/api/student", {
            "student_no": "20260001", "last_name": "Santos", "first_name": "Maria",
            "section_id": section_id, "parent_phone": "0917 123 4567"})
        self.assertEqual(status, 200)
        self.assertEqual(self.call("POST", "/api/student", {
            "student_no": "20260001", "last_name": "X", "first_name": "Y", "section_id": section_id})[0], 400)
        self.assertEqual(self.call("POST", "/api/student", {
            "student_no": "2", "last_name": "X", "first_name": "Y", "section_id": section_id,
            "parent_phone": "123"})[0], 400)

        csv_text = ("student_no,code,last_name,first_name,grade,section,parent_name,parent_phone\n"
                    "20260002,,Reyes,Juan,Grade 7,Rizal,Mr Reyes,09181234567\n"
                    "20260003,ABC3,Cruz,Ana,Grade 8,Bonifacio,,\n"
                    "20260004,,Bad,Phone,Grade 8,Bonifacio,,12\n")
        status, body, _ = self.call("POST", "/api/students/import", {"csv": csv_text})
        self.assertEqual((body["added"], body["updated"], len(body["errors"])), (2, 0, 1))
        self.assertEqual(len(self.call("GET", "/api/students")[1]["students"]), 3)

        status, body, _ = self.call("POST", "/api/scan", {"code": "does-not-exist"})
        self.assertEqual((status, body["ok"]), (200, False))
        status, body, _ = self.call("GET", "/api/gate/search?q=santos")
        self.assertEqual(body["students"][0]["name"], "Maria Santos")
        sid = body["students"][0]["id"]
        self.assertEqual(self.call("POST", "/api/gate/manual", {"pin": "0000", "student_id": sid, "action": "in"})[0], 403)
        status, body, _ = self.call("POST", "/api/gate/manual", {"pin": "2222", "student_id": sid, "action": "in"})
        self.assertTrue(body["ok"])
        state = self.call("GET", "/api/gate/state")[1]
        self.assertEqual((state["in_today"], state["inside"], state["total"]), (1, 1, 3))
        status, body, _ = self.call("POST", "/api/gate/early", {"pin": "2222", "student_id": sid, "reason": "Fever"})
        self.assertTrue(body["ok"])

        day = self.call("GET", "/api/day")[1]
        rizal = [s for s in day["sections"] if s["name"] == "Rizal"][0]
        maria = [s for s in rizal["students"] if s["student_no"] == "20260001"][0]
        self.assertEqual((maria["in_method"], maria["out_method"], maria["out_reason"]), ("manual", "early", "Fever"))

        self.assertEqual(self.call("POST", "/api/contact", {"name": "Police", "phone": "09190000000"})[0], 200)
        status, body, _ = self.call("POST", "/api/gate/emergency", {"pin": "2222", "parents": True})
        self.assertEqual((body["responders"], body["parents"]), (1, 2))
        self.assertTrue(self.call("GET", "/api/gate/state")[1]["emergency"])
        self.assertEqual(self.call("POST", "/api/gate/emergency/cancel", {"pin": "2222"})[1]["responders"], 1)

        status, body, _ = self.call("POST", "/api/announce", {"body": "PTA meeting on Friday at 3 PM."})
        self.assertEqual(body["queued"], 2)
        status, body, _ = self.call("GET", f"/api/monthly.csv?section={section_id}")
        self.assertEqual(status, 200)
        self.assertIn("Santos, Maria", body)
        self.assertEqual(self.call("POST", "/api/backup", {})[0], 200)
        self.assertEqual(self.call("GET", "/static/../app.py")[0], 404)

        # teacher can view and excuse but not edit students
        r = self.call("POST", "/api/user", {"username": "teach1", "name": "Teacher One", "role": "teacher",
                                            "section_ids": [section_id]})
        temp = r[1]["temp_password"]
        status, body, cookie = self.call("POST", "/api/login", {"username": "teach1", "password": temp}, cookie=False)
        ApiTest.cookie = cookie.split(";")[0]
        self.assertEqual(self.call("POST", "/api/password", {"current": temp, "new": "Teacher-pass-1"})[0], 200)
        self.assertEqual(self.call("GET", "/api/day")[0], 200)
        self.assertEqual(self.call("GET", "/api/students")[0], 403)
        self.assertEqual(self.call("POST", "/api/student", {"student_no": "9"})[0], 403)

    def test_zz_pin_lockout(self):
        for _ in range(5):
            self.call("POST", "/api/login", {"username": "admin", "password": "wrong-one"}, cookie=False)
        self.assertEqual(self.call("POST", "/api/login", {"username": "admin", "password": "Admin-pass-1"},
                                   cookie=False)[0], 429)


if __name__ == "__main__":
    unittest.main()
