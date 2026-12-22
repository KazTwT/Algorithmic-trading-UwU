"""US Eastern display filters for stored (UTC) datetimes.

``TIME_ZONE = "UTC"`` and ``USE_TZ = True``, so Django's ``|date:`` filter
renders UTC.  Templates that appended a literal ``ET`` to those values showed
UTC clock times labelled Eastern (``19:33 ET`` for 14:33 EST).  These filters
convert to ``America/New_York`` for display and print the real zone
abbreviation (``EST`` / ``EDT``) for the instant; stored values stay UTC.
"""

from __future__ import annotations

from django import template
from django.template.defaultfilters import date as django_date

from trading.services.market_calendar import to_eastern_time

register = template.Library()


@register.filter
def et(value, fmt: str = "d M H:i") -> str:
    """``{{ dt|et:"d M H:i" }}`` → ``20 Dec 14:33 EST`` (or ``EDT`` in summer)."""
    if not value:
        return ""
    local = to_eastern_time(value)
    return f"{django_date(local, fmt)} {local.tzname() or 'ET'}"


@register.filter
def et_date(value, fmt: str = "d M Y") -> str:
    """The US Eastern calendar date of a stored datetime, without a zone suffix."""
    if not value:
        return ""
    return django_date(to_eastern_time(value), fmt)
