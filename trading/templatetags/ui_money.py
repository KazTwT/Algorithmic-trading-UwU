"""Money formatting for the v12 templates.

The account detail tables printed raw ``floatformat:2`` numbers — no ``$``, no
thousands separator — while every other page went through ``money()``.  One
filter so the template and the view share the same formatter.
"""

from __future__ import annotations

from django import template

from trading.ui_views import money as _money

register = template.Library()


@register.filter
def money(value, dp: int = 2) -> str:
    """``{{ 104382.19|money }}`` → ``$104,382.19``; missing → ``—``."""
    if value is None or value == "":
        return "\u2014"
    return _money(value, int(dp))
