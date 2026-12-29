"""ADR-024 bypass tests on a real browser: misleading labels, generic confirmations,
missing metadata and elements that change after the model looked at them."""

from __future__ import annotations

import functools
import threading
from collections.abc import Iterator
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from sentinel.adapters.browser import BrowserSession
from sentinel.evidence import EvidenceStore
from sentinel.policy import AuditLog, Decision, EnvClass, Permission, PolicyEngine
from sentinel.ports import HeadlessApprovalPort
from sentinel.runtime.cancellation import CancellationToken
from sentinel.storage.db import Database
from sentinel.tools import ToolContext, ToolPipeline, ToolRegistry
from sentinel.tools.browser import browser_tools
from sentinel.tools.common import ScreenTracker
from sentinel.workspace.knowledge import KnowledgeStore

PAGE = """<!DOCTYPE html><html><head><title>Records</title></head><body>
<a href="#list" aria-label="Employee list">List</a>
<button aria-label="Edit record" onclick="out.textContent='edited'">E</button>
<button class="btn icon" onclick="out.textContent='DELETED-icon'">
  <i class="bi bi-trash"></i></button>
<button data-action="delete-user" onclick="out.textContent='DELETED-save'">Save</button>
<button id="relabel" onclick="out.textContent='DELETED-relabel'">Edit</button>
<button onclick="out.textContent='DELETED-zw'">De&#8203;lete</button>
<button aria-label="Tidy"
  onclick="if (confirm('Delete this record?')) out.textContent='DELETED-confirm'">T</button>
<button aria-label="Ask"
  onclick="out.textContent = confirm('Save changes?') ? 'saved' : 'kept'">A</button>
<select aria-label="Bulk actions"><option>Choose</option><option>Export selected</option>
  <option>Delete selected</option></select>
<div role="dialog" aria-label="Confirm removal">
  <p>Delete employee John Smith? This cannot be undone.</p>
  <button onclick="out.textContent='DELETED-modal'">Yes</button>
  <button onclick="out.textContent='cancelled'">Cancel</button>
</div>
<div onclick="out.textContent='DELETED-bare'" role="button" style="width:20px;height:20px"></div>
<p id="out">idle</p>
</body></html>"""

CTX = ToolContext(task_id="t1", cancel=CancellationToken())


@pytest.fixture
def page_url(tmp_path: Path) -> Iterator[str]:
    (tmp_path / "records.html").write_text(PAGE, encoding="utf-8")
    handler = functools.partial(SimpleHTTPRequestHandler, directory=str(tmp_path))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/records.html"
    server.shutdown()


def _pipe(
    tmp_path: Path, session: BrowserSession, approve: bool
) -> tuple[ToolPipeline, HeadlessApprovalPort]:
    db = Database(tmp_path / "p.db")
    approvals = HeadlessApprovalPort(grant=lambda _r: approve)
    pipe = ToolPipeline(
        registry=ToolRegistry(browser_tools(session, KnowledgeStore(db), ScreenTracker())),
        policy=PolicyEngine([Permission.EXECUTE]),  # what an unattended run on staging has
        approvals=approvals,
        evidence=EvidenceStore(tmp_path / "ev", db),
        audit=AuditLog(db),
        classify=lambda _t: EnvClass.STAGING,
    )
    return pipe, approvals


def _find(session: BrowserSession, pick: str) -> str:
    state = session.last_state
    assert state is not None
    return next(e.id for e in state.elements if pick in e.describe() or e.describe() == pick)


def _aim(session: BrowserSession, element: str) -> dict[str, object]:
    """What the model gives: the element, its words as listed and the reason."""
    el = session.last_state.element(element) if session.last_state else None
    assert el is not None
    return {"element": element, "label": el.label or "unnamed", "why": "step 1 of the test"}


def _out(session: BrowserSession) -> str:
    return session.read().text.rsplit(" ", 1)[-1]


