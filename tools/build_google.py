"""Builds bantaytap/templates/google-script.js, the Google Apps Script for the online copy, from
cloud/google/Code.src.js, the viewer page, the shared styles and the logo.
Bantay Tap fills in the school's upload key when the admin copies it.
Run:  python tools/build_google.py"""
import base64
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, "bantaytap", "web")
EXTRA_CSS = """
.onl-top { background: #0D1A2E; color: #fff; padding: 12px 18px; display: flex; align-items: center; gap: 14px; }
.onl-top img { height: 34px; }
.onl-top .t { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.onl-top .t span { font-size: 12.5px; color: #A9B8D0; }
.onl-top button { background: transparent; color: #fff; border-color: rgba(255,255,255,.35); }
.onl-tabs { display: flex; gap: 6px; padding: 12px 18px 0; max-width: 1136px; margin: 0 auto; overflow-x: auto; }
.onl-tabs button[aria-selected="true"] { background: #0D1A2E; color: #fff; border-color: #0D1A2E; }
main { padding: 16px 18px 40px; }
@media (max-width: 600px) { .onl-top { padding: 10px 12px; gap: 10px; } .onl-top img { height: 24px; } .onl-top .t b { font-size: 14px; } }
.btnlink { display: inline-flex; align-items: center; min-height: 36px; padding: 6px 14px; border-radius: 9px; background: #1668F2; color: #fff; font-weight: 600; text-decoration: none; }
.mono { font-family: Consolas, monospace; }
"""


def data_uri(path, mime="image/png"):
    with open(path, "rb") as f:
        return f"data:{mime};base64," + base64.b64encode(f.read()).decode()


def small_logo():
    """The dark-background Kleis logo at a small size, to keep the script light."""
    try:
        from PIL import Image
        import io
        im = Image.open(os.path.join(WEB, "img", "kleis-logo-dark.png"))
        im.thumbnail((300, 100))
        buf = io.BytesIO()
        im.save(buf, "PNG", optimize=True)
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    except ImportError:
        return data_uri(os.path.join(WEB, "img", "kleis-logo-dark.png"))


def main():
    src = open(os.path.join(ROOT, "cloud", "google", "Code.src.js"), encoding="utf-8").read()
    css = open(os.path.join(WEB, "style.css"), encoding="utf-8").read() + EXTRA_CSS
    out = (src.replace('"__CSS__"', json.dumps(css))
              .replace('"__LOGO__"', json.dumps(small_logo()))
              .replace('"__APP_HTML__"', json.dumps(open(os.path.join(ROOT, "cloud", "google", "viewer.html"), encoding="utf-8").read()))
              .replace('"__APP_JS__"', json.dumps(open(os.path.join(ROOT, "cloud", "google", "viewer.js"), encoding="utf-8").read())))
    assert "__" + "CSS__" not in out and "__APP_" + "JS__" not in out and "__LOGO" + "__" not in out
    path = os.path.join(ROOT, "bantaytap", "templates", "google-script.js")
    with open(path, "w", encoding="utf-8") as f:
        f.write(out)
    print(f"Wrote {path} ({len(out) // 1024} KB)")


if __name__ == "__main__":
    main()
