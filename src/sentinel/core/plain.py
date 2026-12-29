"""Clean text a model wrote before a person sees it (ADR-026).

Models do not always follow style rules, so the screen gets a deterministic clean-up:
JSON tool calls become nothing, tool names become plain verbs, element numbers and
evidence IDs go (they stay in logs and reports). URLs, bug codes (BUG-01), test case
IDs (TC-..) and task IDs stay, because people type them.
"""

from __future__ import annotations

import re

_FENCED_JSON = re.compile(r"```(?:json)?\s*\{.*?\}\s*```", re.DOTALL)
_CODE = re.compile(
    r"(^[ \t]*```(?!(?:json)?\s*\{)[^\n]*\n.*?^[ \t]*```[ \t]*$)", re.DOTALL | re.MULTILINE
)
_TOOL_JSON_LINE = re.compile(
    r"^\s*\{\s*\"(?:tool|name|function|arguments|args)\".*\}\s*,?\s*$", re.MULTILINE
)
_EVIDENCE_LIST = re.compile(
    r"\s*\(?\b(?:evidence(?: ids?)?|ev(?:idence)?\s*ids?)\s*:?\s*"
    r"ev_[0-9a-f]+(?:\s*,\s*ev_[0-9a-f]+)*\)?\.?",
    re.IGNORECASE,
)
_EVIDENCE_ID = re.compile(r"\s*\(?\bev_[0-9a-f]{6,}\b\)?(?:\s*,(?=\s*ev_))?")
_ELEMENT_REF = re.compile(r"\b(?:element|elements|id)\s+[ea]\d{1,4}\b", re.IGNORECASE)
_BARE_ELEMENT = re.compile(r"\s*\((?:[ea]\d{1,4})\)|(?<=\s)[ea]\d{1,4}(?=:\s)")
_TOOL_WORDS = {
    "browser_open": "open",
    "browser_read": "read the page",
    "browser_click": "click",
    "browser_double_click": "double-click",
    "browser_hover": "point at",
    "browser_type": "type",
    "browser_press": "press a key",
    "browser_select": "pick",
    "browser_drag": "drag",
    "browser_scroll": "scroll",
    "browser_upload": "upload",
    "browser_dialogs": "answer dialogs",
    "browser_windows": "switch window",
    "browser_right_click": "right-click",
    "browser_login": "log in",
    "android_tap": "tap",
    "android_type": "type",
    "android_swipe": "swipe",
    "android_screen": "read the screen",
    "android_launch": "start the app",
    "android_install": "install the app",
    "android_key": "press a key",
    "http_get": "fetch",
    "record_finding": "record a problem",
    "remember": "note",
    "save_workflow": "write down the workflow",
    "save_navigation": "save the navigation map",
    "skip_menu_item": "skip",
    "save_test_case": "write a test case",
    "case_result": "record the result",
}
_TOOL_NAME = re.compile(r"`?\b(" + "|".join(sorted(_TOOL_WORDS, key=len, reverse=True)) + r")\b`?")
_SPACES = re.compile(r"[ \t]{2,}")
_BLANKS = re.compile(r"\n{3,}")


def clean_text(text: str) -> str:
    """Model prose for the screen: no tool JSON, tool names, element numbers or
    evidence IDs. Leaves URLs and the IDs people type alone."""
    if not text:
        return text
    # Code to copy stays exactly as it was written (ADR-060).
    parts = _CODE.split(text)
    if len(parts) > 1:
        return "\n".join(
            p.strip("\n") if n % 2 else clean_text(p) for n, p in enumerate(parts) if p.strip()
        )
    out = _FENCED_JSON.sub("", text)
    out = _TOOL_JSON_LINE.sub("", out)
    out = _EVIDENCE_LIST.sub("", out)
    out = _EVIDENCE_ID.sub("", out)
    out = _ELEMENT_REF.sub("the element", out)
    out = _BARE_ELEMENT.sub("", out)
    out = _TOOL_NAME.sub(lambda m: _TOOL_WORDS[m.group(1)], out)
    out = _SPACES.sub(" ", out)
    out = re.sub(r" +([.,;:])", r"\1", out)
    out = re.sub(r"(?<!\.)\.\.(?!\.)", ".", out)
    return _BLANKS.sub("\n\n", out).strip()


_RULE_ROW = re.compile(r"^\|?[\s:|-]*-[\s:|-]*\|?$")


def speakable(text: str, *, done: bool = True) -> str:
    """Chat prose that also reads well aloud (ADR-041): a table becomes one line per row
    ("0: below the minimum, should reject"), a heading becomes a line that ends with ":",
    and bold marks go. With
    ``done=False`` the text is still being written: whatever could still change (the last
    word, an unfinished table row) is held back, so each result starts with the last."""
    if not done:
        text = text[: max(text.rfind(" "), text.rfind("\n")) + 1]
    lines = text.split("\n")
    out: list[str] = []
    code = False
    for i, line in enumerate(lines):
        row = line.strip()
        if row.startswith("```") or code:  # code to copy: not a sign is changed
            code = code != row.startswith("```")
            out.append(line)
            continue
        if not row.startswith("|"):
            words = re.sub(r"^\s*#+\s+", "", line).replace("**", "")
            if words != line.replace("**", "") and (done or i + 1 < len(lines)):
                words = words.rstrip(" :") + ":"
            out.append(words)
            continue
        ended = done or i + 1 < len(lines)  # this row is complete
        after = lines[i + 1].strip() if i + 1 < len(lines) else ""
        after_known = done or i + 2 < len(lines)
        if not ended or not after_known:
            break
        if _RULE_ROW.match(row) or (after.startswith("|") and _RULE_ROW.match(after)):
            continue  # the ruler, and the header above it
        cells = [c.strip().replace("**", "") for c in row.strip("|").split("|")]
        cells = [c for c in cells if c]
        out.append(
            cells[0] + (": " + ", ".join(cells[1:]) if len(cells) > 1 else "") if cells else ""
        )
    return "\n".join(out)