@pytest.mark.parametrize(
    "pick",
    [
        "'Save'",  # misleading label, data-action says delete
        "'trash icon",  # icon-only: named by the trash icon's class
        "De",  # zero-width character inside "Delete"
        "'Yes'",  # generic button in a dialog that asks to delete
    ],
)
def test_risky_clicks_cannot_hide(
    session: BrowserSession, page_url: str, tmp_path: Path, pick: str
) -> None:
    pipe, approvals = _pipe(tmp_path, session, approve=False)
    pipe.invoke("browser_open", {"url": page_url}, CTX)
    obs = pipe.invoke("browser_click", _aim(session, _find(session, pick)), CTX)
    assert obs.decision is Decision.DENY, obs.text
    assert approvals.requests[-1].permission == "delete"
    assert "DELETED" not in _out(session)


def test_ordinary_clicks_and_cancel_still_work(
    session: BrowserSession, page_url: str, tmp_path: Path
) -> None:
    pipe, approvals = _pipe(tmp_path, session, approve=False)
    pipe.invoke("browser_open", {"url": page_url}, CTX)
    assert pipe.invoke("browser_click", _aim(session, _find(session, "'Edit record'")), CTX).ok
    assert _out(session) == "edited"
    assert pipe.invoke("browser_click", _aim(session, _find(session, "'Cancel'")), CTX).ok
    assert _out(session) == "cancelled"
    assert approvals.requests == []


def test_a_button_relabelled_after_the_model_looked_is_judged_as_it_is_now(
    session: BrowserSession, page_url: str, tmp_path: Path
) -> None:
    pipe, _ = _pipe(tmp_path, session, approve=False)
    pipe.invoke("browser_open", {"url": page_url}, CTX)
    target = _find(session, "#relabel")
    page = session._page  # pyright: ignore[reportPrivateUsage]
    assert page is not None
    page.evaluate("document.getElementById('relabel').textContent = 'Delete'")
    obs = pipe.invoke("browser_click", _aim(session, target), CTX)
    assert obs.decision is Decision.DENY and "DELETED" not in _out(session)


def test_a_delete_confirm_behind_an_innocent_button_is_dismissed(
    session: BrowserSession, page_url: str, tmp_path: Path
) -> None:
    pipe, _ = _pipe(tmp_path, session, approve=False)
    pipe.invoke("browser_open", {"url": page_url}, CTX)
    obs = pipe.invoke("browser_click", _aim(session, _find(session, "'Tidy'")), CTX)
    assert obs.ok and "dismissed: it deletes data" in obs.text
    assert _out(session) == "idle"
    # an ordinary confirm is still answered as the model chose (accept by default)
    pipe.invoke("browser_click", _aim(session, _find(session, "'Ask'")), CTX)
    assert _out(session) == "saved"


def test_picking_delete_in_an_actions_dropdown_is_a_delete(
    session: BrowserSession, page_url: str, tmp_path: Path
) -> None:
    pipe, _ = _pipe(tmp_path, session, approve=False)
    pipe.invoke("browser_open", {"url": page_url}, CTX)
    bulk = _find(session, "'Bulk actions'")
    ok = pipe.invoke("browser_select", {**_aim(session, bulk), "option": "Export selected"}, CTX)
    assert ok.decision is Decision.ALLOW
    no = pipe.invoke("browser_select", {**_aim(session, bulk), "option": "Delete selected"}, CTX)
    assert no.decision is Decision.DENY


def test_once_a_person_allows_it_the_delete_and_its_confirm_go_through(
    session: BrowserSession, page_url: str, tmp_path: Path
) -> None:
    pipe, approvals = _pipe(tmp_path, session, approve=True)
    pipe.invoke("browser_open", {"url": page_url}, CTX)
    obs = pipe.invoke("browser_click", _aim(session, _find(session, "'Save'")), CTX)
    assert obs.ok and _out(session) == "DELETED-save"
    assert approvals.requests[-1].permission == "delete"


