"""Content-hashed URLs for the v12 UI assets.

``base.html`` used to hardcode ``?v=20`` on the stylesheet and the script.  That
token is the *only* thing that busts the browser cache: the filenames are
unhashed (``CompressedStaticFilesStorage``, not the Manifest variant) and
WhiteNoise decides how long to cache a file from its path alone, so it never
sees the query string.  A hand-bumped integer is one forgotten edit away from
serving year-old CSS, which is exactly the failure mode that makes a theme fix
look like it did not deploy.

This derives the token from the file's own bytes instead, so it cannot go stale.
The digest is memoised on ``(path, mtime, size)`` so an edit invalidates it
without a process restart.
"""

from __future__ import annotations

import hashlib
import os
from functools import lru_cache
from pathlib import Path

from django import template
from django.conf import settings
from django.contrib.staticfiles import finders
from django.templatetags.static import static

register = template.Library()


def _locate(name: str) -> str | None:
    """Absolute path of a static file, via the finders then STATIC_ROOT."""
    found = finders.find(name)
    if found:
        return found
    root = getattr(settings, "STATIC_ROOT", None)
    if root:
        candidate = Path(root) / name
        if candidate.is_file():
            return str(candidate)
    return None


@lru_cache(maxsize=64)
def _digest(path: str, mtime_ns: int, size: int) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()[:10]


@register.simple_tag
def asset(name: str) -> str:
    """``{% asset 'ui/v12.css' %}`` → ``/static/ui/v12.css?v=1a2b3c4d5e``."""
    path = _locate(name)
    if path is None:
        return static(name)
    stat = os.stat(path)
    return f"{static(name)}?v={_digest(path, stat.st_mtime_ns, stat.st_size)}"
