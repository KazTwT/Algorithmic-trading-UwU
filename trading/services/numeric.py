"""Strict parsing for operator-supplied numbers (API and form fields).

``Decimal`` accepts ``NaN`` and ``Infinity`` and raises ``InvalidOperation``
(an ``ArithmeticError``, not ``ValueError``) for garbage.  Callers that catch
only ``ValueError`` therefore either 500 or store a non-finite value.  These
helpers never raise on untrusted input: they return ``None``.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Optional


def parse_finite_decimal(value: object) -> Optional[Decimal]:
    """Return a finite ``Decimal``, or ``None`` for blank/garbage/NaN/Infinity."""

    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = Decimal(text)
    except (InvalidOperation, TypeError, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def parse_positive_finite_decimal(value: object) -> Optional[Decimal]:
    """Return a strictly positive finite ``Decimal``, or ``None``."""

    parsed = parse_finite_decimal(value)
    if parsed is None or parsed <= 0:
        return None
    return parsed
