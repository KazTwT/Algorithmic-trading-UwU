"""Shoot every v12 page at 1440 / 768 / 420, both themes, in one browser.

    py _shot_all.py                 all pages, both themes
    py _shot_all.py light           light only
    py _shot_all.py desk-v12        one page, both themes

Writes into v11/. Reports console errors per page and any page whose document
is narrower than its viewport (a horizontal-scroll bug the linter would catch
anyway, but this is cheaper to read).
"""
import sys
import pathlib
from playwright.sync_api import sync_playwright

HERE = pathlib.Path(__file__).parent
OUT = HERE / "v11"
OUT.mkdir(exist_ok=True)

PAGES = ["desk-v12", "signals-v12", "universe-v12", "how-v12",
         "simulator-v12", "accounts-v12", "account-v12", "settings-v12",
         "states-v12"]
THEMES = ["", "light"]
SIZES = ((1440, 900, ""), (768, 1000, "-768"), (420, 900, "-420"))

args = sys.argv[1:]
if args and args[0] in ("light", "dark"):
    THEMES = [""] if args[0] == "dark" else ["light"]
    args = args[1:]
if args:
    PAGES = args

bad = []
with sync_playwright() as p:
    b = p.chromium.launch()
    for name in PAGES:
        for theme in THEMES:
            url = f"http://127.0.0.1:8791/{name}.html" + (f"?theme={theme}" if theme else "")
            stem = f"{name}-{theme}" if theme else name
            errs = []
            for w, h, tag in SIZES:
                pg = b.new_page(viewport={"width": w, "height": h}, device_scale_factor=2)
                pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
                pg.goto(url, wait_until="networkidle")
                pg.wait_for_timeout(350)
                dh = pg.evaluate("document.documentElement.scrollHeight")
                sw = pg.evaluate("document.documentElement.scrollWidth")
                pg.set_viewport_size({"width": w, "height": dh})
                pg.wait_for_timeout(200)
                pg.screenshot(path=str(OUT / f"{stem}{tag}.png"))
                if sw > w + 1:
                    bad.append(f"{stem}{tag}: scrollWidth {sw} > {w}")
                pg.close()
            print(f"{stem:26} 3 sizes  console: {errs or 'none'}")
    b.close()

print()
print("horizontal scroll:", bad or "none")
