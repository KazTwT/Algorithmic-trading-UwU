"""Developer tools: the registry and the per-tool switches behind developer mode.

Developer mode is a master switch.  It reveals the Developer tools list in
Settings and gates every tool, but turning it on never turns a tool on: each
tool has its own persisted toggle in the session pref ``dev_tools`` and the
effective state is ``developer mode AND the tool's own switch``.

The registry is the single source of truth for the Settings page, the sidebar
and the backend gate (``dev_tool_enabled``), so a tool cannot be listed in one
place and enforced in another.
"""

from __future__ import annotations

from trading.models import SystemSettings

#: Every developer tool, in the order Settings lists them.
DEV_TOOLS = (
    {
        "key": "simulator",
        "label": "Simulator",
        "desc": (
            "Adds the Simulator to the sidebar. It replays a strategy over "
            "history and never touches a real account."
        ),
        "beta": False,
    },
    {
        "key": "eli5",
        "label": "Explain like I’m 5",
        "desc": (
            "Rewrites the explanations on How it works in plain words. Every "
            "number, threshold and setting stays exactly the same — only the "
            "wording changes."
        ),
        "beta": True,
    },
)

DEV_TOOL_KEYS = tuple(tool["key"] for tool in DEV_TOOLS)


def as_bool(value) -> bool:
    """JSON booleans, form strings and 0/1 all mean what they look like."""
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "on", "yes")
    return bool(value)


def dev_tool_prefs(prefs: dict) -> dict:
    """Per-tool developer switches, every tool defaulting to off.

    The ELI5 switch predates the per-tool map and stored a bare ``eli5`` key;
    that key is still honoured so an old session keeps its choice.
    """
    stored = prefs.get("dev_tools")
    stored = stored if isinstance(stored, dict) else {}
    out = {key: as_bool(stored.get(key)) for key in DEV_TOOL_KEYS}
    if "eli5" in prefs and "eli5" not in stored:
        out["eli5"] = as_bool(prefs.get("eli5"))
    return out


def dev_mode_on(prefs: dict, settings_obj=None) -> bool:
    """Developer mode: the session copy wins, else the DB field."""
    value = prefs.get("dev")
    if value is None:
        if settings_obj is None:
            settings_obj = SystemSettings.get_settings()
        return bool(settings_obj.developer_mode)
    return value == "on"


def dev_tool_enabled(request, name: str) -> bool:
    """True when developer mode is on AND the tool's own switch is on."""
    prefs = request.session.get("ui_prefs") or {}
    if not dev_mode_on(prefs):
        return False
    return bool(dev_tool_prefs(prefs).get(name))


def dev_tool_denied(name: str):
    """The JSON an API returns when its developer tool is switched off."""
    from django.http import JsonResponse

    return JsonResponse(
        {
            "success": False,
            "error": f"{name} is a developer tool and is switched off.",
        },
        status=403,
    )
