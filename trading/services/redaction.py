"""Central redaction for credential-bearing broker/driver error text.

Broker SDKs and database drivers can embed API keys, passwords, bearer tokens
and URL credentials in exception strings.  Those strings are persisted on
``Trade.error_message``, copied into the hash-chained and legacy audit logs, and
shown in the activity UI.  Redact at those boundaries with one helper so no
caller has to remember every pattern.
"""

from __future__ import annotations

import re
from typing import Any

REDACTED = "***"

_SECRET_KEY_NAMES = frozenset(
    {
        "password",
        "passwd",
        "pwd",
        "secret",
        "token",
        "api_key",
        "apikey",
        "access_key",
        "private_key",
        "authorization",
        "signature",
        "cookie",
        "set_cookie",
        "session_id",
        "user",
        "username",
        "user_id",
        "client_id",
        "account",
        "account_id",
        "account_number",
        "acct",
        "acct_id",
        "brokerage_account_id",
        "snaptrade_account_id",
        "snaptrade_user_id",
    }
)

# ``key=value`` / ``"key": "value"`` credential assignments, plus raw broker
# header names such as APCA-API-SECRET-KEY.
_SECRET_ASSIGNMENT_RE = re.compile(
    r"(?i)([\"']?\b(?:password|passwd|pwd|secret|token|api[_-]?key|apikey|"
    r"access[_-]?key|private[_-]?key|client[_-]?(?:secret|id)|consumer[_-]?key|"
    r"user[_-]?(?:secret|id)|authorization|signature|session[_-]?id|cookie|"
    r"account[_-]?(?:id|number)?|acct(?:ount)?(?:[_-]?(?:id|number))?|"
    r"brokerage[_-]?account[_-]?id|snaptrade[_-]?(?:account|user)[_-]?id|"
    r"set[_-]?cookie|user(?:name)?|apca-api-(?:secret-key|key-id))\b[\"']?"
    r"\s*[:=]\s*)(?!(?:bearer|basic)\b)"
    r"(\"[^\"]*\"|'[^']*'|[^\s,;]+)"
)
_BEARER_RE = re.compile(r"(?i)\b(bearer|basic)\s+([A-Za-z0-9._~+/=-]{8,})")
# Database drivers phrase the credential failure as ``for user "prod_admin"``
# rather than ``user=...``.
_FOR_USER_RE = re.compile(
    r"(?i)\bfor user\s+(\"[^\"]*\"|'[^']*'|[^\s,;]+)"
)
_URL_CREDENTIALS_RE = re.compile(
    r"(?i)\b([a-z][a-z0-9+.-]*://[^/\s:@]+:)([^@\s/]+)(@)"
)
# A bare "account 0f3c..." / "account #123456" reference that was not written
# as a key=value pair.  Require at least one digit so ordinary prose such as
# "account information" is left alone.
_ACCOUNT_REFERENCE_RE = re.compile(
    r"(?i)\b(?:account|acct)(?:\s+(?:id|number))?\s*[:=#]?\s*"
    r"((?=[A-Za-z0-9._-]*\d)[A-Za-z0-9][A-Za-z0-9._-]{5,})"
)


def _redact_account_reference(match: re.Match[str]) -> str:
    prefix = match.group(0)[: match.start(1) - match.start(0)]
    return f"{prefix}{REDACTED}"


def _normalize_key(key: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(key).lower()).strip("_")


def _is_secret_key(key: Any) -> bool:
    normalized = _normalize_key(key)
    if normalized in _SECRET_KEY_NAMES:
        return True
    return normalized.endswith(
        (
            "_secret",
            "_password",
            "_token",
            "_api_key",
            "_access_key",
            "_private_key",
            "_account",
            "_account_id",
            "_account_number",
            "_acct",
            "_user_id",
            "_client_id",
        )
    )


def redact_secrets(text: Any) -> Any:
    """Return ``text`` with credential values replaced by ``***``.

    Non-string values are returned unchanged so callers can pass optional
    error fields without a type check.
    """
    if not isinstance(text, str) or not text:
        return text

    text = _SECRET_ASSIGNMENT_RE.sub(lambda match: match.group(1) + REDACTED, text)
    text = _BEARER_RE.sub(lambda match: f"{match.group(1)} {REDACTED}", text)
    text = _FOR_USER_RE.sub(f"for user {REDACTED}", text)
    text = _URL_CREDENTIALS_RE.sub(
        lambda match: f"{match.group(1)}{REDACTED}{match.group(3)}", text
    )
    text = _ACCOUNT_REFERENCE_RE.sub(_redact_account_reference, text)
    return text


def redact_secrets_in_obj(value: Any) -> Any:
    """Recursively redact credential values in dict/list payloads."""
    if isinstance(value, str):
        return redact_secrets(value)
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            if _is_secret_key(key) and item not in (None, ""):
                cleaned[key] = REDACTED
            else:
                cleaned[key] = redact_secrets_in_obj(item)
        return cleaned
    if isinstance(value, list):
        return [redact_secrets_in_obj(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_secrets_in_obj(item) for item in value)
    return value
