"""Action-level risk (ADR-024): clicks that delete, pay or send need a stronger permission."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest
from pydantic import BaseModel

from sentinel.adapters.browser.playwright_adapter import Element, PageState
from sentinel.evidence import EvidenceStore
from sentinel.policy import AuditLog, Decision, EnvClass, Permission, PolicyEngine
from sentinel.policy.risk import assess, assess_click, assess_url, is_generic_confirm
from sentinel.ports import HeadlessApprovalPort
from sentinel.runtime.cancellation import CancellationToken
from sentinel.storage.db import Database
from sentinel.tools import ToolContext, ToolOutput, ToolPipeline, ToolRegistry
from sentinel.tools.browser import browser_tools
from sentinel.tools.common import ScreenTracker
from sentinel.workspace.knowledge import KnowledgeStore

CTX = ToolContext(task_id="t1", cancel=CancellationToken())


@pytest.mark.parametrize(
    ("texts", "permission"),
    [
        (("Delete employee",), Permission.DELETE),
        (("", "btn-remove-item"), Permission.DELETE),
        (("Edit", "", "/users/7/delete"), Permission.DELETE),
        (("Close account",), Permission.DELETE),
        (("Pay now",), Permission.MODIFY),
        (("Place Order",), Permission.MODIFY),
        (("Checkout",), Permission.MODIFY),
        (("Send invitation",), Permission.MODIFY),
        (("Publish",), Permission.MODIFY),
    ],
)
def test_risky_words_raise_the_permission(texts: tuple[str, ...], permission: Permission) -> None:
    found = assess(*texts)
    assert found is not None and found[0] is permission


@pytest.mark.parametrize(
    "label",
    ["Save", "Search", "Login", "PIM", "Deleted items", "Payroll", "Sender name", "Add", ""],
)
def test_ordinary_clicks_stay_execute(label: str) -> None:
    assert assess(label) is None


class _Session:
    def __init__(self) -> None:
        self.clicked: list[str] = []
        self.last_state: PageState | None = PageState(
            url="https://hr.test/pim",
            title="PIM",
            elements=[
                Element(id="e1", tag="a", label="Employee List", href="/pim/list"),
                Element(id="e2", tag="button", label="Delete Selected"),
                Element(id="e3", tag="button", label="", hint="confirm-payment"),
            ],
        )
        self.current_url = "https://hr.test/pim"
        self.reopened = False

    def click(self, element: str) -> PageState:
        self.clicked.append(element)
        assert self.last_state is not None
        return self.last_state

    def screenshot(self) -> bytes:
        return b"png"

    risky_allowed = False

    def element_words(self, element_id: str) -> tuple[list[str], str]:
        return [], ""

    def confirm_text(self, element_id: str) -> str:
        return ""


def _aim(element: str, label: str) -> dict[str, object]:
    return {"element": element, "label": label, "why": "step 1 of the test"}


def _pipe(
    tmp_path: Path, env: EnvClass, approve: bool, grants: list[Permission]
) -> tuple[ToolPipeline, _Session, HeadlessApprovalPort, AuditLog]:
    db = Database(tmp_path / "p.db")
    session = _Session()
    specs = browser_tools(cast(Any, session), KnowledgeStore(db), ScreenTracker())
    approvals = HeadlessApprovalPort(grant=lambda _r: approve)
    audit = AuditLog(db)
    pipe = ToolPipeline(
        registry=ToolRegistry(specs),
        policy=PolicyEngine(grants),
        approvals=approvals,
        evidence=EvidenceStore(tmp_path / "ev", db),
        audit=audit,
        classify=lambda _t: env,
    )
    return pipe, session, approvals, audit


def test_unattended_run_on_staging_clicks_links_but_not_delete(tmp_path: Path) -> None:
    # /auto grants Execute on test sites and cannot ask anybody (ADR-018).
    pipe, session, approvals, audit = _pipe(tmp_path, EnvClass.STAGING, False, [Permission.EXECUTE])

    assert pipe.invoke("browser_click", _aim("e1", "Employee List"), CTX).ok
    denied = pipe.invoke("browser_click", _aim("e2", "Delete Selected"), CTX)
    assert denied.decision is Decision.DENY and "deletes data ('Delete')" in denied.text
    paid = pipe.invoke("browser_double_click", _aim("e3", "confirm-payment"), CTX)
    assert paid.decision is Decision.DENY and "moves money" in paid.text
    assert session.clicked == ["e1"]
    assert [r.permission for r in approvals.requests] == ["delete", "modify"]
    assert "this deletes data" in approvals.requests[0].reason
    assert [e["permission"] for e in audit.entries("t1")] == ["execute", "delete", "modify"]


def test_a_person_can_allow_a_risky_click_on_staging(tmp_path: Path) -> None:
    pipe, session, _approvals, _ = _pipe(tmp_path, EnvClass.STAGING, True, [Permission.EXECUTE])
    assert pipe.invoke("browser_click", _aim("e2", "Delete Selected"), CTX).ok
    assert session.clicked == ["e2"]


def test_production_never_allows_a_delete_click_even_with_grants(tmp_path: Path) -> None:
    grants = [Permission.EXECUTE, Permission.DELETE]
    pipe, session, _approvals, _ = _pipe(tmp_path, EnvClass.PRODUCTION, True, grants)
    obs = pipe.invoke("browser_click", _aim("e2", "Delete Selected"), CTX)
    assert obs.decision is Decision.DENY and session.clicked == []


class _NoArgs(BaseModel):
    pass


def test_a_tool_without_risk_uses_its_own_permission(tmp_path: Path) -> None:
    from sentinel.tools import ToolSpec

    db = Database(tmp_path / "p.db")
    spec = ToolSpec(
        "plain", "d", _NoArgs, Permission.EXECUTE, lambda _a: "https://x.test",
        lambda _a, _c: ToolOutput(observation="done"),
    )  # fmt: skip
    pipe = ToolPipeline(
        registry=ToolRegistry([spec]),
        policy=PolicyEngine([Permission.EXECUTE]),
        approvals=HeadlessApprovalPort(),
        evidence=EvidenceStore(tmp_path / "ev", db),
        audit=AuditLog(db),
        classify=lambda _t: EnvClass.STAGING,
    )
    assert pipe.invoke("plain", {}, CTX).ok


def test_generic_confirm_buttons_take_the_risk_of_their_dialog() -> None:
    dialog = "Delete employee John? This cannot be undone."
    assert is_generic_confirm("Yes") and is_generic_confirm("OK!")
    assert is_generic_confirm("Yes, I'm sure") and not is_generic_confirm("Cancel")
    found = assess_click("Yes", [], dialog)
    assert found is not None and found[0] is Permission.DELETE
    assert "confirmed in a dialog" in found[1]
    assert assess_click("Cancel", [], dialog) is None  # backing out is always fine
    assert assess_click("OK", [], "Your changes were saved.") is None


def test_hidden_characters_and_ids_do_not_hide_risky_words() -> None:
    assert assess("De\u200blete") is not None  # zero-width space
    assert assess("Re\u00admove") is not None  # soft hyphen
    assert assess("", "deleteUserBtn") is not None  # camelCase id
    assert assess("", "bi bi-trash") is not None  # icon class
    assert assess_click("Save", ["", "", "delete-user"]) is not None  # data-action


def test_opening_or_fetching_a_delete_link_is_a_delete(tmp_path: Path) -> None:
    assert assess_url("https://hr.test/users/7/delete") is not None
    assert assess_url("https://hr.test/api?action=remove&id=3") is not None
    assert assess_url("https://hr.test/deleted-items") is None
    assert assess_url("https://blog.test/post/1") is None  # viewing, not posting
    assert assess_url("https://shop.test/checkout") is None  # the page, not the payment
    pipe, _session, approvals, _ = _pipe(tmp_path, EnvClass.STAGING, False, [Permission.EXECUTE])
    obs = pipe.invoke("browser_open", {"url": "https://hr.test/users/7/delete"}, CTX)
    assert obs.decision is Decision.DENY and "in the address" in obs.text
    assert approvals.requests[-1].permission == "delete"
