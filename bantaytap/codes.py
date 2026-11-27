"""Barcode (Code 128) and QR code pictures of ID codes, for schools that print IDs in their own layout.

Each picture is only the code: no name, LRN text or school details, so it can be placed on any card
design. Sizes are in millimetres and fit a CR80 card (85.6 x 54 mm, the DepEd / ATM card size).
PNG pictures carry their print size (dpi), so Word, Canva or Photoshop place them at the right size.
"""
import csv
import io
import re
import struct
import zipfile
import zlib

PATTERNS = ['212222', '222122', '222221', '121223', '121322', '131222', '122213', '122312', '132212', '221213', '221312', '231212', '112232', '122132', '122231', '113222', '123122', '123221', '223211', '221132', '221231', '213212', '223112', '312131', '311222', '321122', '321221', '312212', '322112', '322211', '212123', '212321', '232121', '111323', '131123', '131321', '112313', '132113', '132311', '211313', '231113', '231311', '112133', '112331', '132131', '113123', '113321', '133121', '313121', '211331', '231131', '213113', '213311', '213131', '311123', '311321', '331121', '312113', '312311', '332111', '314111', '221411', '431111', '111224', '111422', '121124', '121421', '141122', '141221', '112214', '112412', '122114', '122411', '142112', '142211', '241211', '221114', '413111', '241112', '134111', '111242', '121142', '121241', '114212', '124112', '124211', '411212', '421112', '421211', '212141', '214121', '412121', '111143', '111341', '131141', '114113', '114311', '411113', '411311', '113141', '114131', '311141', '411131', '211412', '211214', '211232', '2331112']

BARCODE_SIZES = {"small": (45, 12), "medium": (55, 14), "large": (65, 16)}   # width x height, mm
QR_SIZES = {"small": 20, "medium": 25, "large": 30}                          # side, mm
DPI = 600


def _code128_values(text):
    """Code 128 symbol values: set C for runs of digits (wider, easier to read bars), else set B."""
    if text.isdigit() and len(text) >= 4:
        even = len(text) - len(text) % 2
        vals = [105] + [int(text[i:i + 2]) for i in range(0, even, 2)]
        if even < len(text):
            vals += [100, ord(text[-1]) - 32]                # switch to set B for the last digit
    else:
        vals = [104] + [ord(ch) - 32 for ch in text]
    check = vals[0] + sum(v * (i + 1) for i, v in enumerate(vals[1:]))
    return vals + [check % 103, 106]


def code128_modules(text):
    """The barcode as a list of True (black) / False (white) modules, quiet zones included."""
    text = text.strip()
    if not text or any(ord(ch) < 32 or ord(ch) > 126 for ch in text):
        raise ValueError("This ID code cannot be made into a barcode: " + repr(text))
    mods = [False] * 10
    for v in _code128_values(text):
        for j, w in enumerate(PATTERNS[v]):
            mods += [j % 2 == 0] * int(w)
    return mods + [False] * 10


def qr_matrix(text, border=4):
    import segno                                     # also used for the phone-pairing QR
    rows = [list(map(bool, r)) for r in segno.make_qr(text.strip(), error="m", boost_error=False).matrix]
    n = len(rows) + 2 * border
    blank = [False] * n
    return [blank[:] for _ in range(border)] + [[False] * border + r + [False] * border for r in rows] +            [blank[:] for _ in range(border)]


def qr_available():
    try:
        import segno  # noqa: F401
        return True
    except ImportError:
        return False


def _png(rows, dpi):
    """rows of True(black)/False(white) pixels -> a 1-bit PNG with its print size."""
    h, w = len(rows), len(rows[0])
    raw = bytearray()
    for r in rows:
        raw.append(0)
        byte, nbits = 0, 0
        for px in r:
            byte = (byte << 1) | (0 if px else 1)        # 1 = white
            nbits += 1
            if nbits == 8:
                raw.append(byte); byte, nbits = 0, 0
        if nbits:
            raw.append((byte << (8 - nbits)) | ((1 << (8 - nbits)) - 1))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)
    ppm = int(round(dpi / 0.0254))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 1, 0, 0, 0, 0)) +
            chunk(b"pHYs", struct.pack(">IIB", ppm, ppm, 1)) + chunk(b"IDAT", zlib.compress(bytes(raw), 9)) +
            chunk(b"IEND", b""))


