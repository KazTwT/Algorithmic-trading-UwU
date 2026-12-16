"""Targeted shots for the components added in this pass.

The rail is collapsed by default and the account modal is hidden, so a plain
full-page shot cannot show either. This hovers / opens first, then clips the
page to the element's box.

ElementHandle.screenshot() refuses fixed-position and clipped elements
("element is not visible"), so this uses a clipped page screenshot instead.
"""
import pathlib
import sys

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8791/"
OUT = pathlib.Path(__file__).parent / "v11"
OUT.mkdir(exist_ok=True)

JOBS = [
    # (page, theme, action, selector, out)
    ("desk-v12.html", "", "hover-rail", ".rail", "rail-acct-dark"),
    ("desk-v12.html", "light", "hover-rail", ".rail", "rail-acct-light"),
    ("desk-v12.html", "", "open-acct", "#acct-modal .sheet", "acct-modal-dark"),
    ("desk-v12.html", "light", "open-acct", "#acct-modal .sheet", "acct-modal-light"),
    ("how-v12.html", "", "none", ".steps", "steps-dark"),
    ("how-v12.html", "light", "none", ".steps", "steps-light"),
    ("universe-v12.html", "", "hover-why", ".tbl-wrap", "why-dark"),
    ("universe-v12.html", "light", "hover-why", ".tbl-wrap", "why-light"),
    ("simulator-v12.html", "", "none", ".dev-banner", "devbanner-dark"),
    ("simulator-v12.html", "light", "none", ".dev-banner", "devbanner-light"),
]

errors = []
with sync_playwright() as p:
    br = p.chromium.launch()
    for page, theme, action, sel, out in JOBS:
        print(f"  {out} ...", end="", flush=True)
        ctx = br.new_context(viewport={"width": 1440, "height": 900},
                             device_scale_factor=2)
        pg = ctx.new_page()
        pg.on("console", lambda m: errors.append(f"{out}: {m.text}")
              if m.type == "error" else None)
        url = BASE + page + ("?theme=" + theme if theme else "")
        pg.goto(url, wait_until="load")
        pg.wait_for_timeout(400)

        if action == "hover-rail":
            pg.hover(".rail")
            pg.wait_for_timeout(500)
        elif action == "open-acct":
            pg.hover(".rail")
            pg.wait_for_timeout(400)
            pg.eval_on_selector("#acct", "el => el.click()")
            pg.wait_for_selector("#acct-modal:not([hidden])", state="visible",
                                 timeout=5000)
            pg.wait_for_timeout(250)
        elif action == "hover-why":
            pg.eval_on_selector(".why", "el => el.focus()")
            pg.wait_for_timeout(400)

        box = pg.eval_on_selector(
            sel,
            """el => { const r = el.getBoundingClientRect();
                       return {x: r.x, y: r.y, width: r.width, height: r.height}; }""",
        )
        if not box or box["width"] < 1 or box["height"] < 1:
            errors.append(f"{out}: {sel} has no box ({box})")
            print(" NO BOX")
            ctx.close()
            continue
        # clip must stay inside the viewport
        x = max(0, box["x"])
        y = max(0, box["y"])
        w = min(box["width"], 1440 - x)
        h = min(box["height"], 900 - y)
        pg.screenshot(path=str(OUT / (out + ".png")),
                      clip={"x": x, "y": y, "width": w, "height": h})
        print(f" {int(w)}x{int(h)}")
        ctx.close()
    br.close()

if errors:
    print("ERRORS:")
    for e in errors:
        print("  " + e)
    sys.exit(1)
print("done — 0 console errors")
