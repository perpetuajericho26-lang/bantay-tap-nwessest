"""Barcode and QR pictures for school-made IDs (Students > Barcodes and QR codes)."""
import csv
import http.client
import io
import json
import os
import struct
import sys
import tempfile
import threading
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bantaytap import app, codes, db  # noqa: E402


def png_info(data):
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    w, h = struct.unpack(">II", data[16:24])
    i = data.index(b"pHYs")
    ppm = struct.unpack(">I", data[i + 4:i + 8])[0]
    return w, h, ppm * 0.0254


class Pictures(unittest.TestCase):
    def test_code128_check_digit_and_sizes(self):
        # 123456000027 in set C: start C(105), 12, 34, 56, 00, 00, 27, check, stop
        vals = codes._code128_values("123456000027")
        self.assertEqual(vals[:7], [105, 12, 34, 56, 0, 0, 27])
        self.assertEqual(vals[7], (105 + 12 * 1 + 34 * 2 + 56 * 3 + 0 + 0 + 27 * 6) % 103)
        self.assertEqual(vals[-1], 106)
        self.assertEqual(codes._code128_values("1234567")[-4:-2], [100, ord("7") - 32])   # odd: last digit in set B
        self.assertEqual(codes._code128_values("AB1")[0], 104)
        for size, (bw, bh) in codes.BARCODE_SIZES.items():
            w, h, dpi = png_info(codes.barcode_png("123456000027", bw, bh))
            self.assertAlmostEqual(w / dpi * 25.4, bw, places=1)
            self.assertAlmostEqual(h / dpi * 25.4, bh, delta=0.2)
            self.assertLess(bw, 85.6)
        self.assertIn(b'width="55mm"', codes.barcode_svg("123456000027", 55, 14))
        with self.assertRaises(ValueError):
            codes.code128_modules("")

    @unittest.skipUnless(codes.qr_available(), "segno not installed")
    def test_qr_is_a_full_qr_code_at_the_asked_size(self):
        m = codes.qr_matrix("123456000027")
        self.assertGreaterEqual(len(m), 21 + 8)      # a full QR (not a Micro QR), with its white border
        self.assertTrue(all(m[4 + i][4] for i in range(7)) and all(m[4 + i][-5] for i in range(7)))  # two finder patterns on top
        w, h, dpi = png_info(codes.qr_png("123456000027", 25))
        self.assertEqual(w, h)
        self.assertAlmostEqual(w / dpi * 25.4, 25, places=1)


class Download(unittest.TestCase):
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
        cls.dir.cleanup()

    def call(self, method, path, data=None, cookie=""):
        h = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        h.request(method, path, json.dumps(data) if data is not None else None,
                  {"Content-Type": "application/json", "Cookie": cookie})
        r = h.getresponse()
        raw = r.read()
        out = (r.status, json.loads(raw) if "json" in (r.getheader("Content-Type") or "") else raw,
               r.getheader("Set-Cookie"), r.getheader("Content-Disposition"))
        h.close()
        return out

    def login(self, u, pw):
        return self.call("POST", "/api/login", {"username": u, "password": pw})[2].split(";")[0]

    def test_zip_of_codes_and_delete_backup(self):
        self.call("POST", "/api/setup", {"school_name": "Test NHS", "name": "Admin", "username": "admin", "password": "Admin-pass-1"})
        ck = self.login("admin", "Admin-pass-1")
        pid = self.call("GET", "/api/sections", cookie=ck)[1]["profiles"][0]["id"]
        self.call("POST", "/api/section", {"grade": "Grade 7", "name": "Rizal", "profile_id": pid}, cookie=ck)
        csv_text = ("student_no,last_name,first_name,sex,grade,section,parent_phone\n"
                    "123456000027,Morales,Patricia,F,Grade 7,Rizal,09170000027\n"
                    "123456000028,Peña,Jose,M,Grade 7,Rizal,09170000028\n")
        self.assertEqual(self.call("POST", "/api/students/import", {"csv": csv_text}, cookie=ck)[1]["added"], 2)
        ids = [s["id"] for s in self.call("GET", "/api/students", cookie=ck)[1]["students"]]

        for kind in ("barcode", "qr"):
            st, body, _, disp = self.call("GET", f"/api/codes.zip?who=student&kind={kind}&fmt=png&size=medium&ids={','.join(map(str, ids))}", cookie=ck)
            self.assertEqual(st, 200, body)
            self.assertIn(".zip", disp)
            z = zipfile.ZipFile(io.BytesIO(body))
            names = sorted(z.namelist())
            self.assertEqual(names, ["Grade 7 Rizal/Morales-Patricia_123456000027.png",
                                     "Grade 7 Rizal/Pena-Jose_123456000028.png", "list.csv"])
            rows = list(csv.reader(io.StringIO(z.read("list.csv").decode("utf-8-sig"))))
            self.assertEqual(rows[1][3], "123456000027")
            w, h, dpi = png_info(z.read(names[0]))
            if kind == "qr":
                self.assertEqual(w, h)
        st, body, _, _ = self.call("GET", f"/api/codes.zip?who=student&kind=barcode&fmt=svg&ids={ids[0]}", cookie=ck)
        self.assertTrue(zipfile.ZipFile(io.BytesIO(body)).namelist()[0].endswith(".svg"))
        self.assertEqual(self.call("GET", "/api/codes.zip?who=student&kind=barcode&ids=", cookie=ck)[0], 400)

        # teachers cannot download codes
        c = db.connect(os.path.join(self.dir.name, "bantaytap.db"))
        c.execute("INSERT INTO users(username,name,role,sections,pw_hash,must_change,created_at) "
                  "VALUES('t1','T','teacher','',?,0,'x')", (db.hash_password("Teach-pass-1"),))
        c.commit()
        tk = self.login("t1", "Teach-pass-1")
        self.assertEqual(self.call("GET", f"/api/codes.zip?who=student&kind=barcode&ids={ids[0]}", cookie=tk)[0], 403)

        # deleting a learner makes a separate backup first
        self.assertEqual(self.call("POST", "/api/student/delete", {"id": ids[1]}, cookie=ck)[0], 200)
        backups = os.listdir(app.State.backup_dir)
        self.assertTrue(any(f.startswith("before-delete-") for f in backups), backups)
        c.close()


if __name__ == "__main__":
    unittest.main()
