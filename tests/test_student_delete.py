"""Deleting a student profile (Students > Delete). Run from the project folder:  python -m unittest discover tests"""
import http.client
import io
import json
import os
import sys
import tempfile
import threading
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bantaytap import app, db  # noqa: E402


class StudentDelete(unittest.TestCase):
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
        cls.dir.cleanup()

    def call(self, method, path, data=None, cookie=True):
        h = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {"Content-Type": "application/json"}
        if cookie and StudentDelete.cookie:
            headers["Cookie"] = StudentDelete.cookie
        h.request(method, path, json.dumps(data) if data is not None else None, headers)
        resp = h.getresponse()
        raw = resp.read()
        set_cookie = resp.getheader("Set-Cookie")
        ctype = resp.getheader("Content-Type") or ""
        h.close()
        return resp.status, (json.loads(raw) if "json" in ctype else raw), set_cookie

    def count(self, c, sql, *args):
        return c.execute(sql, args).fetchone()[0]

    def test_delete_student_profile(self):
        self.assertEqual(self.call("POST", "/api/setup", {
            "school_name": "Manticao NHS", "name": "Admin", "username": "admin", "password": "Admin-pass-1"})[0], 200)
        status, _, cookie = self.call("POST", "/api/login", {"username": "admin", "password": "Admin-pass-1"}, cookie=False)
        self.assertEqual(status, 200)
        StudentDelete.cookie = cookie.split(";")[0]
        self.call("POST", "/api/settings", {"feature_pickup": "1", "feature_library": "1"})

        pid = self.call("GET", "/api/sections")[1]["profiles"][0]["id"]
        sec = self.call("POST", "/api/section", {"grade": "Grade 7", "name": "Bonifacio", "profile_id": pid})[1]["id"]
        csv_text = ("student_no,last_name,first_name,sex,grade,section,parent_phone\n"
                    "123456000008,Aguilar,Kenneth,M,Grade 7,Bonifacio,09170000008\n"
                    "123456000025,Aquino,Camille,F,Grade 7,Bonifacio,09170000025\n")
        self.assertEqual(self.call("POST", "/api/students/import", {"csv": csv_text})[1]["added"], 2)
        students = {s["student_no"]: s for s in self.call("GET", "/api/students")[1]["students"]}
        ken, cam = students["123456000008"], students["123456000025"]
        g = self.call("POST", "/api/guardian", {"name": "Josefina Aguilar", "student_ids": [ken["id"], cam["id"]]})[1]

        # give both learners some history
        c = db.connect(os.path.join(self.dir.name, "bantaytap.db"))
        for sid in (ken["id"], cam["id"]):
            for day in ("2026-11-16", "2026-11-17"):
                c.execute("INSERT INTO attendance(student_id, date, time_in) VALUES(?, ?, '07:10:00')", (sid, day))
            c.execute("INSERT INTO excuses(student_id, date, note) VALUES(?, '2026-11-18', 'Sick')", (sid,))
            c.execute("INSERT INTO pickups(guardian_id, student_id, date, time) VALUES(?, ?, '2026-11-17', '16:05')",
                      (g["id"], sid))
            c.execute("INSERT INTO station_log(station, person_type, person_id, date, time, action) "
                      "VALUES('library', 'student', ?, '2026-11-17', '10:00:00', 'in')", (sid,))
            c.execute("INSERT INTO jobs_done(date, job, key) VALUES('2026-11-19', 'absent', ?)", (sid,))

        # only signed-in admins; a missing record is an error
        self.assertEqual(self.call("POST", "/api/student/delete", {"id": ken["id"]}, cookie=False)[0], 401)
        self.assertEqual(self.call("POST", "/api/student/delete", {"id": 999999})[0], 400)

        self.assertEqual(self.call("POST", "/api/student/delete", {"id": ken["id"]})[0], 200)
        left = self.call("GET", "/api/students?status=all")[1]["students"]
        self.assertEqual([s["student_no"] for s in left], ["123456000025"])
        for table, col in (("students", "id"), ("attendance", "student_id"), ("excuses", "student_id"),
                           ("pickups", "student_id"), ("guardian_students", "student_id"),
                           ("section_history", "student_id")):
            self.assertEqual(self.count(c, f"SELECT COUNT(*) FROM {table} WHERE {col} = ?", ken["id"]), 0, table)
        self.assertEqual(self.count(c, "SELECT COUNT(*) FROM station_log WHERE person_id = ?", ken["id"]), 0)
        self.assertEqual(self.count(c, "SELECT COUNT(*) FROM jobs_done WHERE key = ?", str(ken["id"])), 0)

        # the other learner and the pickup card are untouched
        self.assertEqual(self.count(c, "SELECT COUNT(*) FROM attendance WHERE student_id = ?", cam["id"]), 2)
        self.assertEqual(self.count(c, "SELECT COUNT(*) FROM excuses WHERE student_id = ?", cam["id"]), 1)
        self.assertEqual(self.count(c, "SELECT COUNT(*) FROM station_log WHERE person_id = ?", cam["id"]), 1)
        guard = self.call("GET", "/api/guardians")[1]["guardians"][0]
        self.assertEqual([s["name"] for s in guard["students"]], ["Camille Aquino"])
        self.assertIn("Aguilar, Kenneth", self.call("GET", "/api/log")[1]["log"][0]["detail"])

        # reports still work and no longer list the deleted learner
        status, body, _ = self.call("GET", f"/api/sf2.xlsx?section={sec}&month=2026-11")
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(body)) as z:
            sheet = z.read("xl/worksheets/sheet1.xml").decode() + z.read("xl/sharedStrings.xml").decode() \
                if "xl/sharedStrings.xml" in z.namelist() else z.read("xl/worksheets/sheet1.xml").decode()
        self.assertNotIn("AGUILAR", sheet.upper())
        self.assertIn("AQUINO", sheet.upper())
        self.assertNotIn("Aguilar", self.call("GET", f"/api/monthly.csv?section={sec}&month=2026-11")[1].decode())

        # a deleted ID code is free again
        self.assertEqual(self.call("POST", "/api/student", {
            "student_no": "123456000008", "last_name": "Aguilar", "first_name": "Kenneth", "section_id": sec})[0], 200)
        c.close()


if __name__ == "__main__":
    unittest.main()
