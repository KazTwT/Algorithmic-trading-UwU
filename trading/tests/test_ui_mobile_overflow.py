"""UI-B6: no horizontal page overflow on a phone.

Three separate causes, all in ``v12.css``:

* the activity feed row is a ``1fr auto`` grid whose value cell is
  ``white-space:nowrap`` — a 38-char detail line made the tracks wider than the
  panel and pushed the whole page sideways (36px at 390, 106px at 320);
* the portfolio card footer is a nowrap flex row, so the Switch / Delete / Open
  buttons ran past the card edge at 320;
* a 120-char account name is both the topbar ``h1`` and the card ``.pf-name``,
  and neither wrapped (1071px of overflow at 390).

The fix stacks the feed on phones, lets the card footer wrap, and gives the
name/title rules ``overflow-wrap:anywhere`` plus ``min-width:0`` on the flex and
grid parents so they can actually shrink.
"""

from __future__ import annotations

import re
from pathlib import Path

from django.conf import settings as django_settings
from django.test import TestCase


def _asset(name: str) -> str:
    path = Path(django_settings.BASE_DIR) / "trading" / "static" / "ui" / name
    return path.read_text(encoding="utf-8")


def _media_blocks(css: str, query: str) -> list[str]:
    """Return the body of every ``@media <query>{...}`` block."""
    bodies = []
    start = 0
    while True:
        try:
            start = css.index(f"@media {query}", start)
        except ValueError:
            return bodies
        open_at = css.index("{", start)
        depth = 0
        for i in range(open_at, len(css)):
            if css[i] == "{":
                depth += 1
            elif css[i] == "}":
                depth -= 1
                if depth == 0:
                    bodies.append(css[open_at + 1 : i])
                    start = i + 1
                    break
        else:
            raise AssertionError(f"unterminated @media {query}")


def _media_block(css: str, query: str, needle: str) -> str:
    """Return the ``@media <query>`` block that contains ``needle``."""
    for body in _media_blocks(css, query):
        if needle in body:
            return body
    raise AssertionError(f"no @media {query} block contains {needle!r}")


def _rule(css: str, selector: str) -> str:
    """Return the declaration block for the rule whose selector is ``selector``."""
    match = re.search(
        r"^[ \t]*" + re.escape(selector) + r"\s*\{([^}]*)\}", css, re.MULTILINE
    )
    if not match:
        raise AssertionError(f"missing rule {selector}")
    return match.group(1)


class MobileOverflowCssTests(TestCase):
    def setUp(self):
        self.css = _asset("v12.css")
        self.phone = _media_block(self.css, "(max-width:520px)", ".fr{")

    def test_activity_feed_stacks_on_a_phone(self):
        self.assertIn(".fr{grid-template-columns:minmax(0,1fr)}", self.phone)
        block = _rule(self.phone, ".fr .v")
        self.assertIn("white-space:normal", block)
        self.assertIn("overflow-wrap:anywhere", block)

    def test_activity_value_wraps_inside_a_capped_column(self):
        # UI-C19: the detail is no longer cut at 38 chars, so the value column
        # is capped at 34ch and wraps instead of pushing the panel sideways.
        desktop = self.css.split("@media (max-width:520px)", 1)[0]
        block = _rule(desktop, ".fr .v")
        self.assertIn("white-space:normal", block)
        self.assertIn("overflow-wrap:anywhere", block)
        self.assertIn("text-align:right", block)
        self.assertIn("minmax(0,34ch)", _rule(desktop, ".fr"))

    def test_portfolio_card_footer_wraps(self):
        self.assertIn("flex-wrap:wrap", _rule(self.css, ".pf-card .pf-foot"))

    def test_portfolio_card_can_shrink_in_the_grid(self):
        self.assertIn("min-width:0", _rule(self.css, ".pf-card"))

    def test_long_account_name_wraps_in_the_card(self):
        self.assertIn("overflow-wrap:anywhere", _rule(self.css, ".pf-card .pf-name"))
        self.assertIn("overflow-wrap:anywhere", _rule(self.css, ".pf-name"))

    def test_long_account_name_wraps_in_the_topbar(self):
        self.assertIn("overflow-wrap:anywhere", _rule(self.css, ".brand h1"))
        brand = _rule(self.css, ".brand")
        self.assertIn("min-width:0", brand)
        self.assertIn("flex-wrap:wrap", brand)
