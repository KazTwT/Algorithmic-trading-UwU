"""Screenshot one element: py _shot_el.py <url> <selector> <out.png>"""
import sys
from playwright.sync_api import sync_playwright

url, sel, out = sys.argv[1], sys.argv[2], sys.argv[3]
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1440, "height": 900}, device_scale_factor=3)
    pg.goto(url, wait_until="networkidle")
    pg.wait_for_timeout(300)
    pg.locator(sel).first.screenshot(path=out)
    print("wrote", out)
    b.close()
