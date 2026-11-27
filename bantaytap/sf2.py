"""School Form 2 (SF2) Daily Attendance Report of Learners, filled into the official template.

The template workbook (templates/sf2.xlsx) is copied and only the cell values are written,
straight into the sheet XML, so the DepEd layout, borders, logos and print setup stay exactly
as they are. A section with more learners than one page holds (21 male, 25 female) gets
extra pages as extra sheets in the same file.

Marks, following the codes printed on the form:
  blank  present
  x      absent
  ◤      tardy, late comer (upper half): tapped in after the late time, or missed the morning
         (no tap-in, tapped out at dismissal: "afternoon only")
  ◢      tardy, cutting classes (lower half): tapped in but no tap-out by the dismissal check
         (missed the afternoon, or forgot to tap out), left early through the guard, or went out
         at lunch and did not come back when lunch taps are on. Nothing clears this by itself:
         the adviser marks "forgot to tap out" or "approved early exit" in the portal.
A day that is both late and without a tap-out shows the upper half. Remarks follow the form's own
rules (dropped out with reason, transferred in/out); the monthly sheet lists those days instead.
"""
import calendar
import io
import math
import os
import re
import sys
import zipfile
from datetime import date as Date, datetime
from xml.sax.saxutils import escape

from . import db, reports, rules

MALE_ROWS = list(range(14, 35))      # 21 rows
FEMALE_ROWS = list(range(36, 61))    # 25 rows
DAY_COLS = 25                        # columns D..AB
FIRST_DAY_COL = 4
LATE, CUT, ABSENT = "◤", "◢", "x"
DAY_LETTER = ["M", "T", "W", "TH", "F", "S", "SU"]


def template_path():
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return os.path.join(base, "bantaytap", "templates", "sf2.xlsx")
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates", "sf2.xlsx")


def col_name(n):
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def col_index(letters):
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n


# ---------- XML cell writing ----------

def _cell_xml(ref, style, value):
    s = f' s="{style}"' if style else ""
    if value is None or value == "":
        return f'<c r="{ref}"{s}/>'
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f'<c r="{ref}"{s}><v>{value}</v></c>'
    return f'<c r="{ref}"{s} t="inlineStr"><is><t xml:space="preserve">{escape(str(value))}</t></is></c>'


def set_cell(xml, ref, value):
    pat = re.compile(r'<c r="%s"(?P<attrs>[^>]*?)(?:/>|>.*?</c>)' % ref, re.S)
    m = pat.search(xml)
    if m:
        style = re.search(r's="(\d+)"', m.group("attrs"))
        return xml[:m.start()] + _cell_xml(ref, style.group(1) if style else "", value) + xml[m.end():]
    row = int(re.sub(r"[A-Z]", "", ref))
    col = col_index(re.sub(r"\d", "", ref))
    rm = re.search(r'<row r="%d"[^>]*?(/>|>(?P<body>.*?)</row>)' % row, xml, re.S)
    if rm is None:
        raise ValueError(f"Row {row} is not in the SF2 template")
    new = _cell_xml(ref, "", value)
    if rm.group(1) == "/>":
        opening = rm.group(0)[:-2] + ">"
        return xml[:rm.start()] + opening + new + "</row>" + xml[rm.end():]
    body_start = rm.start("body")
    for cm in re.finditer(r'<c r="([A-Z]+)\d+"', rm.group("body")):
        if col_index(cm.group(1)) > col:
            pos = body_start + cm.start()
            return xml[:pos] + new + xml[pos:]
    pos = rm.end("body")
    return xml[:pos] + new + xml[pos:]


def add_merge(xml, ref):
    if f'<mergeCell ref="{ref}"/>' in xml:
        return xml
    xml = xml.replace("</mergeCells>", f'<mergeCell ref="{ref}"/></mergeCells>')
    return re.sub(r'<mergeCells count="(\d+)"', lambda m: f'<mergeCells count="{int(m.group(1)) + 1}"', xml)


# ---------- data ----------

def school_year_start(conn, year, mon):
    sy = db.get(conn, "school_year")
    m = re.match(r"\s*(\d{4})", sy or "")
    if m:
        return int(m.group(1))
    return year if mon >= 6 else year - 1


def first_friday_of_june(year):
    d = Date(year, 6, 1)
    while d.weekday() != 4:
        d = d.replace(day=d.day + 1)
    return d.isoformat()


