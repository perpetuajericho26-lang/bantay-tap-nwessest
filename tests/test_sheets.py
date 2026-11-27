"""Importing student and staff lists from Excel files with different column names."""
import io
import os
import sys
import tempfile
import unittest

try:
    import openpyxl
except ImportError:          # only needed to make test files; Bantay Tap itself does not use it
    openpyxl = None

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from bantaytap import app, db, sheets  # noqa: E402


def xlsx(rows, numbers=()):
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@unittest.skipIf(openpyxl is None, "openpyxl is not installed")
class ExcelImport(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.c = db.init(os.path.join(self.dir.name, "t.db"))

    def tearDown(self):
        self.c.close()
        self.dir.cleanup()

    def test_deped_style_list_with_title_rows_and_full_names(self):
        data = xlsx([
            ["Republic of the Philippines"],
            ["MANTICAO NATIONAL HIGH SCHOOL - LIST OF ENROLLED LEARNERS"],
            [],
            ["No.", "LRN", "Learner's Name (Last Name, First Name, Middle Name)", "Sex", "Grade Level", "Section",
             "Name of Parent/Guardian", "Contact Number of Parent", "Date Enrolled"],
            [1, 123456789012, "DELA CRUZ, JUAN SANTOS", "Male", "Grade 7", "Rizal", "Pedro Dela Cruz", 9171234567, 46181],
            [2, 123456789013, "SANTOS, MARIA", "Babae", "Grade 7", "Rizal", "Elena Santos", "0918 123 4567", "6/8/2026"],
            [None, None, None, None, None, None, None, None, None],
            ["TOTAL", "", "", "", "", "", "", "", ""],
        ])
        rows, cols = sheets.rows_for_import("list.xlsx", data, "students")
        self.assertEqual(cols["student_no"], "LRN")                    # not the "No." column
        self.assertEqual(len(rows), 2)
        r = app.import_students(self.c, rows)
        self.assertEqual((r["added"], r["errors"]), (2, []))
        s = {x["student_no"]: x for x in self.c.execute("SELECT * FROM students")}
        juan = s["123456789012"]
        self.assertEqual((juan["last_name"], juan["first_name"], juan["sex"]), ("DELA CRUZ", "JUAN SANTOS", "M"))
        self.assertEqual(juan["parent_phone"], "+639171234567")
        self.assertEqual(juan["enrolled_on"], "2026-06-08")
        self.assertEqual(s["123456789013"]["sex"], "F")
        self.assertEqual(s["123456789013"]["enrolled_on"], "2026-06-08")
        # importing a corrected list again updates instead of adding
        again = app.import_students(self.c, rows)
        self.assertEqual((again["added"], again["updated"]), (0, 2))

    def test_list_without_grade_and_section_goes_to_chosen_section(self):
        data = xlsx([["Student ID", "Surname", "Given Name", "Mobile"], ["S-1", "Lopez", "Ana", "09171112222"]])
        with self.assertRaises(sheets.SheetError):
            sheets.rows_for_import("x.xlsx", data, "students")
        rows, _ = sheets.rows_for_import("x.xlsx", data, "students", "Grade 8", "Mabini")
        self.assertEqual(app.import_students(self.c, rows)["added"], 1)
        row = self.c.execute("SELECT s.*, sec.grade, sec.name AS sname FROM students s JOIN sections sec ON sec.id = s.section_id").fetchone()
        self.assertEqual((row["grade"], row["sname"], row["parent_phone"]), ("Grade 8", "Mabini", "+639171112222"))

    def test_template_reads_back_and_csv_still_works(self):
        rows, cols = sheets.rows_for_import("t.xlsx", sheets.template_xlsx("students"), "students")
        self.assertEqual([r["student_no"] for _, r in rows], ["123456789012", "123456789013"])
        staff, _ = sheets.rows_for_import("s.xlsx", sheets.template_xlsx("staff"), "staff")
        self.assertEqual(app.import_staff(self.c, staff)["added"], 1)
        with open(os.path.join(os.path.dirname(__file__), "..", "sample-students.csv"), encoding="utf-8") as f:
            self.assertGreater(app.import_students(self.c, f.read())["added"], 0)
        with self.assertRaises(sheets.SheetError):
            sheets.read_file("old.xls", b"\xd0\xcf\x11\xe0")


if __name__ == "__main__":
    unittest.main()
