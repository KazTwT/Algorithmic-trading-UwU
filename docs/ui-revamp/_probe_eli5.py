"""Verify the Display + Developer sections and the explain-like-I'm-5 switch.

1. open Settings, click How it reads, assert the theme select
2. click Developer, assert the eli5 switch and its Beta tag
3. flip the switch, assert html[data-eli5] and localStorage
4. load How it works, assert the plain copy is the visible one
5. flip it back, assert the technical copy returns
6. repeat the Developer section in light mode
7. Save changes closes the sheet and lands on the desk
"""
import sys
from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8791/"
OUT = "v11/display-section.png"
OUT_DEV = "v11/developer-section.png"
OUT_LIGHT = "v11/developer-section-light.png"
fails = []


def check(name, got, want):
    ok = got == want
    print(f"  {'ok  ' if ok else 'FAIL'}  {name}: {got!r}")
    if not ok:
        fails.append(f"{name}: got {got!r}, want {want!r}")


with sync_playwright() as p:
    b = p.chromium.launch()
    ctx = b.new_context(viewport={"width": 1440, "height": 900})
    pg = ctx.new_page()
    errs = []
    pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)

    # ---- 1. How it reads: theme only
    pg.goto(BASE + "settings-v12.html", wait_until="networkidle")
    pg.click('.ovl-ni[data-go="sec-display"]')
    pg.wait_for_timeout(400)
    check("display section visible", pg.is_visible("#sec-display"), True)
    check("theme select value", pg.input_value("#set-theme"), "dark")
    check("eli5 switch not in display", pg.is_visible("#sec-display #eli5-switch"), False)
    pg.screenshot(path=OUT, full_page=False)
    print(f"  shot  {OUT}")

    # ---- 2. Developer: the switch and its Beta tag
    pg.click('.ovl-ni[data-go="sec-dev"]')
    pg.wait_for_timeout(400)
    check("developer section visible", pg.is_visible("#sec-dev"), True)
    check("display section hidden", pg.is_visible("#sec-display"), False)
    check("eli5 switch lives in developer", pg.is_visible("#sec-dev #eli5-switch"), True)
    check("beta tag present", pg.inner_text("#sec-dev .row-t .badge"), "BETA")
    check("beta tag is the warn variant",
          pg.get_attribute("#sec-dev .row-t .badge", "class"), "badge badge-warn")
    check("eli5 switch starts off",
          pg.get_attribute("#eli5-switch", "aria-checked"), "false")
    check("preview shows technical", pg.is_visible(".e5-prev .e5-tech"), True)
    check("preview hides plain", pg.is_visible(".e5-prev .e5-simp"), False)
    pg.screenshot(path=OUT_DEV, full_page=False)
    print(f"  shot  {OUT_DEV}")

    # ---- 3. flip it on
    pg.click("#eli5-switch")
    pg.wait_for_timeout(200)
    check("switch now on", pg.get_attribute("#eli5-switch", "aria-checked"), "true")
    check("preview shows plain", pg.is_visible(".e5-prev .e5-simp"), True)
    check("preview hides technical", pg.is_visible(".e5-prev .e5-tech"), False)
    check("html attr set",
          pg.evaluate("document.documentElement.getAttribute('data-eli5')"), "on")
    check("persisted",
          pg.evaluate("localStorage.getItem('instrument-eli5')"), "1")

    # ---- 4. the how page picks it up
    pg.goto(BASE + "how-v12.html", wait_until="networkidle")
    check("how page attr",
          pg.evaluate("document.documentElement.getAttribute('data-eli5')"), "on")
    plain = pg.inner_text(".flow-notes > div:first-child p")
    check("plain copy shown", plain.startswith("Eleven different ways"), True)
    check("technical copy hidden",
          pg.is_visible(".flow-notes > div:first-child .e5-tech"), False)
    lede = pg.inner_text(".lede")
    check("plain lede shown", lede.startswith("Core owns"), True)

    # ---- 5. flip it back
    pg.goto(BASE + "settings-v12.html", wait_until="networkidle")
    pg.click('.ovl-ni[data-go="sec-dev"]')
    pg.wait_for_timeout(300)
    check("switch restored on", pg.get_attribute("#eli5-switch", "aria-checked"), "true")
    pg.click("#eli5-switch")
    pg.wait_for_timeout(200)
    check("switch now off", pg.get_attribute("#eli5-switch", "aria-checked"), "false")
    pg.goto(BASE + "how-v12.html", wait_until="networkidle")
    tech = pg.inner_text(".flow-notes > div:first-child p")
    check("technical copy back", tech.startswith("Eleven moving averages"), True)

    # ---- 6. the same section in light mode
    pg.goto(BASE + "settings-v12.html", wait_until="networkidle")
    pg.click('.ovl-ni[data-go="sec-display"]')
    pg.wait_for_timeout(300)
    pg.select_option("#set-theme", "light")
    pg.wait_for_timeout(300)
    check("light theme applied",
          pg.evaluate("document.documentElement.getAttribute('data-theme')"), "light")
    pg.click('.ovl-ni[data-go="sec-dev"]')
    pg.wait_for_timeout(300)
    check("preview visible in light", pg.is_visible(".e5-prev"), True)
    check("beta tag visible in light", pg.is_visible("#sec-dev .row-t .badge"), True)
    pg.click("#eli5-switch")
    pg.wait_for_timeout(200)
    check("light preview shows plain", pg.is_visible(".e5-prev .e5-simp"), True)
    pg.screenshot(path=OUT_LIGHT, full_page=False)
    print(f"  shot  {OUT_LIGHT}")
    pg.click("#eli5-switch")
    pg.click('.ovl-ni[data-go="sec-display"]')
    pg.wait_for_timeout(200)
    pg.select_option("#set-theme", "dark")
    pg.wait_for_timeout(200)

    # ---- 7. Save changes closes the sheet, with the reverse animation
    save = pg.locator(".ovl-foot .btn-primary")
    check("save is a link", save.evaluate("e => e.tagName"), "A")
    check("save targets the desk", save.get_attribute("href"), "desk-v12.html")
    check("sheet animates in",
          pg.evaluate("getComputedStyle(document.querySelector('.ovl-sheet')).animationName"),
          "ovlSheet")
    save.click()
    pg.wait_for_timeout(60)
    check("closing class applied",
          pg.evaluate("document.querySelector('.ovl').classList.contains('closing')"), True)
    check("sheet animates out",
          pg.evaluate("getComputedStyle(document.querySelector('.ovl-sheet')).animationName"),
          "ovlSheetOut")
    check("scrim animates out",
          pg.evaluate("getComputedStyle(document.querySelector('.ovl')).animationName"),
          "ovlScrimOut")
    pg.wait_for_url("**/desk-v12.html", timeout=5000)
    pg.wait_for_load_state("networkidle")
    check("save closed the sheet", pg.is_visible(".ovl"), False)
    check("save landed on the desk", pg.url.endswith("desk-v12.html"), True)

    # ---- 8. the X and Cancel take the same path out
    pg.goto(BASE + "settings-v12.html", wait_until="networkidle")
    pg.click(".ovl-x")
    pg.wait_for_timeout(60)
    check("x applies closing",
          pg.evaluate("document.querySelector('.ovl').classList.contains('closing')"), True)
    pg.wait_for_url("**/desk-v12.html", timeout=5000)
    check("x landed on the desk", pg.url.endswith("desk-v12.html"), True)

    pg.goto(BASE + "settings-v12.html", wait_until="networkidle")
    pg.click(".ovl-foot .btn-ghost")
    pg.wait_for_timeout(60)
    check("cancel applies closing",
          pg.evaluate("document.querySelector('.ovl').classList.contains('closing')"), True)
    pg.wait_for_url("**/desk-v12.html", timeout=5000)
    check("cancel landed on the desk", pg.url.endswith("desk-v12.html"), True)

    check("console errors", errs, [])
    b.close()

print()
if fails:
    print(f"FAILED {len(fails)}")
    for f in fails:
        print("  " + f)
    sys.exit(1)
print("PASS — display + developer sections, eli5 switch, save closes")