def build(conn, section_id, month, now=None):
    """Everything the form needs, as plain data."""
    now = now or datetime.now()
    today = now.strftime("%Y-%m-%d")
    year, mon, first, last = reports.month_range(month)
    sec = conn.execute("SELECT * FROM sections WHERE id = ?", (section_id,)).fetchone()
    if sec is None:
        raise ValueError("Section not found.")
    held = set(reports.school_days(conn, first, last))
    off = reports.holidays(conn, first, last)
    columns = []
    for d in range(1, calendar.monthrange(year, mon)[1] + 1):
        iso = f"{year:04d}-{mon:02d}-{d:02d}"
        wd = Date(year, mon, d).weekday()
        if iso in off:
            continue
        if iso in held or (wd < 5 and iso > today):
            columns.append(iso)
    columns = columns[:DAY_COLS]
    counted = [d for d in columns if d in held and d <= today]

    sy_start = school_year_start(conn, year, mon)
    cutoff = first_friday_of_june(sy_start)
    # the learners who were in this section during the month, also those moved to another section
    # since (section_history), so a past month's form stays the same after a transfer or year-end move
    per = reports.Periods(conn, section_id, first, last)
    ids = per.ids()
    marks_ = ",".join("?" * len(ids))
    learners = conn.execute(
        f"SELECT * FROM students WHERE id IN ({marks_}) AND (enrolled_on = '' OR enrolled_on <= ?) "
        "AND (active = 1 OR status <> 'enrolled') "
        "AND (status = 'enrolled' OR (status_date <> '' AND status_date >= ?)) "
        "ORDER BY last_name, first_name, middle_name", ids + [last, first]).fetchall() if ids else []
    att = {(r["student_id"], r["date"]): r for r in conn.execute(
        f"SELECT * FROM attendance WHERE student_id IN ({marks_}) AND date BETWEEN ? AND ?",
        ids + [first, last])} if ids else {}

    def on_roll(s, d):
        if not per.has(s["id"], d):
            return False
        if s["enrolled_on"] and d < s["enrolled_on"]:
            return False
        if s["status"] != "enrolled" and s["status_date"] and d >= s["status_date"]:
            return False
        return True

    excused = {(r["student_id"], r["date"]) for r in conn.execute(
        f"SELECT student_id, date FROM excuses WHERE student_id IN ({marks_}) AND date BETWEEN ? AND ?",
        ids + [first, last])} if ids else set()
    try:
        after = max(0, min(240, int(db.get(conn, "noout_after") or 30)))
    except ValueError:
        after = 30
    closed_cache = {}

    def day_closed(d):
        """The dismissal check for this day has run: a missing tap-out now counts."""
        if d < today:
            return True
        if d > today:
            return False
        if d not in closed_cache:
            sched = rules.schedule_for(conn, sec["profile_id"], d)
            closed_cache[d] = now.hour * 60 + now.minute >= sched["check_min"]
        return closed_cache[d]

    people = []
    for s in learners:
        marks, present, absent, tardy, run, max_run = [], [], 0, 0, 0, 0
        for d in columns:
            present.append(d in counted and on_roll(s, d) and (s["id"], d) in att)
            if d not in counted or not on_roll(s, d):
                marks.append("")
                continue
            a = att.get((s["id"], d))
            if a is None and not day_closed(d):
                marks.append("")          # today, before the dismissal check: may still come in the afternoon
                continue
            if a is None:
                marks.append(ABSENT)
                absent += 1
                run += 1
                max_run = max(max_run, run)
                continue
            run = 0
            cut = (bool(a["lunch_out"] and not a["lunch_in"])
                   or (not a["time_out"] and day_closed(d))
                   or a["out_method"] == "early") and not a["pm_ok"] and (s["id"], d) not in excused
            if a["late"] or a["in_method"] == "pm_only":
                marks.append(LATE)
                tardy += 1
            elif cut:
                marks.append(CUT)
                tardy += 1
            else:
                marks.append("")
        remark = ""
        moved_in, moved_out = per.moves(s["id"])
        if moved_out:
            remark = f"T/O {moved_out[0]} to {moved_out[1]} (same school)"
        elif s["status"] == "dropped":
            remark = f"DROPPED {s['status_date']}" + (f": {s['status_reason']}" if s["status_reason"] else "")
        elif s["status"] == "transferred_out":
            remark = f"T/O {s['status_date']}" + (f" to {s['status_reason']}" if s["status_reason"] else "")
        elif s["transferred_in"] and s["enrolled_on"][:7] == month:
            remark = f"T/I {s['enrolled_on']}" + (f" from {s['status_reason']}" if s["status_reason"] else "")
        elif moved_in:
            remark = f"T/I {moved_in[0]} from {moved_in[1]} (same school)"
        elif s["enrolled_on"] and s["enrolled_on"] > cutoff and s["enrolled_on"][:7] == month:
            remark = f"Late enrollment {s['enrolled_on']}"
        sex = (s["sex"] or "").upper()[:1]
        if sex not in ("M", "F"):
            remark = (remark + "; " if remark else "") + "Sex not set in Bantay Tap"
        name = f"{s['last_name']}, {s['first_name']}" + (f" {s['middle_name']}" if s["middle_name"] else "")
        people.append({"id": s["id"], "name": name.upper(), "sex": sex if sex in ("M", "F") else "M",
                       "marks": marks, "present": present, "absent": absent, "tardy": tardy, "remark": remark,
                       "five": max_run >= 5, "row": s})

    def summary_for(group):
        enrol = sum(1 for p in group if (not p["row"]["enrolled_on"] or p["row"]["enrolled_on"] <= cutoff)
                    and per.started_before(p["id"], cutoff))
        late_enrol = sum(1 for p in group if p["row"]["enrolled_on"][:7] == month
                         and p["row"]["enrolled_on"] > cutoff and not p["row"]["transferred_in"])
        registered = sum(1 for p in group if (p["row"]["status"] == "enrolled"
                         or (p["row"]["status_date"] and p["row"]["status_date"] > last))
                         and per.has(p["id"], min(last, today)))
        total_present = sum(1 for p in group for d in counted
                            if (p["id"], d) in att and on_roll(p["row"], d))
        ada = round(total_present / len(counted), 2) if counted else 0
        return {
            "enrol": enrol, "late_enrol": late_enrol, "registered": registered,
            "pct_enrol": round(100.0 * registered / enrol, 2) if enrol else 0,
            "ada": ada, "pct_att": round(100.0 * ada / registered, 2) if registered else 0,
            "five": sum(1 for p in group if p["five"]),
            "dropped": sum(1 for p in group if p["row"]["status"] == "dropped" and p["row"]["status_date"][:7] == month),
            "t_out": sum(1 for p in group if (p["row"]["status"] == "transferred_out"
                                              and p["row"]["status_date"][:7] == month) or per.moves(p["id"])[1]),
            "t_in": sum(1 for p in group if (p["row"]["transferred_in"] and p["row"]["enrolled_on"][:7] == month)
                        or per.moves(p["id"])[0]),
        }

    males = [p for p in people if p["sex"] == "M"]
    females = [p for p in people if p["sex"] == "F"]
    sm, sf, sa = summary_for(males), summary_for(females), summary_for(people)
    return {
        "school_id": db.get(conn, "school_id"), "school_name": db.get(conn, "school_name"),
        "school_year": db.get(conn, "school_year") or f"{sy_start}-{sy_start + 1}",
        "school_head": db.get(conn, "school_head"),
        "month_name": calendar.month_name[mon], "year": year, "month": month,
        "grade": sec["grade"], "section": sec["name"], "adviser": sec["adviser_name"],
        "columns": columns, "counted": counted, "males": males, "females": females,
        "summary": {"M": sm, "F": sf, "T": sa},
    }


