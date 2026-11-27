"""Reading student and staff lists from Excel (.xlsx) or CSV files, with flexible column names.

Schools keep lists in many shapes: DepEd lists with title rows and headers like "LRN",
"Learner's Name" or "Contact Number", or a plain sheet with "Last Name" and "First Name". This
module finds the header row, works out which column is which, and returns rows with Bantay Tap's
own column names. It needs only Python's standard library.
"""
import csv
import io
import re
import zipfile
from datetime import date, datetime, timedelta
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
      "p": "http://schemas.openxmlformats.org/package/2006/relationships"}


class SheetError(ValueError):
    pass


# ---------- reading the file ----------

def _col_index(ref):
    n = 0
    for ch in ref:
        if ch.isalpha():
            n = n * 26 + (ord(ch.upper()) - 64)
        else:
            break
    return n - 1


def _number_text(value):
    """Excel stores LRNs and phone numbers as numbers: 123456789012, 1.23456789012E+11, 9171234567.0"""
    try:
        f = float(value)
    except ValueError:
        return value
    if f == int(f) and abs(f) < 1e16:
        return str(int(f))
    return value


def read_xlsx(data):
    """Rows (lists of text) of the first sheet of an .xlsx file."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise SheetError("This is not an .xlsx file. In Excel use File > Save As > Excel Workbook (.xlsx), or CSV.")
    names = set(z.namelist())
    shared = []
    if "xl/sharedStrings.xml" in names:
        root = ET.fromstring(z.read("xl/sharedStrings.xml"))
        for si in root.findall("m:si", NS):
            shared.append("".join(t.text or "" for t in si.iter("{%s}t" % NS["m"])))
    # the first sheet in the workbook's order
    sheet = "xl/worksheets/sheet1.xml"
    try:
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        first = wb.find("m:sheets/m:sheet", NS)
        rid = first.get("{%s}id" % NS["r"])
        for rel in rels.findall("p:Relationship", NS):
            if rel.get("Id") == rid:
                target = rel.get("Target").lstrip("/")
                sheet = target if target.startswith("xl/") else "xl/" + target
    except (KeyError, AttributeError, ET.ParseError):
        pass
    if sheet not in names:
        raise SheetError("Could not find a worksheet in this file.")
    rows = []
    for row in ET.fromstring(z.read(sheet)).iter("{%s}row" % NS["m"]):
        cells = {}
        for c in row.findall("m:c", NS):
            ref, kind = c.get("r") or "", c.get("t")
            v = c.find("m:v", NS)
            if kind == "s" and v is not None:
                text = shared[int(v.text)] if v.text and int(v.text) < len(shared) else ""
            elif kind == "inlineStr":
                text = "".join(t.text or "" for t in c.iter("{%s}t" % NS["m"]))
            elif v is not None and v.text is not None:
                text = v.text if kind in ("str", "b", "e") else _number_text(v.text)
            else:
                text = ""
            idx = _col_index(ref) if ref else len(cells)
            cells[idx] = text.strip()
        if cells:
            rows.append([cells.get(i, "") for i in range(max(cells) + 1)])
        else:
            rows.append([])
    return rows


def read_csv(text):
    return [[cell.strip() for cell in r] for r in csv.reader(io.StringIO(text.lstrip("﻿")))]


def read_file(name, data):
    name = (name or "").lower()
    if name.endswith(".xls"):
        raise SheetError("Old .xls files cannot be read. In Excel use File > Save As > Excel Workbook (.xlsx).")
    if name.endswith(".xlsx") or data[:2] == b"PK":
        return read_xlsx(data)
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return read_csv(data.decode(enc))
        except UnicodeDecodeError:
            continue
    raise SheetError("Could not read this file. Save it as .xlsx or CSV.")


# ---------- working out the columns ----------

def _key(text):
    return re.sub(r"[^a-z0-9]", "", str(text or "").lower())


STUDENT_ALIASES = {
    "student_no": ["studentno", "studentnumber", "lrn", "learnerreferencenumber", "learnerreferenceno", "lrnno",
                   "idno", "idnumber", "studentid", "learnerno", "learnerid"],
    "code": ["code", "cardcode", "idcode", "barcode", "qrcode", "rfid", "card", "cardno"],
    "last_name": ["lastname", "surname", "familyname", "apelyido", "lname"],
    "first_name": ["firstname", "givenname", "fname", "pangalan"],
    "middle_name": ["middlename", "mi", "middleinitial", "mname"],
    "name": ["name", "fullname", "learnersname", "learnername", "studentname", "studentsname", "nameoflearner",
             "nameofstudent", "namelastnamefirstnamemiddlename", "learnersnamelastnamefirstnamemiddlename"],
    "sex": ["sex", "gender", "mf", "kasarian", "sexmf"],
    "grade": ["grade", "gradelevel", "level", "yearlevel", "year", "gradelvl", "grlevel"],
    "section": ["section", "sectionname", "class", "classsection", "seksyon"],
    "parent_name": ["parentname", "guardianname", "parentguardian", "parentguardianname", "nameofparentguardian",
                    "nameofparent", "nameofguardian", "parentsname", "guardian", "parent", "contactperson"],
    "parent_phone": ["parentphone", "contactnumber", "contactno", "mobileno", "mobilenumber", "cellphone",
                     "cellphonenumber", "cpno", "cpnumber", "phone", "phonenumber", "parentcontact",
                     "guardiancontact", "parentcontactnumber", "guardiancontactnumber", "contact", "mobile",
                     "parentsmobile", "parentmobile", "parentsphone"],
    "enrolled_on": ["enrolledon", "dateenrolled", "enrollmentdate", "dateofenrollment", "enrolled"],
}

STAFF_ALIASES = {
    "staff_no": ["staffno", "staffnumber", "employeeno", "employeenumber", "employeeid", "idno", "idnumber",
                 "staffid"],
    "code": STUDENT_ALIASES["code"],
    "last_name": STUDENT_ALIASES["last_name"],
    "first_name": STUDENT_ALIASES["first_name"],
    "name": ["name", "fullname", "staffname", "employeename", "nameofemployee"],
    "position": ["position", "designation", "role", "job", "title"],
    "phone": ["phone", "mobile", "mobileno", "mobilenumber", "contactnumber", "contactno", "cellphone", "cpno"],
}


def _guess(header, aliases):
    k = _key(header)
    if not k:
        return None
    for field, names in aliases.items():
        if k in names:
            return field
    # longer headers such as "Contact Number of Parent/Guardian" or "LRN (12 digits)"
    rules = [("lrn", "student_no"), ("contact", "parent_phone"), ("mobile", "parent_phone"),
             ("cellphone", "parent_phone"), ("phone", "parent_phone"), ("guardian", "parent_name"),
             ("parent", "parent_name"), ("lastname", "last_name"), ("surname", "last_name"),
             ("firstname", "first_name"), ("middle", "middle_name"), ("gender", "sex"), ("sex", "sex"),
             ("section", "section"), ("gradelevel", "grade"), ("grade", "grade"), ("enrol", "enrolled_on"),
             ("position", "position"), ("designation", "position"), ("name", "name")]
    for part, field in rules:
        if part in k and field in aliases:
            return field
    return None


def map_columns(rows, aliases, required):
    """Find the header row (within the first 20 rows) and which column is which field."""
    best, best_row = {}, -1
    for i, row in enumerate(rows[:20]):
        found = {}
        for j, cell in enumerate(row):
            field = _guess(cell, aliases)
            if field and field not in found:
                found[field] = j
        if len(found) > len(best):
            best, best_row = found, i
    if best_row < 0 or len(best) < 2:
        raise SheetError("Could not find the header row. The list needs a row with column names, "
                         "like LRN, Last Name, First Name, Grade, Section.")
    return best_row, best


def split_name(full):
    """'DELA CRUZ, JUAN SANTOS' -> ('DELA CRUZ', 'JUAN SANTOS'); 'Juan Dela Cruz' -> ('Cruz', 'Juan Dela')."""
    full = re.sub(r"\s+", " ", str(full or "")).strip()
    if "," in full:
        last, rest = full.split(",", 1)
        return last.strip(), rest.strip()
    parts = full.split(" ")
    if len(parts) == 1:
        return parts[0], ""
    return parts[-1], " ".join(parts[:-1])


def _date(value):
    v = str(value or "").strip()
    if not v:
        return ""
    if re.match(r"^\d{4}-\d{2}-\d{2}$", v):
        return v
    if re.match(r"^\d{5}(\.0+)?$", v):                      # an Excel date number
        return (date(1899, 12, 30) + timedelta(days=int(float(v)))).isoformat()
    for fmt in ("%m/%d/%Y", "%m/%d/%y", "%d-%b-%Y", "%B %d, %Y", "%b %d, %Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(v, fmt).date().isoformat()
        except ValueError:
            continue
    return v                                                # left as is: the import reports it


def rows_for_import(name, data, kind="students", default_grade="", default_section=""):
    """Yield (row number, row dict with Bantay Tap's column names), and return the column map."""
    aliases = STUDENT_ALIASES if kind == "students" else STAFF_ALIASES
    number_field = "student_no" if kind == "students" else "staff_no"
    rows = read_file(name, data)
    header_at, cols = map_columns(rows, aliases, ())
    if number_field not in cols:
        raise SheetError(("No LRN or student number column found." if kind == "students" else
                          "No employee or staff number column found.") +
                         " Add a column named " + ("LRN" if kind == "students" else "Staff No") + ".")
    if "last_name" not in cols and "name" not in cols:
        raise SheetError("No name column found. Use Last Name and First Name columns, or one Name column "
                         "like DELA CRUZ, JUAN.")
    if kind == "students" and ("grade" not in cols or "section" not in cols) and not (default_grade and default_section):
        raise SheetError("The list has no Grade and Section columns. Choose the section to put everyone in.")
    out = []
    for i in range(header_at + 1, len(rows)):
        raw = rows[i]

        def get(field):
            j = cols.get(field)
            return raw[j].strip() if j is not None and j < len(raw) else ""
        row = {f: get(f) for f in aliases if f != "name"}
        if not row.get("last_name") and get("name"):
            row["last_name"], row["first_name"] = split_name(get("name"))
        if not any(row.values()):
            continue
        # skip repeated header rows and "TOTAL" lines that some lists have
        if _key(row.get(number_field)) in aliases[number_field] or _key(row.get(number_field)).startswith("total"):
            continue
        if kind == "students":
            row["grade"] = row.get("grade") or default_grade
            row["section"] = row.get("section") or default_section
            row["enrolled_on"] = _date(row.get("enrolled_on"))
        out.append((i + 1, row))
    detected = {f: rows[header_at][j] for f, j in cols.items()}
    return out, detected


# ---------- a template to download ----------

def template_xlsx(kind="students"):
    if kind == "students":
        rows = [["LRN", "Last Name", "First Name", "Middle Name", "Sex", "Grade", "Section",
                 "Parent/Guardian", "Contact Number", "Date Enrolled", "Card Code"],
                ["123456789012", "Santos", "Maria", "Reyes", "F", "Grade 7", "Rizal", "Elena Santos",
                 "09171234567", "2026-06-08", ""],
                ["123456789013", "Dela Cruz", "Juan", "", "M", "Grade 7", "Rizal", "Pedro Dela Cruz",
                 "09181234567", "", ""]]
        widths = [16, 16, 16, 14, 6, 10, 12, 22, 16, 14, 12]
    else:
        rows = [["Staff No", "Last Name", "First Name", "Position", "Phone", "Card Code"],
                ["T-001", "Garcia", "Ana", "Teacher III", "09171112222", ""]]
        widths = [12, 16, 16, 18, 16, 12]

    def cell(ref, text, bold=False):
        return (f'<c r="{ref}" t="inlineStr"{" s=\"1\"" if bold else ""}><is><t xml:space="preserve">'
                f'{escape(text)}</t></is></c>')
    letters = "ABCDEFGHIJKLMNOP"
    body = "".join(f'<row r="{r + 1}">' + "".join(cell(f"{letters[c]}{r + 1}", v, r == 0) for c, v in enumerate(row))
                   + "</row>" for r, row in enumerate(rows))
    cols = "".join(f'<col min="{i + 1}" max="{i + 1}" width="{w}" customWidth="1"/>' for i, w in enumerate(widths))
    sheet = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
             '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" '
             'state="frozen"/></sheetView></sheetViews>'
             f'<cols>{cols}</cols><sheetData>{body}</sheetData></worksheet>')
    styles = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
              '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
              '<numFmts count="1"><numFmt numFmtId="164" formatCode="@"/></numFmts>'
              '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
              '<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
              '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
              '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
              '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
              '<cellXfs count="2"><xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>'
              '<xf numFmtId="164" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1" applyNumberFormat="1"/></cellXfs>'
              '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
              '</styleSheet>')
    files = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        '</Types>',
        "_rels/.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>',
        "xl/workbook.xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        f'<sheets><sheet name="{"Students" if kind == "students" else "Staff"}" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        '</Relationships>',
        "xl/worksheets/sheet1.xml": sheet,
        "xl/styles.xml": styles,
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, text in files.items():
            z.writestr(n, text)
    return buf.getvalue()