def barcode_png(text, width_mm, height_mm):
    mods = code128_modules(text)
    per = max(1, int(width_mm / 25.4 * DPI) // len(mods))      # whole pixels per bar module: sharp edges
    w = per * len(mods)
    dpi = w / (width_mm / 25.4)                               # so the picture prints exactly width_mm wide
    h = max(1, int(round(height_mm / 25.4 * dpi)))
    row = [m for m in mods for _ in range(per)]
    return _png([row] * h, dpi)


def barcode_svg(text, width_mm, height_mm):
    mods = code128_modules(text)
    bars, x = [], 0
    while x < len(mods):
        if mods[x]:
            start = x
            while x < len(mods) and mods[x]:
                x += 1
            bars.append(f'<rect x="{start}" y="0" width="{x - start}" height="1"/>')
        else:
            x += 1
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width_mm}mm" height="{height_mm}mm" '
            f'viewBox="0 0 {len(mods)} 1" preserveAspectRatio="none" shape-rendering="crispEdges">'
            f'<rect width="{len(mods)}" height="1" fill="#fff"/><g fill="#000">{"".join(bars)}</g></svg>').encode()


def qr_png(text, side_mm):
    m = qr_matrix(text)
    per = max(1, int(side_mm / 25.4 * DPI) // len(m))
    dpi = per * len(m) / (side_mm / 25.4)
    rows = []
    for r in m:
        row = [px for px in r for _ in range(per)]
        rows += [row] * per
    return _png(rows, dpi)


def qr_svg(text, side_mm):
    m = qr_matrix(text)
    n = len(m)
    cells = "".join(f'<rect x="{x}" y="{y}" width="1" height="1"/>' for y, r in enumerate(m) for x, px in enumerate(r) if px)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{side_mm}mm" height="{side_mm}mm" viewBox="0 0 {n} {n}" '
            f'shape-rendering="crispEdges"><rect width="{n}" height="{n}" fill="#fff"/><g fill="#000">{cells}</g></svg>').encode()


def _safe(s):
    s = re.sub(r"[^A-Za-z0-9 .,_-]+", "", (s or "").replace("ñ", "n").replace("Ñ", "N")).strip()
    return re.sub(r"\s+", " ", s)[:60] or "unnamed"


def people(conn, who, ids):
    """[(folder, file name, ID code, row for the list)] for the chosen people, in a stable order."""
    marks = ",".join("?" * len(ids))
    if who == "student":
        rows = conn.execute(
            "SELECT s.id, s.code, s.student_no AS no, s.last_name, s.first_name, "
            "COALESCE(sec.grade || ' ' || sec.name, 'No section') AS grp FROM students s "
            f"LEFT JOIN sections sec ON sec.id = s.section_id WHERE s.id IN ({marks}) "
            "ORDER BY grp, s.last_name, s.first_name", ids).fetchall()
    elif who == "staff":
        rows = conn.execute("SELECT id, code, staff_no AS no, last_name, first_name, 'Staff' AS grp FROM staff "
                            f"WHERE id IN ({marks}) ORDER BY last_name, first_name", ids).fetchall()
    else:
        rows = conn.execute("SELECT id, code, '' AS no, name AS last_name, '' AS first_name, 'Pickup cards' AS grp "
                            f"FROM guardians WHERE id IN ({marks}) ORDER BY name", ids).fetchall()
    out = []
    for r in rows:
        name = r["last_name"] + (", " + r["first_name"] if r["first_name"] else "")
        stem = _safe(f"{r['last_name']} {r['first_name']}".strip()).replace(" ", "-") + "_" + _safe(r["code"])
        out.append((_safe(r["grp"]), stem, r["code"], [r["grp"], r["no"], name, r["code"]]))
    return out


def make_zip(conn, who, ids, kind, fmt="png", size="medium"):
    """A ZIP of barcode or QR pictures, one per person, in a folder per section, with list.csv."""
    if kind not in ("barcode", "qr") or fmt not in ("png", "svg"):
        raise ValueError("Bad choice.")
    found = people(conn, who, ids)
    if not found:
        raise ValueError("No one to make codes for.")
    buf = io.BytesIO()
    listing = io.StringIO()
    w = csv.writer(listing)
    w.writerow(["Section", "LRN / No.", "Name", "ID code", "File"])
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        used = set()
        for folder, stem, code, row in found:
            name = f"{folder}/{stem}.{fmt}"
            k = 2
            while name in used:
                name = f"{folder}/{stem}-{k}.{fmt}"; k += 1
            used.add(name)
            if kind == "barcode":
                bw, bh = BARCODE_SIZES.get(size, BARCODE_SIZES["medium"])
                data = barcode_png(code, bw, bh) if fmt == "png" else barcode_svg(code, bw, bh)
            else:
                side = QR_SIZES.get(size, QR_SIZES["medium"])
                data = qr_png(code, side) if fmt == "png" else qr_svg(code, side)
            z.writestr(name, data)
            w.writerow(row + [name])
        z.writestr("list.csv", "﻿" + listing.getvalue())
    return buf.getvalue(), len(found)
