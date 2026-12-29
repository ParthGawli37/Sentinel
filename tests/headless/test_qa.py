"""Headless counterparts of `sentinel qa ...` and `sentinel cases ...` (ADR-011)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx2
import pytest
from openpyxl import load_workbook

from sentinel.adapters.api.http import HttpAdapter
from sentinel.analysis.recheck import RecheckVerdict, compare, fragments, signals
from sentinel.core.errors import ConfigError, NotFoundError
from sentinel.history.cases import CaseStatus, Priority, Recheck, RunStatus
from sentinel.history.store import StepRecord
from sentinel.llm import FakeLLM, LLMClient
from sentinel.llm.fake import call
from sentinel.ports import (
    ApprovalDecision,
    ApprovalRequest,
    HeadlessApprovalPort,
    ProgressSink,
    RecordingProgressSink,
)
from sentinel.reporting import Verification
from sentinel.services import ProjectService, QAService, TaskService
from sentinel.tools import ScreenTracker, Toolkit, common_tools, finish_tool, http_get_tool
from sentinel.workspace import ProjectStore
from sentinel.workspace.knowledge import KnowledgeStore

SITE = "https://shop.test"


class _Site:
    """/cart is always broken; /flaky is broken once, then fine."""

    def __init__(self) -> None:
        self.flaky_calls = 0

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/cart":
            return httpx2.Response(500, text="Internal error: cart service down")
        if request.url.path == "/flaky":
            self.flaky_calls += 1
            if self.flaky_calls == 1:
                return httpx2.Response(500, text="Gateway hiccup 7731")
        return httpx2.Response(200, html="<h1>Shop</h1><a href=/cart>Cart</a>")


class _Yes:
    def request(self, request: ApprovalRequest) -> ApprovalDecision:
        return ApprovalDecision.ALLOW


def _qa(home: Path, llm: FakeLLM) -> QAService:
    http = HttpAdapter(httpx2.Client(transport=httpx2.MockTransport(_Site())))

    def factory(_sink: ProgressSink) -> LLMClient:
        return llm

    def tools(project: object) -> Toolkit:
        from sentinel.reporting.findings import FindingStore

        p = project  # a Project
        return Toolkit(
            [
                *common_tools(
                    ScreenTracker(),
                    KnowledgeStore(p.db),  # type: ignore[attr-defined]
                    FindingStore(p.db),  # type: ignore[attr-defined]
                ),
                http_get_tool(http),
                finish_tool(),
            ]
        )

    return QAService(home, TaskService(home, llm=factory, tools=tools))  # type: ignore[arg-type]


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    ProjectService(tmp_path).create("shop", url=SITE)
    return tmp_path


def _case(title: str, step: str, priority: str = "high") -> object:
    return call(
        "save_test_case",
        title=title,
        priority=priority,
        steps=[step],
        expected="Page loads with HTTP 200",
    )


def _execute(url: str, status: str, actual: str, finding: bool) -> list[object]:
    out: list[object] = [
        "plan",
        call("http_get", url=url),
        call("case_result", status=status, actual=actual, evidence_ids=[]),
    ]
    if finding:
        out.append(
            call(
                "record_finding",
                title=f"{url} fails",
                severity="high",
                description="Server error",
                expected="HTTP 200",
                actual=actual,
                evidence_ids=[],
            )
        )
    out.append(call("finish", summary=actual, passed=status == "passed"))
    return out


def test_design_approve_run_recheck_report(shop: Path) -> None:
    llm = FakeLLM(
        [  # type: ignore[list-item]
            "1. Look around\n2. Write cases",
            call("http_get", url=SITE + "/"),
            _case("Home page loads", f"Open {SITE}/"),
            _case("Cart opens", f"Open {SITE}/cart"),
            _case("Promo page opens", f"Open {SITE}/flaky", "low"),
            call("finish", summary="3 cases", passed=True),
            *_execute(SITE + "/", "passed", "Shop heading shown", False),
            *_execute(SITE + "/cart", "failed", 'Page says "cart service down"', True),
            *_execute(SITE + "/flaky", "failed", 'Shows "Gateway hiccup"', True),
        ]
    )
    qa = _qa(shop, llm)
    sink = RecordingProgressSink()

    design = qa.design("shop", "  ", approvals=HeadlessApprovalPort(), sink=sink)
    assert [c.id for c in design.cases] == ["TC-01", "TC-02", "TC-03"]
    assert all(c.status is CaseStatus.DRAFT and c.area == "the whole app" for c in design.cases)
    assert "save_test_case" in str(llm.requests[1])  # the design tool was offered

    with pytest.raises(NotFoundError, match="No approved test cases"):
        qa.run("shop", approvals=HeadlessApprovalPort(), sink=sink)
    with pytest.raises(ConfigError):
        qa.set_status("shop", [" "], CaseStatus.APPROVED)
    assert len(qa.set_status("shop", ["all"], CaseStatus.APPROVED)) == 3
    with pytest.raises(NotFoundError, match="TC-09"):
        qa.run("shop", approvals=HeadlessApprovalPort(), sink=sink, case_ids=["tc-09"])

    result = qa.run("shop", approvals=HeadlessApprovalPort(), sink=sink)
    status = {v.case.id: (v.run.status, v.run.recheck) for v in result.runs}
    assert status == {
        "TC-01": (RunStatus.PASSED, Recheck.NONE),
        "TC-02": (RunStatus.FAILED, Recheck.REPRODUCED),
        "TC-03": (RunStatus.FAILED, Recheck.NOT_REPRODUCED),
    }
    kinds = [e.kind for e in sink.events]
    assert kinds.count("qa.case") == 3 and kinds.count("qa.recheck") == 2
    assert "replay.step" in kinds

    # Only the reproduced failure's finding is verified; the flaky one stays unverified.
    project = ProjectStore(shop).open("shop")
    from sentinel.reporting.findings import FindingStore

    found = {f.title: f for f in FindingStore(project.db).list()}
    project.close()
    cart = found[f"{SITE}/cart fails"]
    assert cart.status is Verification.VERIFIED and "deterministic re-check" in cart.status_note
    assert found[f"{SITE}/flaky fails"].status is Verification.UNVERIFIED

    assert result.report and result.excel
    html = Path(result.report).read_text(encoding="utf-8")
    assert "TC-02" in html and "reproduced" in html and "50%" in html  # 1 of 2 decided
    wb = load_workbook(result.excel)
    assert wb.sheetnames == [
        "Cover", "Summary", "Modules", "Test Scenarios", "Test Cases", "Defects",
        "Modules and Pages", "General",
    ]  # fmt: skip
    cases_ws = wb["Test Cases"]
    assert wb["Test Scenarios"]["A5"].value == "TS-01"
    assert cases_ws["A5"].value == "TC-01" and cases_ws["B5"].value == "TS-01"
    assert cases_ws["E5"].value == "Home page loads"
    assert [cases_ws.cell(row=r, column=13).value for r in (5, 6)] == ["Pass", "Fail"]
    assert str(wb["Summary"]["C17"].value).startswith("=")  # live formula, not pasted
    assert wb["Defects"]["A5"].value == "BUG-01"
    assert not any(
        "{{" in str(c.value) for ws in wb.worksheets for row in ws.iter_rows() for c in row
    )

    assert qa.batches("shop") == [result.batch]
    again = qa.report("shop")
    assert Path(again[0]).exists() and Path(again[1]).exists()
    with pytest.raises(NotFoundError):
        qa.report("shop", "qa_missing")
    assert Path(qa.export_cases("shop")).exists()

    edited = qa.edit("shop", "TC-03", priority="medium", title="Promo page")
    assert edited.priority is Priority.MEDIUM and edited.title == "Promo page"
    assert qa.set_status("shop", ["TC-03"], CaseStatus.RETIRED)[0].status is CaseStatus.RETIRED
    assert [c.id for c in qa.cases("shop", CaseStatus.APPROVED)] == ["TC-01", "TC-02"]
    assert qa.case("shop", "TC-01").as_instruction().startswith("Execute test case TC-01")


def test_full_stops_without_approval_and_runs_with_it(shop: Path) -> None:
    designing = [
        "plan",
        _case("Home page loads", f"Open {SITE}/"),
        call("finish", summary="1 case", passed=True),
    ]
    llm = FakeLLM(designing)  # type: ignore[arg-type]
    design, run = _qa(shop, llm).full(
        "shop", "home", approvals=HeadlessApprovalPort(), sink=RecordingProgressSink()
    )
    assert run is None and design.cases[0].status is CaseStatus.DRAFT

    llm = FakeLLM([*designing, *_execute(SITE + "/", "passed", "ok", False)])  # type: ignore[list-item]
    sink = RecordingProgressSink()
    design, run = _qa(shop, llm).full("shop", "home", approvals=_Yes(), sink=sink)
    assert run is not None and run.runs[0].run.status is RunStatus.PASSED
    assert design.cases[0].id == "TC-02" and "qa.designed" in [e.kind for e in sink.events]

    # A case that ends without case_result uses the task's own pass/fail.
    llm = FakeLLM(["plan", call("finish", summary="looked fine", passed=True)])
    run = _qa(shop, llm).run(
        "shop", approvals=HeadlessApprovalPort(), sink=sink, case_ids=["TC-02"]
    )
    assert run.runs[0].run.status is RunStatus.PASSED and run.runs[0].run.actual == "looked fine"


def test_recheck_finding_from_an_ordinary_run(shop: Path) -> None:
    llm = FakeLLM(
        [
            "plan",
            call("http_get", url=SITE + "/cart"),
            call(
                "record_finding",
                title="Cart is broken",
                severity="high",
                description="500",
                expected="200",
                actual="Internal error: cart service down",
                evidence_ids=[],
            ),
            call("finish", summary="broken", passed=False),
        ]
    )
    qa = _qa(shop, llm)
    task = qa._tasks.run(  # type: ignore[attr-defined]
        "shop", "Check the cart", approvals=HeadlessApprovalPort(), sink=RecordingProgressSink()
    )
    project = ProjectStore(shop).open("shop")
    from sentinel.reporting.findings import FindingStore

    finding = FindingStore(project.db).list(task.task_id)[0]
    project.close()
    rep = qa.recheck_finding(
        "shop", finding.id, approvals=HeadlessApprovalPort(), sink=RecordingProgressSink()
    )
    assert rep.result.verdict is RecheckVerdict.REPRODUCED
    assert rep.finding.status is Verification.VERIFIED
    detail = qa._tasks.detail("shop", rep.replay_task)  # type: ignore[attr-defined]
    assert [s.tool for s in detail.steps] == ["http_get"]  # bookkeeping is not replayed
    assert detail.task.instruction.startswith("Re-check of")


def _step(tool: str, observation: str, seq: int = 1) -> StepRecord:
    return StepRecord(
        task_id="task_1",
        seq=seq,
        tool=tool,
        arguments=json.dumps({}),
        decision="allow",
        ok=True,
        observation=observation,
        evidence_ids=[],
        created_at="2026-12-15T00:00:00+00:00",
    )


def test_recheck_compare_rules() -> None:
    bad = _step("browser_open", "HTTP status: 404 /team.png | 200 /\nConsole errors: boom at :8765")
    same = _step("browser_open", "HTTP status: 404 /team.png\nConsole errors: boom at :9999")
    clean = _step("browser_open", "HTTP status: 200 /")
    assert signals([clean]) == set()
    assert compare([bad], [same], completed=True).verdict is RecheckVerdict.REPRODUCED
    gone = compare([bad], [clean], completed=True)
    assert gone.verdict is RecheckVerdict.NOT_REPRODUCED and "2 of 2" in gone.reason
    stuck = compare([bad], [], completed=False)
    assert stuck.verdict is RecheckVerdict.NOT_REPLAYABLE
    assert fragments("Shows “Wrong password” and 'Try again'") == [
        "Wrong password",
        "Try again",
    ]
    assert fragments("x") == [] and fragments("Total is 0") == ["Total is 0"]
    quoted = compare(
        [clean], [_step("browser_read", "Total is 0")], completed=True, actual="Total is 0"
    )
    assert quoted.verdict is RecheckVerdict.REPRODUCED
    nothing = compare([clean], [clean], completed=True)
    assert "Nothing the original run saw" in nothing.reason


def test_replay_of_unknown_task_and_chat_messages(shop: Path) -> None:
    qa = _qa(shop, FakeLLM([]))
    with pytest.raises(NotFoundError):
        qa._tasks.replay(  # type: ignore[attr-defined]
            "shop", "task_nope", approvals=HeadlessApprovalPort(), sink=RecordingProgressSink()
        )
    from sentinel.history.cases import CaseStore

    project = ProjectStore(shop).open("shop")
    store = CaseStore(project.db)
    store.add_message("s1", "user", "hi")
    store.add_message("s1", "assistant", "hello")
    store.add_message("s2", "user", "other")
    assert [m.text for m in store.messages("s1")] == ["hi", "hello"]
    with pytest.raises(NotFoundError):
        store.get("TC-99")
    project.close()


def test_run_grants_old_databases_and_failure_causes(shop: Path, tmp_path: Path) -> None:
    import sqlite3

    from sentinel.adapters.browser.playwright_adapter import is_browser_notice
    from sentinel.history.cases import CaseRun, TestCase
    from sentinel.policy import EnvClass, Permission
    from sentinel.services.chat import _qa_reply  # type: ignore[attr-defined]
    from sentinel.services.qa import CaseRunView, QaRunResult
    from sentinel.storage.db import Database

    qa = _qa(shop, FakeLLM([]))
    assert qa.run_grants("shop") == [Permission.EXECUTE]
    assert qa.run_grants("shop", [Permission.EXECUTE]) == [Permission.EXECUTE]
    ProjectService(shop).create("live", url="https://live.test", env=EnvClass.PRODUCTION)
    assert qa.run_grants("live") == []  # production stays look-only

    old = tmp_path / "old.db"
    with sqlite3.connect(old) as conn:
        conn.execute("CREATE TABLE test_cases (id TEXT PRIMARY KEY, title TEXT)")
    db = Database(old)
    assert any(r["name"] == "scenario" for r in db.query("PRAGMA table_info(test_cases)"))
    db.close()
    Database(old).close()  # opening again does not add it twice

    assert is_browser_notice("Permissions policy violation: unload is not allowed")
    assert not is_browser_notice("TypeError: x is undefined")

    case = TestCase(
        id="TC-01", seq=1, title="Pay", area="a", priority=Priority.HIGH, expected="ok",
        status=CaseStatus.APPROVED, created_at="t", updated_at="t",
    )  # fmt: skip

    def run(status: RunStatus, actual: str, recheck: Recheck) -> CaseRunView:
        return CaseRunView(
            case=case,
            run=CaseRun(
                id="r", batch="qa_1", case_id="TC-01", task_id="t", status=status,
                actual=actual, evidence_ids=[], recheck=recheck, created_at="t",
            ),
        )  # fmt: skip

    reply = _qa_reply(
        QaRunResult(
            batch="qa_1",
            runs=[
                run(RunStatus.FAILED, "Total shows $0", Recheck.REPRODUCED),
                run(RunStatus.FAILED, "", Recheck.NOT_REPRODUCED),
                run(RunStatus.BLOCKED, "Login page did not load", Recheck.NONE),
            ],
        )
    )
    assert "0 of 3 passed" in reply.text and "TC-01: Total shows $0" in reply.text
    assert "a real bug" in reply.text and "likely flaky" in reply.text
    assert "no details recorded" in reply.text and reply.options[0].command == "/findings"
