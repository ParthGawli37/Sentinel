"""Chart, timeline and screenshot data in the report come only from stored records."""

from sentinel.evidence.store import EvidenceItem
from sentinel.history.store import StepRecord, TaskRecord, TaskStatus
from sentinel.reporting.findings import Finding, Severity, Verification
from sentinel.reporting.model import OUTCOME_COLORS, build_task_report, step_outcome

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