# ---------- workbook ----------

def _fill_sheet(xml, data, males, females, page, pages):
    xml_holder = [xml]

    def w(ref, v):
        xml_holder[0] = set_cell(xml_holder[0], ref, v)

    w("C6", data["school_id"])
    w("K6", data["school_year"])
    w("X6", f"{data['month_name']} {data['year']}")
    w("C8", data["school_name"])
    w("X8", data["grade"])
    w("AC8", data["section"])
    for i in range(DAY_COLS):
        col = col_name(FIRST_DAY_COL + i)
        if i < len(data["columns"]):
            d = data["columns"][i]
            w(f"{col}11", int(d[8:]))
            w(f"{col}12", DAY_LETTER[Date.fromisoformat(d).weekday()])

    def block(rows, group, total_row):
        per_day = [0] * len(data["columns"])
        tot_abs = tot_tardy = 0
        for n, (row, p) in enumerate(zip(rows, group)):
            w(f"A{row}", n + 1 + (page * len(rows)))
            w(f"B{row}", p["name"])
            for i, mark in enumerate(p["marks"]):
                w(f"{col_name(FIRST_DAY_COL + i)}{row}", mark)
                per_day[i] += 1 if p["present"][i] else 0
            w(f"AC{row}", p["absent"] or "")
            w(f"AD{row}", p["tardy"] or "")
            w(f"AE{row}", p["remark"])
            tot_abs += p["absent"]
            tot_tardy += p["tardy"]
        for i, d in enumerate(data["columns"]):
            if d in data["counted"]:
                w(f"{col_name(FIRST_DAY_COL + i)}{total_row}", per_day[i])
        w(f"AC{total_row}", str(tot_abs))
        w(f"AD{total_row}", str(tot_tardy))
        return per_day, tot_abs, tot_tardy

    pm, am, tm = block(MALE_ROWS, males, 35)
    pf, af, tf = block(FEMALE_ROWS, females, 61)
    for i, d in enumerate(data["columns"]):
        if d in data["counted"]:
            w(f"{col_name(FIRST_DAY_COL + i)}62", pm[i] + pf[i])
    w("AC62", str(am + af))
    w("AD62", str(tm + tf))

    w("AC64", data["month_name"])
    w("AG64", len(data["counted"]))
    rows = [(66, "enrol"), (68, "late_enrol"), (70, "registered"), (72, "pct_enrol"), (74, "ada"),
            (75, "pct_att"), (77, "five"), (79, "dropped"), (81, "t_out"), (83, "t_in")]
    for r, key in rows:
        for col, sx in (("AH", "M"), ("AI", "F"), ("AJ", "T")):
            v = data["summary"][sx][key]
            w(f"{col}{r}", _pct(v) if key.startswith("pct") else (f"{v:g}" if isinstance(v, float) else str(v)))
    w("AD88", data["adviser"])
    w("AD92", data["school_head"])
    w("A92", f"School Form 2: Page {page + 1} of {pages}")
    x = xml_holder[0]
    x = add_merge(x, "AD88:AH88")
    x = add_merge(x, "AD92:AI92")
    return x


