"""Shoot a page at 1440 / 768 / 420 into v11/.

    py _shot_page.py desk-v12            -> desk-v12.png
    py _shot_page.py desk-v12 light      -> desk-v12-light.png  (URL ?theme=light)
"""
import sys, pathlib
from playwright.sync_api import sync_playwright

name = sys.argv[1] if len(sys.argv) > 1 else "account-v12"
theme = sys.argv[2] if len(sys.argv) > 2 else ""
HERE = pathlib.Path(__file__).parent
OUT = HERE / "v11"
OUT.mkdir(exist_ok=True)
URL = f"http://127.0.0.1:8791/{name}.html" + (f"?theme={theme}" if theme else "")
STEM = f"{name}-{theme}" if theme else name

with sync_playwright() as p:
    b = p.chromium.launch()
    errs = []
    for w, h, tag in ((1440, 900, ""), (768, 1000, "-768"), (420, 900, "-420")):
        pg = b.new_page(viewport={"width": w, "height": h}, device_scale_factor=2)
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        pg.goto(URL, wait_until="networkidle")
        pg.wait_for_timeout(400)
        # full-page: resize viewport to doc height (iframes/fixed elems composite correctly)
        dh = pg.evaluate("document.documentElement.scrollHeight")
        pg.set_viewport_size({"width": w, "height": dh})
        pg.wait_for_timeout(250)
        pg.screenshot(path=str(OUT / f"{STEM}{tag}.png"))
        print(f"{STEM}{tag}.png  {w}x{dh}")
        pg.close()
    b.close()
    print("console errors:", errs or "none")
