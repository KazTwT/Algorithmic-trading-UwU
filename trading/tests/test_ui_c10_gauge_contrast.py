"""UI-C10: light-theme gauge tick labels must clear WCAG AA.

The tick label hangs below the 1px tick line, but contrast checkers resolve its
background from the .gtick parent (--line-2).  In light mode --t3 on --line-2 is
3.62:1 at 11px, so the light theme overrides the label to --t2.
"""

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

CSS_PATH = Path(settings.BASE_DIR) / "trading" / "static" / "ui" / "v12.css"


def _luminance(hex_color):
    value = hex_color.lstrip("#")
    channels = [int(value[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    linear = [
        c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels
    ]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(fg, bg):
    a, b = _luminance(fg), _luminance(bg)
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


class GaugeTickContrastTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.css = CSS_PATH.read_text(encoding="utf-8")
        light_block = re.search(
            r'html\[data-theme="light"\]\{(.*?)\n\}', cls.css, re.S
        ).group(1)
        cls.light = dict(re.findall(r"--([\w-]+):(#[0-9A-Fa-f]{6})", light_block))

    def test_light_theme_overrides_the_tick_label_to_t2(self):
        self.assertRegex(
            self.css,
            r'html\[data-theme="light"\]\s+\.gtick\s+span\s*\{\s*color:\s*var\(--t2\)\s*;?\s*\}',
        )

    def test_dark_theme_tick_label_still_uses_t3(self):
        self.assertRegex(
            self.css,
            r"\.gtick span\{[^}]*color:var\(--t3\)",
        )

    def test_light_t3_on_line2_would_fail_aa(self):
        ratio = _contrast(self.light["t3"], self.light["line-2"])
        self.assertLess(ratio, 4.5)

    def test_light_t2_on_line2_clears_aa(self):
        ratio = _contrast(self.light["t2"], self.light["line-2"])
        self.assertGreaterEqual(ratio, 4.5)

    def test_light_t2_on_panel_clears_aa(self):
        ratio = _contrast(self.light["t2"], self.light["panel"])
        self.assertGreaterEqual(ratio, 4.5)
