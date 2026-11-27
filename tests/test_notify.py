"""Teacher notifications (portal and Telegram) and the no time-out check."""
import os
import sys
import tempfile
import unittest
from datetime import datetime
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from bantaytap import db, notify, rules, sms, telegram  # noqa: E402


def at(hhmm):
    h, m = map(int, hhmm.split(":"))
    return datetime(2026, 11, 16, h, m)     # a Monday; the default schedule: absent 08:00, dismissal 16:00


class Notifications(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.c = db.init(os.path.join(self.dir.name, "t.db"))
        db.put(self.c, "school_name", "MNHS")
        pid = self.c.execute("SELECT id FROM profiles").fetchone()["id"]
        self.sec = self.c.execute("INSERT INTO sections(grade, name, profile_id) VALUES('Grade 7', 'Rizal', ?)",
                                  (pid,)).lastrowid
        self.other = self.c.execute("INSERT INTO sections(grade, name, profile_id) VALUES('Grade 8', 'Mabini', ?)",
                                    (pid,)).lastrowid
        self.ids = {}
        for no, last, first, sec in [("S1", "Santos", "Maria", self.sec), ("S2", "Reyes", "Juan", self.sec),
                                     ("S3", "Cruz", "Ana", self.sec), ("S4", "Lopez", "Jose", self.other)]:
            self.ids[no] = self.c.execute(
                "INSERT INTO students(student_no, code, last_name, first_name, section_id, parent_phone) "
                "VALUES(?, ?, ?, ?, ?, ?)", (no, "C" + no, last, first, sec, "+63917000000" + no[1])).lastrowid
        self.teacher = self.c.execute("INSERT INTO users(username, name, role, sections, pw_hash) "
                                      "VALUES('mcruz', 'Ms Cruz', 'teacher', ?, 'x')", (str(self.sec),)).lastrowid
        self.other_teacher = self.c.execute("INSERT INTO users(username, name, role, sections, pw_hash) "
                                            "VALUES('lgo', 'Mr Go', 'teacher', ?, 'x')", (str(self.other),)).lastrowid
        self.admin = self.c.execute("INSERT INTO users(username, name, role, pw_hash) "
                                    "VALUES('boss', 'Principal', 'admin', 'x')").lastrowid

    def tearDown(self):
        self.c.close()
        self.dir.cleanup()

    def notes(self, user):
        return self.c.execute("SELECT * FROM notifications WHERE user_id = ? ORDER BY id", (user,)).fetchall()

    def scan(self, no, hhmm):
        return rules.scan(self.c, "C" + no, at(hhmm))

    def test_nothing_on_a_day_without_scans(self):
        self.assertEqual(notify.run(self.c, at("17:00")), 0)
        self.assertEqual(self.notes(self.teacher), [])

    def test_morning_count_after_the_absent_cutoff_once(self):
        self.scan("S1", "07:00")
        self.scan("S2", "07:45")                      # late
        self.assertEqual(notify.morning_counts(self.c, at("07:50")), 0)       # before 08:00
        notify.morning_counts(self.c, at("08:01"))
        n = self.notes(self.teacher)
        self.assertEqual(len(n), 1)
        self.assertIn("Grade 7 Rizal", n[0]["title"])
        self.assertIn("Present: 2 (late: 1)", n[0]["body"])
        self.assertIn("Absent: 1", n[0]["body"])
        self.assertEqual(len(self.notes(self.other_teacher)), 1)              # their own section only
        self.assertIn("Grade 8 Mabini", self.notes(self.other_teacher)[0]["title"])
        admin = self.notes(self.admin)
        self.assertEqual(len(admin), 1)
        self.assertIn("Whole school", admin[0]["title"])
        self.assertIn("Present: 2 (late: 1)\nAbsent: 2", admin[0]["body"])
        notify.morning_counts(self.c, at("08:30"))                             # once a day
        self.assertEqual(len(self.notes(self.teacher)), 1)
        self.assertIn("Absent learners:\n1. Cruz, Ana", n[0]["body"])          # who is absent
        self.assertNotIn("Santos", n[0]["body"])
        self.assertIn("1. Lopez, Jose", self.notes(self.other_teacher)[0]["body"])
        self.assertNotIn("Absent learners", admin[0]["body"])                  # admin: counts only

    def test_advisory_and_subject_classes_come_separately(self):
        """Ms Lim advises Mabini and teaches English in Rizal: Mabini comes on its own, labeled
        ADVISORY; Rizal comes in her English message. Texts to teachers go only to advisers."""
        lim = self.c.execute("INSERT INTO users(username, name, role, sections, advisory, subject, pw_hash, phone, sms_on) "
                             "VALUES('lim', 'Ms Lim', 'teacher', ?, ?, 'English', 'x', '+639171112222', 1)",
                             (f"{self.sec},{self.other}", str(self.other))).lastrowid
        self.scan("S1", "07:00")
        self.scan("S4", "07:05")
        notify.morning_counts(self.c, at("08:01"))
        titles = [n["title"] for n in self.notes(lim)]
        self.assertEqual(len(titles), 2)
        self.assertTrue(any(t.startswith("ADVISORY · Grade 8 Mabini: attendance") for t in titles))
        eng = [n for n in self.notes(lim) if n["title"].startswith("ENGLISH · Your subject classes")][0]
        self.assertIn("Grade 7 Rizal: 1 present (0 late), 2 absent", eng["body"])
        self.assertIn("Absent: Cruz, Ana; Reyes, Juan", eng["body"])
        self.assertNotIn("Mabini", eng["body"])
        notify.morning_counts(self.c, at("08:30"))                    # once a day
        self.assertEqual(len(self.notes(lim)), 2)
        self.assertTrue(self.notes(self.teacher)[0]["title"].startswith("ADVISORY · Grade 7 Rizal"))  # before 0.8.0: all advisory
        # texts to teachers: only the section's advisers
        self.assertEqual(notify.sms_phones(self.c, self.other), ["+639171112222"])
        self.assertNotIn("+639171112222", notify.sms_phones(self.c, self.sec))
        # dismissal: Rizal in the English message, Mabini on its own
        notify.dismissal_check(self.c, at("16:31"))
        eng = [n for n in self.notes(lim) if n["title"].startswith("ENGLISH · Your subject classes: dismissal")][0]
        self.assertIn("Grade 7 Rizal: 1 did not tap out\nSantos, Maria", eng["body"])
        self.assertTrue(any(n["title"].startswith("ADVISORY · Grade 8 Mabini: dismissal check") for n in self.notes(lim)))

    def test_absent_whole_day_text_after_dismissal(self):
        """No tap-in and no tap-out all day: the parent gets "absent the whole day" after the dismissal
        check, once. A learner who came in the afternoon does not."""
        self.scan("S1", "07:00")
        notify.dismissal_check(self.c, at("16:31"))
        bodies = [r["body"] for r in self.c.execute("SELECT * FROM sms_outbox WHERE kind = 'absent_day'")]
        self.assertTrue(any("is marked absent the whole day" in b for b in bodies))
        n = len(bodies)
        notify.dismissal_check(self.c, at("16:45"))
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM sms_outbox WHERE kind = 'absent_day'").fetchone()[0], n)

    def test_absent_names_can_be_turned_off_and_are_capped(self):
        db.put(self.c, "notify_absent_names", "0")
        self.scan("S1", "07:00")
        notify.morning_counts(self.c, at("08:01"))
        body = self.notes(self.teacher)[0]["body"]
        self.assertIn("Absent: 2", body)
        self.assertNotIn("Absent learners", body)
        sec = {"students": [{"name": f"L{i}, F", "status": "absent"} for i in range(20)]}
        text = notify.absent_names(sec)
        self.assertIn("15. L14, F", text)
        self.assertNotIn("L15, F", text)
        self.assertTrue(text.endswith("+5 more (see the portal)"))

    def test_dismissal_check_tells_teachers_and_texts_parents(self):
        self.scan("S1", "07:00")
        self.scan("S2", "07:10")
        self.scan("S4", "07:20")
        self.scan("S1", "16:01")                     # S1 timed out; S2 and S4 did not
        self.assertEqual(notify.dismissal_check(self.c, at("16:20")), 0)       # dismissal + 30 minutes not yet
        notify.dismissal_check(self.c, at("16:31"))
        n = self.notes(self.teacher)[-1]
        self.assertIn("dismissal check (4:00 PM)", n["title"])
        self.assertIn("Tapped in today: 2\nTapped out: 1\nDid not tap out: 1", n["body"])
        self.assertIn("Reyes, Juan (tapped in 7:10 AM)", n["body"])
        texts = self.c.execute("SELECT * FROM sms_outbox WHERE kind = 'noout' ORDER BY phone").fetchall()
        self.assertEqual([t["phone"] for t in texts], ["+639170000002", "+639170000004"])
        self.assertIn("Juan Reyes tapped in at 7:10 AM but did not tap out at dismissal. Your child may have missed the afternoon",
                      texts[0]["body"])
        self.assertIn("Did not tap out: 2", self.notes(self.admin)[-1]["body"])
        notify.dismissal_check(self.c, at("17:00"))                            # once a day
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM sms_outbox WHERE kind = 'noout'").fetchone()[0], 2)
        db.put(self.c, "sms_noout", "0")

    def test_parent_texts_can_be_turned_off(self):
        db.put(self.c, "sms_noout", "0")
        self.scan("S2", "07:10")
        notify.dismissal_check(self.c, at("16:31"))
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM sms_outbox WHERE kind = 'noout'").fetchone()[0], 0)
        self.assertIn("Did not tap out: 1", self.notes(self.teacher)[-1]["body"])

    def test_early_warning_goes_to_teachers_without_texts(self):
        from datetime import timedelta
        from bantaytap import jobs
        db.put(self.c, "sms_warning", "0")                      # no texts to teachers
        start = datetime(2026, 11, 2, 7, 0)
        for d in range(10):                                     # Maria comes every school day, Juan never
            day = start + timedelta(days=d)
            if day.weekday() < 5:
                rules.scan(self.c, "CS1", day)
        jobs.early_warning(self.c, datetime(2026, 11, 13, 10, 0))
        n = [x for x in self.notes(self.teacher) if x["kind"] == "warning"]
        self.assertEqual(len(n), 1)
        self.assertIn("Reyes, Juan", n[0]["body"])
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM sms_outbox WHERE kind = 'warning'").fetchone()[0], 0)

    def test_texts_go_only_to_teachers_who_chose_them(self):
        self.scan("S2", "07:10")
        db.put(self.c, "sms_count", "1")
        from bantaytap import jobs
        jobs.absent_alerts(self.c, at("08:05"))
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM sms_outbox WHERE kind = 'count'").fetchone()[0], 0)
        self.c.execute("UPDATE users SET phone = '+639175550000', sms_on = 1 WHERE id = ?", (self.teacher,))
        notify.dismissal_check(self.c, at("16:31"))
        t = self.c.execute("SELECT * FROM sms_outbox WHERE kind = 'noout_teacher'").fetchall()
        self.assertEqual([x["phone"] for x in t], ["+639175550000"])
        self.assertIn("Grade 7 Rizal: 1 did not tap out today (dismissal 4:00 PM): Juan Reyes", t[0]["body"])
        # the portal always gets it, texts or not
        self.assertIn("Did not tap out: 1", self.notes(self.teacher)[-1]["body"])

    def test_telegram_link_and_delivery(self):
        db.put(self.c, "tg_token", "123456:" + "A" * 35)
        code = telegram.link_code(self.c, self.teacher, at("07:00").timestamp())
        sent = []

        def fake(tok, method, params=None, timeout=20):
            if method == "sendMessage":
                sent.append((params["chat_id"], params["text"]))
            return {}
        start = {"message": {"chat": {"id": 555, "type": "private", "first_name": "Maria"}, "text": "/start " + code}}
        telegram.handle(self.c, start, at("07:01"))
        u = self.c.execute("SELECT * FROM users WHERE id = ?", (self.teacher,)).fetchone()
        self.assertEqual((u["tg_chat_id"], u["tg_name"], u["tg_code"]), ("555", "Maria", ""))
        # an old or wrong code does not link
        telegram.handle(self.c, {"message": {"chat": {"id": 777, "type": "private"}, "text": "/start nope"}}, at("07:02"))
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM users WHERE tg_chat_id = '777'").fetchone()[0], 0)
        self.scan("S1", "07:05")
        notify.morning_counts(self.c, at("08:01"))
        with mock.patch.object(telegram, "call", fake):
            telegram.send_pending(self.c, at("08:02"))
        self.assertEqual(sent[0][0], "555")
        self.assertIn("Connected, Ms Cruz", sent[0][1])
        self.assertTrue(any(chat == "555" and "Grade 7 Rizal: attendance" in text for chat, text in sent))
        self.assertFalse(any(chat == "777" and "attendance" in text for chat, text in sent))
        # /today answers with the current numbers; /stop disconnects
        telegram.handle(self.c, {"message": {"chat": {"id": 555, "type": "private"}, "text": "/today"}}, at("09:00"))
        last = self.c.execute("SELECT text FROM tg_outbox ORDER BY id DESC").fetchone()["text"]
        self.assertIn("Grade 7 Rizal: 1 present (0 late), 2 absent", last)
        telegram.handle(self.c, {"message": {"chat": {"id": 555, "type": "private"}, "text": "/stop"}}, at("09:01"))
        self.assertEqual(self.c.execute("SELECT tg_chat_id FROM users WHERE id = ?", (self.teacher,)).fetchone()[0], "")

    def test_telegram_waits_when_offline(self):
        db.put(self.c, "tg_token", "123456:" + "A" * 35)
        telegram.queue(self.c, "555", "hello", at("08:00"))

        def offline(*a, **k):
            raise telegram.TgError("No internet")
        with mock.patch.object(telegram, "call", offline):
            self.assertEqual(telegram.send_pending(self.c, at("08:00")), 0)
        row = self.c.execute("SELECT * FROM tg_outbox").fetchone()
        self.assertEqual((row["status"], row["attempts"]), ("queued", 1))
        with mock.patch.object(telegram, "call", lambda *a, **k: {}):
            self.assertEqual(telegram.send_pending(self.c, at("08:05")), 1)


if __name__ == "__main__":
    unittest.main()


class CheckTimeAndLunch(Notifications):
    """0.8.9: each schedule sets its own no tap-out check time; lunch goes to teachers only."""

    def test_schedule_check_time(self):
        pid = self.c.execute("SELECT id FROM profiles").fetchone()["id"]
        self.c.execute("UPDATE profiles SET noout_check = '17:30' WHERE id = ?", (pid,))   # dismissal 16:00
        db.put(self.c, "sms_noout", "1")
        db.put(self.c, "notify_dismissal", "1")
        self.scan("S1", "07:00")
        self.scan("S2", "07:05")
        self.scan("S1", "16:10")                       # S1 taps out, S2 stays late
        notify.dismissal_check(self.c, at("17:00"))    # the old default (30 min) has passed: still waits
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM sms_outbox WHERE kind = 'noout'").fetchone()[0], 0)
        from bantaytap import sf2
        self.assertEqual(rules.schedule_for(self.c, pid, "2026-11-16")["check_time"], "17:30")
        notify.dismissal_check(self.c, at("17:31"))
        rows = self.c.execute("SELECT phone FROM sms_outbox WHERE kind = 'noout'").fetchall()
        self.assertEqual([r["phone"] for r in rows], ["+639170000002"])
        self.assertTrue(any("did not tap out" in n["body"].lower() or "Did not tap out" in n["body"]
                            for n in self.notes(self.teacher)))

    def test_check_moves_with_a_changed_dismissal(self):
        pid = self.c.execute("SELECT id FROM profiles").fetchone()["id"]
        self.c.execute("UPDATE profiles SET noout_check = '17:00' WHERE id = ?", (pid,))   # 1 hour after 16:00
        self.c.execute("INSERT INTO overrides(date, profile_id, out_start) VALUES('2026-11-16', ?, '12:00')", (pid,))
        self.assertEqual(rules.schedule_for(self.c, pid, "2026-11-16")["check_time"], "13:00")
        self.c.execute("UPDATE profiles SET noout_check = '' WHERE id = ?", (pid,))
        self.assertEqual(rules.schedule_for(self.c, pid, "2026-11-17")["check_time"], "16:30")  # default 30 min

    def test_lunch_goes_to_teachers_only(self):
        pid = self.c.execute("SELECT id FROM profiles").fetchone()["id"]
        self.c.execute("UPDATE profiles SET lunch_enabled = 1, lunch_out = '11:30', lunch_in = '13:00' WHERE id = ?", (pid,))
        db.put(self.c, "sms_lunch", "1")               # even if an old install had lunch texts on
        for no in ("S1", "S2", "S3"):
            self.scan(no, "07:00")
        self.scan("S1", "11:40"); self.scan("S1", "12:50")       # back on time
        self.scan("S2", "11:45"); self.scan("S2", "13:20")       # back late
        self.scan("S3", "11:50")                                 # not back
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM sms_outbox WHERE kind LIKE 'lunch%'").fetchone()[0], 0)
        self.assertEqual(notify.lunch_check(self.c, at("12:59")), 0)
        notify.lunch_check(self.c, at("13:01"))
        n = [x for x in self.notes(self.teacher) if x["kind"] == "lunch"]
        self.assertEqual(len(n), 1)
        self.assertIn("Not back yet: 1", n[0]["body"])
        self.assertIn("Cruz, Ana", n[0]["body"])
        notify.lunch_check(self.c, at("13:30"))                   # once a day
        self.assertEqual(len([x for x in self.notes(self.teacher) if x["kind"] == "lunch"]), 1)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM sms_outbox WHERE kind <> 'in'").fetchone()[0], 0)  # only the morning arrivals
