"""Sticky sender: each parent always gets texts from the same SIM, parents split evenly over the SIMs."""
import os
import random
import sys
import tempfile
import unittest
from collections import Counter, defaultdict
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from bantaytap import db, phones, sms  # noqa: E402

DAY = datetime(2026, 11, 17, 7, 0)
INFO = {"battery": 90, "charging": True, "sims": [{"slot": 0, "carrier": "Smart"}, {"slot": 1, "carrier": "Globe"}]}


def parent(i):
    # 800 Smart numbers and 200 Globe numbers
    return ("+63918" if i < 800 else "+63917") + f"{i:07d}"


class Sticky(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.c = db.init(os.path.join(self.dir.name, "t.db"))
        db.put(self.c, "sms_mode", "android")
        db.put(self.c, "sms_netmatch", "0")          # unli to all networks on every SIM
        db.put(self.c, "sms_daily_limit", "600")
        self.rnd = random.Random(3)
        self.devs = []
        for name in ("Gate tablet 1", "Gate tablet 2"):
            token = phones.pair(self.c, phones.new_pair_code(self.c), name)
            self.devs.append(phones.device_for(self.c, token))

    def tearDown(self):
        self.c.close()
        self.dir.cleanup()

    def run_day(self, start, n=1000, skip_slot=None):
        """Queue one text per parent and let both tablets send them. Returns {phone: {(dev, slot)}}."""
        for i in range(n):
            sms.queue(self.c, parent(i), "Arrived", "in", 5, start)
        used = defaultdict(set)
        t = start
        for _ in range(4000):
            t += timedelta(seconds=2)
            for dev in self.devs:
                got = phones.pull(self.c, dev, INFO, "10.0.0.5", t, self.rnd)
                results = []
                for m in got["messages"]:
                    used[m["phone"]].add((dev["id"], m["slot"]))
                    results.append({"id": m["id"], "ok": True})
                phones.report(self.c, dev, results, t)
            if self.c.execute("SELECT COUNT(*) FROM sms_outbox WHERE status IN ('queued', 'sending')").fetchone()[0] == 0:
                break
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM sms_outbox WHERE status = 'sent'").fetchone()[0],
                         self.c.execute("SELECT COUNT(*) FROM sms_outbox").fetchone()[0])
        return used, t

    def test_even_split_and_same_number_every_day(self):
        day1, end = self.run_day(DAY)
        self.assertTrue(all(len(s) == 1 for s in day1.values()))
        per_sim = Counter(next(iter(s)) for s in day1.values())
        self.assertEqual(len(per_sim), 4)
        self.assertLessEqual(max(per_sim.values()) - min(per_sim.values()), 2, per_sim)   # about 250 each
        self.assertLess((end - DAY).total_seconds() / 60, 50)                              # 1,000 texts, 4 SIMs
        day2, _ = self.run_day(DAY + timedelta(days=1))
        self.assertTrue(all(day2[p] == day1[p] for p in day1))                             # same number next day

    def test_network_matching_on_still_sticky(self):
        db.put(self.c, "sms_netmatch", "1")
        used, _ = self.run_day(DAY, n=200)
        self.assertTrue(all(len(s) == 1 for s in used.values()))

    def test_paused_sim_falls_back_then_returns(self):
        day1, _ = self.run_day(DAY, n=200)
        dev0 = self.devs[0]["id"]
        mine = [p for p, s in day1.items() if s == {(dev0, 0)}]
        self.c.execute("UPDATE sms_sims SET paused_until = ? WHERE device_id = ? AND slot = 0",
                       ((DAY + timedelta(days=2)).timestamp(), dev0))
        day2, _ = self.run_day(DAY + timedelta(days=1), n=200)
        self.assertTrue(all((dev0, 0) not in day2[p] for p in mine))                       # still sent, by another SIM
        self.c.execute("UPDATE sms_sims SET paused_until = 0 WHERE device_id = ? AND slot = 0", (dev0,))
        day3, _ = self.run_day(DAY + timedelta(days=3), n=200)
        self.assertTrue(all(day3[p] == {(dev0, 0)} for p in mine))                         # back to its own SIM

    def test_removing_a_tablet_and_splitting_again(self):
        self.run_day(DAY, n=200)
        phones.remove(self.c, self.devs[1]["id"])
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM sms_sticky WHERE device_id = ?",
                                        (self.devs[1]["id"],)).fetchone()[0], 0)
        self.assertEqual(phones.spread_again(self.c), 100)
        overview = phones.overview(self.c, DAY)
        self.assertIn("parents", overview["devices"][0]["sims"][0])


if __name__ == "__main__":
    unittest.main()
