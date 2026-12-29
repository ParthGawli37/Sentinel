"""Plain words for what a tool call does and how it went (ADR-026).

The screen shows a plain sentence first ("Open "Roles & Permissions" from the page")
and, on a dimmer line under it, where: the page address and the element's locator.
Tool names, raw arguments, element numbers (e12) and evidence IDs stay in the logs and
reports. Tools that know more (the browser knows each element's label and id) give
their own wording through ``ToolSpec.describe``; everything else uses this table.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

# Imperative phrases, filled from the call's arguments. Also used to turn a planner's
# JSON tool calls into plain plan steps (orchestrator.agent.clean_plan).
PLAIN: dict[str, str] = {
    "browser_open": "Open {url}",
    "browser_read": "Read the page",
    "browser_click": "Click {element}",
    "browser_double_click": "Double-click {element}",
    "browser_hover": "Point at {element}",
    "browser_type": "Type into {element}",
    "browser_press": "Press {key}",
    "browser_select": "Pick {option}",
    "browser_drag": "Drag {element}",
    "browser_scroll": "Scroll the page",
    "browser_upload": "Upload a file",
    "browser_dialogs": "Set how pop-up dialogs are answered",
    "browser_windows": "Switch browser window",
    "browser_right_click": "Right-click to open a menu",
    "browser_login": "Log in with the saved test account",
    "android_install": "Install the app",
    "android_launch": "Start the app",
    "android_screen": "Read the phone screen",
    "android_tap": "Tap {element}",
    "android_type": "Type on the phone",
    "android_key": "Press {key} on the phone",
    "android_swipe": "Swipe {direction}",
    "http_get": "Fetch {url}",
    "framework_run": "Run your automation suite {suite}",
    "web_search": "Look up online: {question}",
    "remember": "Note for next time: {text}",
    "save_workflow": "Write down the workflow of {module}",
    "save_navigation": "Save the navigation map in order",
    "skip_menu_item": "Skip {label}",
    "record_finding": "Problem found: {title}",
    "save_test_case": "Write test case: {title}",
    "case_result": "Test case result: {status}",
    "ask_person": "Ask you: {question}",
    "finish": "Finish and report",
}

_MAX = 90


def _short(value: object) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= _MAX else text[: _MAX - 1] + "..."


def plain_call(tool: str, args: Mapping[str, object]) -> str:
    """``browser_open {"url": "https://x/a"}`` -> ``Open https://x/a``."""
    template = PLAIN.get(tool)
    if template is None:
        return tool.replace("_", " ").capitalize()
    values = {k: _short(v) for k, v in args.items()}
    try:
        return template.format(**values)
    except (KeyError, IndexError):
        return re.sub(r"\s*\{[a-z_]+\}", "", template).strip() or tool.replace("_", " ")


_PERMISSION_EFFECT = {
    "delete": "it would delete something",
    "modify": "it would change something",
    "write": "it would save something",
    "execute": "it acts on the site",
    "read": "it opens a site that is not one of this project's sites",
}


def effect(permission: str, why: str = "") -> str:
    """What an action would do, in words: from the risk check's reason if it has one
    ("this click deletes data"), else from the permission it needs."""
    reason = re.sub(r"^(this|the) (click|tap|choice|page|address|action)\s+", "", why.strip())
    if reason:
        return f"it {reason}" if not reason.startswith("it ") else reason
    return _PERMISSION_EFFECT.get(permission.lower(), f"it needs {permission} permission")


_EVIDENCE = re.compile(r"\n?Evidence: .*$", re.DOTALL)
_NOISE = re.compile(r"^(Done|Error|Denied|Invalid arguments|Unknown tool):\s*", re.IGNORECASE)


def outcome(ok: bool, decision: str, text: str, *, permission: str = "", why: str = "") -> str:
    """How a call went, in a few words: ``done``, ``skipped: ...``, ``failed: ...``, or
    ``page shows problems: ...`` when the action worked but the page showed errors."""
    if decision == "deny":
        if permission.lower() == "read" and not why:
            return "skipped: that site is not one of this project's sites"
        return f"skipped: {effect(permission, why)}, and this run may not do that"
    if ok:
        return "done"
    body = _EVIDENCE.sub("", text or "").strip()
    first = next((line.strip() for line in body.splitlines() if line.strip()), "")
    lines = [line.strip() for line in body.splitlines()]
    for prefix in ("Console errors:", "Failed requests:", "HTTP status:"):
        for line in lines:
            if line.startswith(prefix) and (
                prefix != "HTTP status:" or re.search(r"\b[45]\d\d\b", line)
            ):
                return "page shows problems: " + _short(line)
    if first.startswith(("Done:", "Now on page")):
        return "page shows problems"
    return "failed: " + _short(_NOISE.sub("", first)) if first else "failed"