def _pct(v):
    return f"{v:.0f}%" if float(v).is_integer() else f"{v:.1f}%"


def write_xlsx(data, template=None):
    template = template or template_path()
    males, females = data["males"], data["females"]
    pages = max(1, math.ceil(len(males) / len(MALE_ROWS)), math.ceil(len(females) / len(FEMALE_ROWS)))
    with zipfile.ZipFile(template) as zin:
        files = {n: zin.read(n) for n in zin.namelist()}
    base_sheet = files["xl/worksheets/sheet1.xml"].decode("utf-8")
    base_rels = files["xl/worksheets/_rels/sheet1.xml.rels"].decode("utf-8")
    workbook = files["xl/workbook.xml"].decode("utf-8")
    wb_rels = files["xl/_rels/workbook.xml.rels"].decode("utf-8")
    types = files["[Content_Types].xml"].decode("utf-8")

    for page in range(pages):
        m = males[page * len(MALE_ROWS):(page + 1) * len(MALE_ROWS)]
        f = females[page * len(FEMALE_ROWS):(page + 1) * len(FEMALE_ROWS)]
        xml = _fill_sheet(base_sheet, data, m, f, page, pages)
        if page == 0:
            files["xl/worksheets/sheet1.xml"] = xml.encode("utf-8")
            continue
        n = page + 1
        xml = xml.replace(' tabSelected="1"', "")
        files[f"xl/worksheets/sheet{n}.xml"] = xml.encode("utf-8")
        files[f"xl/drawings/drawing{n}.xml"] = files["xl/drawings/drawing1.xml"]
        files[f"xl/drawings/_rels/drawing{n}.xml.rels"] = files["xl/drawings/_rels/drawing1.xml.rels"]
        files[f"xl/printerSettings/printerSettings{n}.bin"] = files["xl/printerSettings/printerSettings1.bin"]
        files[f"xl/worksheets/_rels/sheet{n}.xml.rels"] = (
            base_rels.replace("drawing1.xml", f"drawing{n}.xml")
            .replace("printerSettings1.bin", f"printerSettings{n}.bin").encode("utf-8"))
        rid = f"rIdSF2p{n}"
        wb_rels = wb_rels.replace("</Relationships>",
                                  f'<Relationship Id="{rid}" Type="http://schemas.openxmlformats.org/officeDocument/'
                                  f'2006/relationships/worksheet" Target="worksheets/sheet{n}.xml"/></Relationships>')
        workbook = workbook.replace("</sheets>", f'<sheet name="SF2 page {n}" sheetId="{100 + n}" r:id="{rid}"/></sheets>')
        types = types.replace("</Types>",
                              f'<Override PartName="/xl/worksheets/sheet{n}.xml" ContentType="application/'
                              f'vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                              f'<Override PartName="/xl/drawings/drawing{n}.xml" ContentType="application/'
                              f'vnd.openxmlformats-officedocument.drawing+xml"/></Types>')
    files["xl/workbook.xml"] = workbook.encode("utf-8")
    files["xl/_rels/workbook.xml.rels"] = wb_rels.encode("utf-8")
    files["[Content_Types].xml"] = types.encode("utf-8")

    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
        order = ["[Content_Types].xml"] + [n for n in files if n != "[Content_Types].xml"]
        for name in order:
            zout.writestr(name, files[name])
    return out.getvalue()


def sf2_xlsx(conn, section_id, month, now=None):
    data = build(conn, section_id, month, now)
    return write_xlsx(data), data
