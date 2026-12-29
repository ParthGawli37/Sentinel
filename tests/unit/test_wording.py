"""Plain words on screen (ADR-026): wording table, outcomes, clean-up of model text,
element names and locators, approval text."""

from __future__ import annotations

import io
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

from rich.console import Console

from sentinel.adapters.browser.playwright_adapter import Element
from sentinel.core.plain import clean_text
from sentinel.interfaces.cli.ports import DETAILS, ConsoleProgressSink, approval_parts
from sentinel.policy.engine import Permission
from sentinel.ports import ApprovalRequest, ProgressEvent
from sentinel.tools.browser import _with_words, element_locator, element_name  # pyright: ignore[reportPrivateUsage]
from sentinel.tools.contract import ToolOutput, ToolSpec
from sentinel.tools.wording import effect, outcome, plain_call


def test_plain_call_fills_the_table_and_falls_back() -> None:
    assert plain_call("browser_open", {"url": "https://x.test/a"}) == "Open https://x.test/a"
    assert plain_call("record_finding", {"title": "Cart 500"}) == "Problem found: Cart 500"
    assert plain_call("browser_click", {}) == "Click"  # missing value: drop the slot
    assert plain_call("brand_new_tool", {}) == "Brand new tool"
    long = plain_call("remember", {"text": "x" * 200})
    assert len(long) < 120 and long.endswith("...")


def test_outcomes() -> None:
    assert outcome(True, "allow", "Done: clicked") == "done"
    deny = outcome(False, "deny", "", permission="delete", why="deletes data ('Delete')")
    assert deny == "skipped: it deletes data ('Delete'), and this run may not do that"
    assert outcome(False, "deny", "", permission="read") == (
        "skipped: that site is not one of this project's sites"
    )
    assert outcome(False, "deny", "", permission="write") == (
        "skipped: it would save something, and this run may not do that"
    )
    page = (
        "Done: clicked\nNow on page: 'A' at /a\nHTTP status: 200\n"
        "Console errors: boom\nEvidence: ev_1"
    )
    assert outcome(False, "allow", page) == "page shows problems: Console errors: boom"
    bad = "Done: opened\nNow on page: 'A' at /a\nHTTP status: 503"
    assert outcome(False, "allow", bad) == "page shows problems: HTTP status: 503"
    assert outcome(False, "allow", "Done: x\nHTTP status: 200") == "page shows problems"
    assert outcome(False, "allow", "Error: TimeoutError: slow") == "failed: TimeoutError: slow"
    assert outcome(False, "allow", "") == "failed"
    assert effect("execute") == "it acts on the site"
    assert effect("modify", "this click pays ('Pay')") == "it pays ('Pay')"


def test_clean_text_removes_machinery_and_keeps_what_people_type() -> None:
    text = (
        'I used browser_click on element e26 at https://x.test/app?id=1 and saw "Server '
        'error". Evidence: ev_0007376d4492, ev_8e323bf7b664.\n'
        '{"tool": "browser_click", "args": {"element": "e3"}}\n'
        "Re-check fd_12ab with /recheck fd_12ab. TC-03 failed in task_abc123 (ev_1234567890ab).\n"
        '```json\n{"x": 1}\n```'
    )
    out = clean_text(text)
    assert "browser_click" not in out and "e26" not in out and "ev_" not in out
    assert "{" not in out and "```" not in out
    assert "click on the element at https://x.test/app?id=1" in out
    assert 'saw "Server error".' in out
    assert "fd_12ab" in out and "TC-03" in out and "task_abc123" in out
    assert clean_text("") == ""


def _el(**kw: Any) -> Element:
    return Element(**{"id": "e26", "tag": "a", **kw})


def test_element_names_and_locators() -> None:
    link = _el(label="Roles & Permissions", href="/app/roles?x=1", hint="nav-roles")
    assert element_name(link) == 'link "Roles & Permissions"'
    assert element_locator(link) == "#nav-roles"
    assert element_locator(_el(label="Help", href="/help?x=1")) == "/help"
    assert element_locator(_el(tag="div", label="x")) == ""
    assert (
        element_name(_el(tag="input", type="checkbox", label="Remember")) == 'checkbox "Remember"'
    )
    assert element_name(_el(tag="input", type="email", label="Email")) == 'field "Email"'
    assert element_name(_el(tag="select", label="Country")) == 'dropdown "Country"'
    assert element_name(_el(tag="div", type="tab", label="Billing")) == 'tab "Billing"'
    assert element_name(_el(tag="div", label="")) == '"e26"'


