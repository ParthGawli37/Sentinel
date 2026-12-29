"""Chart, timeline and screenshot data in the report come only from stored records."""

from sentinel.evidence.store import EvidenceItem
from sentinel.history.store import StepRecord, TaskRecord, TaskStatus
from sentinel.reporting.findings import Finding, Severity, Verification
from sentinel.reporting.model import (
    OUTCOME_COLORS,
    build_task_report,
    job_title,
    page_steps,
    step_outcome,
)
from sentinel.reporting.places import Places

T = "2026-12-15T00:00:00+00:00"


def _ev(eid: str, kind: str, note: str) -> EvidenceItem:
    return EvidenceItem(
        id=eid, task_id="t", kind=kind, media_type="image/png", sha256="0" * 64,
        size=1, tool="browser_open", note=note, created_at=T,
    )  # fmt: skip


def _step(seq: int, tool: str, ok: bool, ids: list[str], decision: str = "allow") -> StepRecord:
    return StepRecord(
        task_id="t", seq=seq, tool=tool, arguments="{}", decision=decision, ok=ok,
        observation="", evidence_ids=ids, created_at=T,
    )  # fmt: skip


def test_report_charts_and_shots() -> None:
    evidence = [
        _ev("ev_a", "screenshot", "opened: http://x/pricing.html"),
        _ev("ev_b", "screenshot", "finding: Pricing 404"),
    ]
    steps = [
        _step(1, "browser_open", False, ["ev_a"]),
        _step(2, "record_finding", True, ["ev_b"]),
        _step(3, "browser_click", False, [], decision="deny"),
    ]
    finding = Finding(
        id="fd_1", task_id="t", title="Pricing 404", severity=Severity.HIGH, description="d",
        expected="e", actual="a", url="http://x/login.html", evidence_ids=["ev_b", "ev_a"],
        status=Verification.UNVERIFIED, status_note="", created_at=T,
    )  # fmt: skip
    task = TaskRecord.model_validate(
        {
            "id": "t",
            "instruction": "i",
            "status": TaskStatus.DONE,
            "summary": "",
            "plan": "",
            "created_at": T,
            "updated_at": T,
        }
    )
    r = build_task_report(
        project="p", generated_at=T, task=task, steps=steps, findings=[finding], evidence=evidence
    )
    assert [(b.label, b.value) for b in r.severity_bars][1] == ("high", 1)
    assert {b.label: b.value for b in r.outcome_bars} == {"ok": 1, "problem": 1, "denied": 1}
    assert round(sum(b.share for b in r.outcome_bars), 6) == 1
    assert r.tool_bars[0].share == 1
    assert [s.step for s in r.shots] == [1, 2]
    assert r.step_shot[1].id == "ev_a"
    assert [e.id for e in r.finding_shots(finding)] == ["ev_a", "ev_b"]  # cited page first
    assert r.finding_page(finding) == "http://x/pricing.html"
    assert r.verdict_tone == "bad"
    assert [step_outcome(s) for s in steps] == ["problem", "ok", "denied"]
    assert set(OUTCOME_COLORS) == {"ok", "problem", "denied"}


def _job(instruction: str = "i", status: TaskStatus = TaskStatus.DONE) -> TaskRecord:
    return TaskRecord(
        id="t", instruction=instruction, status=status, summary="stopped by a person (Esc)",
        plan="", created_at=T, updated_at=T,
    )  # fmt: skip


def test_steps_are_grouped_by_module_and_page() -> None:
    """28 Dec: a job's report was one grid of pictures; test cases had sections already."""
    base = "https://shop.example/app"
    evidence = [
        _ev("a", "screenshot", f"opened: {base}/dashboard"),
        _ev("b", "screenshot", f"clicked e4: {base}/expenses/reports?tab=tds"),
        _ev("c", "screenshot", f"scrolled: {base}/expenses/reports"),
        _ev("d", "screenshot", f"clicked e9: {base}/bank-cash/taxes"),
        _ev("e", "screenshot", f"opened: {base}/expenses/reports"),
    ]
    steps = [
        _step(1, "remember", True, []),  # before any page: counts to the first one
        _step(2, "browser_open", True, ["a"]),
        _step(3, "browser_click", True, ["b"]),
        _step(4, "browser_read", True, []),  # shows no page of its own: still there
        _step(5, "browser_scroll", False, ["c"]),
        _step(6, "browser_click", True, ["d"]),
        _step(7, "browser_open", True, ["e"]),
    ]
    finding = Finding(
        id="fd_1", task_id="t", title="No total", severity=Severity.HIGH, description="d",
        expected="e", actual="a", url="", evidence_ids=["c"],
        status=Verification.UNVERIFIED, status_note="", created_at=T,
    )  # fmt: skip
    modules = page_steps(steps, [finding], evidence, Places([]))
    assert [(m.name, [(p.place.name, p.said) for p in m.pages]) for m in modules] == [
        ("Dashboard", [("Dashboard", "2 steps")]),
        ("Expenses", [("Reports", "4 steps, 1 with a problem, 1 bug")]),
        ("Bank Cash", [("Taxes", "1 step")]),
    ]
    assert modules[1].pages[0].steps[0].shot is evidence[1]


def test_the_title_of_a_job_is_short() -> None:
    long = "Check the TDS changes. " + "Once the TDS is claimed, select the entries. " * 20
    assert job_title(long).startswith("Check the TDS changes.") and len(job_title(long)) <= 110
    part = (
        "This is part 1 of 3 of a plan.\nDo this part now, and only this part: Open Taxes\n\nMore"
    )
    assert job_title(part) == "Open Taxes"
    added = 'check bills\n\nThe person\'s own words were: "check bills". Those words are the limit'
    assert job_title(added) == "check bills"
    numbered = "Check that the tab lists all. 2. " + "Then the rates " * 20
    assert job_title(numbered) == "Check that the tab lists all."
    assert job_title("word " * 60).endswith(" ...") and job_title("") == "Job"