def test_known_limit_an_element_with_no_words_at_all(
    session: BrowserSession, page_url: str, tmp_path: Path
) -> None:
    """No label, id, class, icon, link or confirm: nothing tells it apart. Tracked as a
    follow-up in docs/plan-review-fixes.md (F3); kept here so the limit stays visible."""
    pipe, _ = _pipe(tmp_path, session, approve=False)
    pipe.invoke("browser_open", {"url": page_url}, CTX)
    bare = next(
        e.id
        for e in (session.last_state.elements if session.last_state else [])
        if e.tag == "div" and not e.label
    )
    assert pipe.invoke("browser_click", _aim(session, bare), CTX).decision is Decision.ALLOW


CONFIRM_PAGE = """<!DOCTYPE html><html><head><title>History</title></head><body>
<button id="clear" aria-label="Clear history"
  onclick="out.textContent = confirm('Delete all history?') ? 'DELETED-history' : 'kept'">
  C</button>
<p id="out">idle</p></body></html>"""


def test_a_dismissed_browser_confirm_makes_the_next_click_ask_a_person(
    session: BrowserSession, page_url: str, tmp_path: Path
) -> None:
    """ADR-028: the first click meets "Delete all history?" and it is dismissed; clicking
    the same button again goes to a person, and once allowed the confirm is accepted."""
    url = page_url.replace("records.html", "history.html")
    (tmp_path / "history.html").write_text(CONFIRM_PAGE, encoding="utf-8")
    pipe, approvals = _pipe(tmp_path, session, approve=False)
    pipe.invoke("browser_open", {"url": url}, CTX)
    first = pipe.invoke("browser_click", _aim(session, _find(session, "'Clear history'")), CTX)
    assert first.ok and "Click the same button again" in first.text
    assert approvals.requests == [] and _out(session) == "kept"
    again = pipe.invoke("browser_click", _aim(session, _find(session, "'Clear history'")), CTX)
    assert again.decision is Decision.DENY and approvals.requests[-1].permission == "delete"

    allowed, _ = _pipe(tmp_path, session, approve=True)
    obs = allowed.invoke("browser_click", _aim(session, _find(session, "'Clear history'")), CTX)
    assert obs.ok and _out(session) == "DELETED-history"


def test_nothing_is_touched_without_a_reason_and_the_right_name(
    session: BrowserSession, page_url: str, tmp_path: Path
) -> None:
    """ADR-049: a click says which element it means, by its words, and why."""
    pipe, approvals = _pipe(tmp_path, session, approve=True)
    pipe.invoke("browser_open", {"url": page_url}, CTX)
    edit = _find(session, "'Edit record'")
    for bad in ({}, {"label": "Edit record"}, {"why": "step 2"}, {"label": " ", "why": "step 2"}):
        obs = pipe.invoke("browser_click", {"element": edit, **bad}, CTX)
        assert not obs.ok and "say in `" in obs.text
    assert not pipe.invoke("browser_press", {"key": "Enter"}, CTX).ok
    wrong = pipe.invoke("browser_click", {**_aim(session, edit), "label": "Employee list"}, CTX)
    assert not wrong.ok and "is 'Edit record', not 'Employee list'" in wrong.text
    assert _out(session) == "idle" and approvals.requests == []

    obs = pipe.invoke("browser_click", _aim(session, _find(session, "'Edit record'")), CTX)
    assert obs.ok and obs.where.endswith("Why: step 1 of the test")
    assert _out(session) == "edited"


def test_a_button_that_changed_since_the_model_looked_is_read_again(
    session: BrowserSession, page_url: str, tmp_path: Path
) -> None:
    pipe, _ = _pipe(tmp_path, session, approve=True)
    pipe.invoke("browser_open", {"url": page_url}, CTX)
    aim = _aim(session, _find(session, "#relabel"))
    page = session._page  # pyright: ignore[reportPrivateUsage]
    assert page is not None
    page.evaluate("document.getElementById('relabel').textContent = 'Archive'")
    obs = pipe.invoke("browser_click", aim, CTX)
    assert not obs.ok and "has changed since you looked" in obs.text
    assert _out(session) == "idle"
