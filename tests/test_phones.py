"""Tests for sending texts through Android phones (Bantay Tap SMS app) and gate tablets."""
import http.client
import json
import os
import random
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from bantaytap import app, db, phones, sms  # noqa: E402

DAY = datetime(2026, 11, 17)


def at(hhmm, sec=0):
    h, m = map(int, hhmm.split(":"))
    return DAY.replace(hour=h, minute=m, second=sec)


class Scheduling(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.c = db.init(os.path.join(self.dir.name, "t.db"))
        db.put(self.c, "sms_mode", "android")
        self.rnd = random.Random(1)
        code = phones.new_pair_code(self.c)
        self.token = phones.pair(self.c, code, "Gate tablet", "SM-X200")
        self.dev = phones.device_for(self.c, self.token)
        self.info = {"battery": 90, "charging": True,
                     "sims": [{"slot": 0, "carrier": "Globe"}, {"slot": 1, "carrier": "Smart"}]}

    def tearDown(self):
        self.c.close()
        self.dir.cleanup()

    def q(self, phone, when, priority=5, kind="in"):
        sms.queue(self.c, phone, "Test text", kind, priority, when)

    def pull(self, when):
        return phones.pull(self.c, self.dev, self.info, "10.0.0.5", when, self.rnd)

    def test_pairing_code_is_single_use(self):
        self.assertIsNotNone(self.dev)
        code = phones.new_pair_code(self.c)
        phones.pair(self.c, code, "Phone 2")
        with self.assertRaises(ValueError):
            phones.pair(self.c, code, "Phone 3")
        with self.assertRaises(ValueError):
            phones.pair(self.c, "000000", "Phone 4")
        self.assertIsNone(phones.device_for(self.c, "wrong"))

    def test_network_detection(self):
        self.assertEqual(phones.network_of_number("+639171234567"), "globe")
        self.assertEqual(phones.network_of_number("+639281234567"), "smart")
        self.assertEqual(phones.network_of_number("+639911234567"), "dito")
        self.assertEqual(phones.network_of_carrier("TM"), "globe")
        self.assertEqual(phones.network_of_carrier("TNT"), "smart")
        self.assertEqual(phones.network_of_carrier("DITO"), "dito")

    def test_gap_daily_limit_and_network_matching(self):
        self.q("+639171111111", at("07:00"))       # Globe parent
        self.q("+639281111111", at("07:00"))       # Smart parent
        self.q("+639172222222", at("07:00"))
        got = self.pull(at("07:00", 5))["messages"]
        self.assertEqual({(m["phone"], m["slot"]) for m in got},
                         {("+639171111111", 0), ("+639281111111", 1)})      # each to its own network
        # both SIMs must now wait their gap
        self.assertEqual(self.pull(at("07:00", 6))["messages"], [])
        later = self.pull(at("07:00", 25))["messages"]
        self.assertEqual([(m["phone"], m["slot"]) for m in later], [("+639172222222", 0)])
        phones.report(self.c, self.dev, [{"id": m["id"], "ok": True} for m in got + later], at("07:01"))
        sims = {s["slot"]: s for s in phones.overview(self.c, at("07:02"))["devices"][0]["sims"]}
        self.assertEqual((sims[0]["sent_today"], sims[1]["sent_today"]), (2, 1))
        # daily limit
        db.put(self.c, "sms_daily_limit", "2")
        self.q("+639173333333", at("07:05"))
        got = self.pull(at("07:05", 30))["messages"]
        self.assertEqual([m["slot"] for m in got], [1])      # Globe SIM is full, Smart SIM takes it

    def test_gap_shrinks_when_busy(self):
        cfg = {"gap_min": 7, "gap_max": 12}
        r = random.Random(3)
        quiet = [phones._gap(cfg, 1, 0, r) for _ in range(50)]
        busy = [phones._gap(cfg, 40, 0, r) for _ in range(50)]
        self.assertTrue(all(7 <= g <= 12 for g in quiet + busy))
        self.assertGreater(sum(quiet) / 50, sum(busy) / 50 + 3)
        self.assertEqual(phones._gap(cfg, 40, 2, random.Random(1)), 14)        # trouble doubles the gap

    def test_emergency_first_and_skips_gap_and_quiet_hours(self):
        self.q("+639171111111", at("20:00"))
        self.q("+639174444444", at("20:00"), priority=0, kind="emergency")
        got = self.pull(at("20:00", 5))["messages"]        # 20:00 is in quiet hours (19:00-05:30)
        self.assertEqual([m["phone"] for m in got], ["+639174444444"])
        phones.report(self.c, self.dev, [{"id": got[0]["id"], "ok": True}], at("20:00", 20))
        self.assertEqual(self.pull(at("20:30"))["messages"], [])   # the ordinary text waits for morning

    def test_failures_slow_down_then_pause_and_requeue(self):
        db.put(self.c, "sms_pause_after", "3")
        db.put(self.c, "sms_netmatch", "0")
        self.info["sims"] = [{"slot": 0, "carrier": "Globe"}]
        for i in range(6):
            self.q(f"+63917555000{i}", at("08:00"))
        t = at("08:00")
        for _ in range(3):
            t += timedelta(seconds=40)
            got = self.pull(t)["messages"]
            self.assertEqual(len(got), 1)
            phones.report(self.c, self.dev, [{"id": got[0]["id"], "ok": False, "error": "No service"}], t)
        ov = phones.overview(self.c, t)
        self.assertTrue(ov["devices"][0]["sims"][0]["paused"])
        self.assertIn("No service", ov["devices"][0]["sims"][0]["reason"])
        self.assertEqual(self.pull(t + timedelta(minutes=5))["messages"], [])      # paused
        statuses = [r["status"] for r in self.c.execute("SELECT status FROM sms_outbox")]
        self.assertNotIn("sending", statuses)                 # failed texts went back in line
        phones.resume(self.c, self.dev["id"], 0)
        self.assertEqual(len(self.pull(t + timedelta(minutes=6))["messages"]), 1)

    def test_unreported_texts_are_given_out_again_and_stale_ones_expire(self):
        self.info["sims"] = [{"slot": 0, "carrier": "Globe"}]
        self.q("+639171111111", at("07:00"))
        got = self.pull(at("07:00", 1))["messages"]
        self.assertEqual(len(got), 1)
        self.assertEqual(phones.release_stale_claims(self.c, at("07:03").timestamp()), 1)
        again = self.pull(at("07:03", 1))["messages"]
        self.assertEqual([m["id"] for m in again], [got[0]["id"]])
        # a text from yesterday is not sent the next day
        self.q("+639179999999", at("07:00") - timedelta(days=1))
        phones.expire_stale(self.c, at("06:00"))
        row = self.c.execute("SELECT status FROM sms_outbox WHERE phone = '+639179999999'").fetchone()
        self.assertEqual(row["status"], "expired")

    def test_backup_sender_takes_texts_that_waited_too_long(self):
        db.put(self.c, "sms_phone_fallback", "http")
        db.put(self.c, "sms_phone_fallback_after", "10")
        db.put(self.c, "http_url", "https://sms.example.com/send")
        self.q("+639171111111", at("07:00"))
        sent = []

        class Fake:
            def __init__(self, conn):
                pass

            def send(self, phone, body):
                sent.append(phone)
                return "ok"

            def close(self):
                pass
        orig = sms.HttpSender
        sms.HttpSender = Fake
        try:
            def phone_seen(when):                         # the phone asked, but its SIM is busy
                self.pull(when)
                self.c.execute("UPDATE sms_outbox SET status = 'queued', device_id = NULL WHERE status = 'sending'")
            phone_seen(at("07:04", 50))
            self.assertEqual(sms.send_pending(self.c, now=at("07:05")), 0)       # still in time for the phones
            phone_seen(at("07:10", 50))
            self.assertEqual(sms.send_pending(self.c, now=at("07:11")), 1)       # waited too long: backup
        finally:
            sms.HttpSender = orig
        self.assertEqual(sent, ["+639171111111"])


class PhoneAndGateApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        app.State.fails.clear()
        cls.server = app.make_server(cls.dir.name, 0, "0.0.0.0")
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def call(self, method, path, data=None, cookie="", lan=False, bearer=""):
        # lan=True connects from 127.0.0.2: another device on the school network, not this computer
        h = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10,
                                       source_address=("127.0.0.2", 0) if lan else None)
        headers = {"Content-Type": "application/json"}
        if cookie:
            headers["Cookie"] = cookie
        if bearer:
            headers["Authorization"] = "Bearer " + bearer
        h.request(method, path, json.dumps(data) if data is not None else None, headers)
        r = h.getresponse()
        raw = r.read()
        sc = r.getheader("Set-Cookie") or ""
        h.close()
        return r.status, json.loads(raw) if raw[:1] in (b"{", b"[") else raw, sc.split(";")[0]

    def test_pair_pull_report_and_gate_tablet(self):
        self.call("POST", "/api/setup", {"school_name": "MNHS", "name": "Boss", "username": "boss",
                                         "password": "Boss-pass-1"})
        _, _, admin = self.call("POST", "/api/login", {"username": "boss", "password": "Boss-pass-1"})
        self.assertEqual(self.call("POST", "/api/settings", {"sms_mode": "android", "sms_quiet_start": "",
                                                             "sms_quiet_end": ""}, admin)[0], 200)
        st, pairing, _ = self.call("POST", "/api/phones/pair", {}, admin)
        self.assertEqual(st, 200)
        self.assertEqual(len(pairing["code"]), 6)
        # the phone pairs from the school network
        self.assertEqual(self.call("POST", "/api/smsapp/pair", {"code": "123"}, lan=True)[0], 403)
        st, paired, _ = self.call("POST", "/api/smsapp/pair", {"code": pairing["code"], "name": "Tablet"}, lan=True)
        self.assertEqual(st, 200)
        token = paired["token"]
        self.assertEqual(self.call("POST", "/api/smsapp/pull", {"info": {}}, lan=True)[0], 401)
        st, body, _ = self.call("POST", "/api/sms/test", {"phone": "09171234567"}, admin)
        self.assertEqual(st, 200)
        info = {"battery": 80, "charging": True, "sims": [{"slot": 0, "carrier": "Globe"}]}
        st, got, _ = self.call("POST", "/api/smsapp/pull", {"info": info}, lan=True, bearer=token)
        self.assertEqual(st, 200)
        self.assertEqual([m["phone"] for m in got["messages"]], ["+639171234567"])
        st, rep, _ = self.call("POST", "/api/smsapp/report",
                               {"results": [{"id": got["messages"][0]["id"], "ok": True}]}, lan=True, bearer=token)
        self.assertEqual(rep["saved"], 1)
        ov = self.call("GET", "/api/phones", cookie=admin)[1]
        self.assertEqual(ov["devices"][0]["name"], "Tablet")
        self.assertTrue(ov["devices"][0]["online"])
        self.assertEqual(ov["devices"][0]["sims"][0]["sent_today"], 1)

        # the app's gate screen gets a gate cookie through its pairing
        st, g, _ = self.call("POST", "/api/smsapp/gate", {}, lan=True, bearer=token)
        self.assertEqual(st, 200)
        st, body, _ = self.call("GET", "/api/gate/state", cookie="btg=" + g["token"], lan=True)
        self.assertEqual((st, body["device"]), (200, "Tablet (app)"))
        self.assertEqual(self.call("POST", "/api/smsapp/gate", {}, lan=True)[0], 401)

        # gate tablet: refused until signed in with an admin or guard account
        st, body, _ = self.call("GET", "/api/gate/state", lan=True)
        self.assertEqual(st, 403)
        self.assertIn("GATE_SIGNIN", body["error"])
        st, body, gate = self.call("POST", "/api/gate/register", {"username": "boss", "password": "Boss-pass-1",
                                                                  "name": "Gate tablet"}, lan=True)
        self.assertEqual(st, 200)
        self.assertTrue(gate.startswith("btg="))
        st, body, _ = self.call("GET", "/api/gate/state", cookie=gate, lan=True)
        self.assertEqual((st, body["device"]), (200, "Gate tablet"))
        self.assertIn("server_ms", body)
        self.assertEqual(self.call("POST", "/api/scan", {"code": "NOPE"}, gate, lan=True)[0], 200)
        # a scan saved on the tablet yesterday while the PC was off: recorded on its own day, no text
        c = db.connect(app.State.db_path)
        pid = c.execute("SELECT id FROM profiles").fetchone()["id"]
        sec = c.execute("INSERT INTO sections(grade, name, profile_id) VALUES('G7', 'Rizal', ?)", (pid,)).lastrowid
        c.execute("INSERT INTO students(student_no, code, last_name, first_name, section_id, parent_phone) "
                  "VALUES('S1', 'OLD1', 'Cruz', 'Ana', ?, '+639171111111')", (sec,))
        c.commit()
        y = (datetime.now() - timedelta(days=1)).replace(hour=7, minute=5, second=0, microsecond=0)
        st, body, _ = self.call("POST", "/api/scan", {"code": "OLD1", "at": int(y.timestamp() * 1000)}, gate, lan=True)
        self.assertEqual(st, 200)
        self.assertTrue(body.get("offline"))
        row = c.execute("SELECT date, time_in FROM attendance WHERE date = ?", (y.strftime("%Y-%m-%d"),)).fetchone()
        self.assertEqual((row["date"], row["time_in"][:5]), (y.strftime("%Y-%m-%d"), "07:05"))
        self.assertEqual(c.execute("SELECT COUNT(*) FROM sms_outbox WHERE phone = '+639171111111' "
                                   "AND status = 'queued'").fetchone()[0], 0)
        c.close()
        gates = self.call("GET", "/api/phones", cookie=admin)[1]["gates"]
        self.assertEqual([x["name"] for x in gates], ["Tablet (app)", "Gate tablet"])
        self.call("POST", "/api/phones/device", {"id": gates[1]["id"], "action": "remove_gate"}, admin)
        self.assertEqual(self.call("GET", "/api/gate/state", cookie=gate, lan=True)[0], 403)


class OfflineScanTime(unittest.TestCase):
    def test_scan_time_rules(self):
        now = at("07:30")
        ms = lambda d: int(d.timestamp() * 1000)  # noqa: E731
        self.assertEqual(app.scan_time(ms(at("07:10")), now), at("07:10"))
        self.assertIsNone(app.scan_time(ms(at("07:29", 55)), now))          # fresh: use the server's time
        self.assertIsNone(app.scan_time(ms(at("07:40")), now))              # future
        self.assertEqual(app.scan_time(ms(at("07:10") - timedelta(days=1)), now), at("07:10") - timedelta(days=1))
        self.assertIsNone(app.scan_time(ms(at("07:10") - timedelta(days=8)), now))   # too old
        self.assertIsNone(app.scan_time("bad", now))


if __name__ == "__main__":
    unittest.main()