def test_browser_steps_are_described_by_label_and_locator() -> None:
    link = _el(label="Roles & Permissions", href="/app/roles", hint="nav-roles")
    field = _el(id="e3", tag="input", type="text", label="Name")
    state = SimpleNamespace(element=lambda i: {"e26": link, "e3": field}.get(i))
    session = SimpleNamespace(last_state=state, current_url="https://t.test/app/admin?tab=1")

    def spec(name: str) -> ToolSpec:
        base = ToolSpec(name, "", object, Permission.EXECUTE, str, lambda _a, _c: ToolOutput(""))  # type: ignore[arg-type]
        described = _with_words(base, cast(Any, session))
        assert described.describe is not None
        return described

    def words(name: str, **args: Any) -> tuple[str, str]:
        d = spec(name).describe
        assert d is not None
        return d(SimpleNamespace(**args))

    assert words("browser_click", element="e26") == (
        'Click link "Roles & Permissions"',
        '/app/admin?tab=1 · link "Roles & Permissions" (#nav-roles)',
    )
    assert words("browser_click", element="e99")[0] == "Click an element"
    assert words("browser_type", element="e3", text="QA  user " + "y" * 60)[0].startswith(
        'Type "QA user yyy'
    )
    assert (
        words("browser_select", element="e3", option="India")[0] == 'Pick "India" in field "Name"'
    )
    assert words("browser_open", url="https://t.test/a/b") == ("Open /a/b", "https://t.test/a/b")
    assert words("browser_login", submit_element="")[0] == "Log in with the saved test account"
    assert words("browser_press", key="Enter") == ("Press Enter", "/app/admin?tab=1")
    plain = ToolSpec("finish", "", object, Permission.READ, str, lambda _a, _c: ToolOutput(""))  # type: ignore[arg-type]
    assert _with_words(plain, cast(Any, session)).describe is None


def test_approval_text_says_the_effect_and_where() -> None:
    req = ApprovalRequest(
        action="browser_click",
        target="https://t.test/inv",
        permission="delete",
        reason="delete on a staging target: this deletes data ('Delete')",
        plain='Click button "Delete invoice"',
        effect="it deletes data ('Delete')",
        where='/inv · button "Delete invoice" (#del)',
    )
    text, facts = approval_parts(req)
    assert 'Sentinel wants to click button "Delete invoice" on your test site.' in text
    assert facts == [
        ("What it does", "Deletes data ('Delete')"),
        ("Where", '/inv · button "Delete invoice" (#del)'),
    ]
    DETAILS.set()
    try:
        assert "browser_click" in approval_parts(req)[1][-1][1]
    finally:
        DETAILS.clear()
    bare, where = approval_parts(
        ApprovalRequest(action="http_get", target="https://o.test", permission="read")
    )
    assert "Sentinel wants to http get." in bare and where == [("Where", "https://o.test")]


def test_a_step_is_one_plain_line_with_where() -> None:
    out = io.StringIO()
    sink = ConsoleProgressSink(Console(file=out, width=200))
    now = datetime.now(UTC)
    sink.publish(
        ProgressEvent(
            kind="step.started",
            message="browser_click",
            data={
                "arguments": {"element": "e26"},
                "plain": 'Click link "Roles"',
                "where": '/app · link "Roles" (#nav-roles)',
            },
            at=now,
        )
    )
    sink.publish(
        ProgressEvent(
            kind="step.finished",
            message="Done: clicked e26",
            data={"ok": True, "outcome": "done", "evidence": ["ev_1234567890ab"]},
            at=now,
        )
    )
    text = out.getvalue()
    assert '√ Click link "Roles"' in text and "#nav-roles" in text and text.count("\n") == 1
    assert "browser_click" not in text and "e26" not in text and "ev_" not in text
    DETAILS.set()
    try:
        sink.publish(ProgressEvent(kind="step.finished", message="Done: clicked e26",
                                   data={"ok": True, "outcome": "done",
                                         "evidence": ["ev_1234567890ab"]}, at=now))  # fmt: skip
    finally:
        DETAILS.clear()
    assert "ev_1234567890ab" in out.getvalue()
