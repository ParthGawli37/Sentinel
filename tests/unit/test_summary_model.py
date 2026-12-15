"""Project summary: run outcomes, issue matching across runs, new/open/not seen."""

from sentinel.history.store import TaskRecord, TaskStatus
from sentinel.reporting.findings import Finding, Severity, Verification
from sentinel.reporting.summary import RunInput, build_summary


def _task(i: int, status: TaskStatus = TaskStatus.DONE) -> TaskRecord:
    t = f"2026-12-1{i}T09:00:00+00:00"
    return TaskRecord(
        id=f"t{i}", instruction="nightly", status=status, summary="", plan="",
        created_at=t, updated_at=t,
    )  # fmt: skip


def _f(
    fid: str, title: str, sev: Severity, status: Verification = Verification.UNVERIFIED
) -> Finding:
    return Finding(
        id=fid, task_id="", title=title, severity=sev, description="", expected="", actual="",
        url="http://x/login.html", evidence_ids=[], status=status, status_note="", created_at="",
    )  # fmt: skip


def test_summary_tracks_issues_over_runs() -> None:
    runs = [
        RunInput(
            task=_task(1), steps=10,
            findings=[_f("a", "Pricing page returns 404", Severity.HIGH),
                      _f("b", "Login says undefined", Severity.MEDIUM)],
            pages={"a": "http://x/pricing.html", "b": "http://x/login.html"},
        ),
        RunInput(
            task=_task(2), steps=8,
            findings=[_f("c", "Pricing page returns a 404", Severity.CRITICAL),
                      _f("d", "Rejected noise", Severity.LOW, Verification.REJECTED)],
            pages={"c": "http://x/pricing.html"},
        ),
        RunInput(task=_task(3), steps=5, findings=[], pages={}),
        RunInput(task=_task(4, TaskStatus.FAILED), steps=1, findings=[], pages={}),
        RunInput(
            task=_task(5), steps=7,
            findings=[_f("e", "Pricing page returns 404", Severity.HIGH, Verification.VERIFIED),
                      _f("f", "Search is broken", Severity.HIGH)],
            pages={"e": "http://x/pricing.html", "f": "http://x/products.html"},
        ),
    ]  # fmt: skip
    s = build_summary(project="p", generated_at="now", runs=list(reversed(runs)))
    assert [r.task_id for r in s.runs] == ["t1", "t2", "t3", "t4", "t5"]
    assert [r.outcome for r in s.runs] == ["issues", "issues", "passed", "incomplete", "issues"]
    assert s.outcome_counts == {"passed": 1, "issues": 3, "incomplete": 1}
    assert s.pass_rate == 0.25
    assert s.runs[1].findings == 1  # the rejected one is left out
    assert s.runs[0].height == 1.0 and s.runs[2].segments == []
    by_title = {i.title: i for i in s.issues}
    pricing = by_title["Pricing page returns 404"]
    assert pricing.runs == 3 and pricing.state == "open" and pricing.severity == "critical"
    assert pricing.verified and pricing.task_ids == ["t1", "t2", "t5"]
    assert by_title["Search is broken"].state == "new"
    assert by_title["Login says undefined"].state == "not seen"
    assert s.state_counts == {"new": 1, "open": 1, "not seen": 1}
    assert [i.state for i in s.issues] == ["new", "open", "not seen"]
    assert s.latest is not None and s.latest.task_id == "t5"


def test_empty_summary() -> None:
    s = build_summary(project="p", generated_at="now", runs=[])
    assert s.latest is None and s.pass_rate == 0.0 and s.issues == []
