"""Numbered options say what they do and how much it is, from the records (ADR-050)."""

from datetime import UTC, datetime, timedelta

from sentinel.history.cases import CaseRun, RunStatus
from sentinel.history.store import TaskRecord, TaskStatus
from sentinel.services.chat import _RUN_COMMANDS  # pyright: ignore[reportPrivateUsage]
from sentinel.services.options import Counts, case_minutes, explain


def test_size_comes_from_the_records() -> None:
    now = Counts(cases=8, approved=5, bugs=2, unchecked=1, case_minutes=1.4, steps={"TC-001": 6})
    assert explain("/runall", now)[1] == "8 cases, about 12 min"
    assert explain("/runcases", now)[1] == "5 cases, about 7 min"
    assert explain("/runcases TC-001, TC-002", now)[1] == "2 cases, about 3 min"
    assert explain("/recheck BUG-02", now)[1] == "1 bug"
    assert explain("/guideme tc-001", now)[1] == "6 steps"


def test_nothing_is_made_up() -> None:
    assert explain("/runall", Counts(cases=3))[1] == "3 cases"  # never run: no time
    assert explain("/findings", Counts())[1] == ""
    assert explain("Tenant", Counts()) == ("", "")


def test_a_live_site_is_not_said_to_be_clicked() -> None:
    assert "only look" in explain("/runall", Counts(cases=1, looks_only=True))[0]


def test_every_run_command_says_what_it_does() -> None:
    for verb in _RUN_COMMANDS - {"runfile"}:
        assert explain(f"/{verb}", Counts())[0], verb


def test_case_minutes_needs_three_runs() -> None:
    start = datetime(2026, 12, 1, tzinfo=UTC)
    tasks = {
        f"t{n}": TaskRecord(
            id=f"t{n}",
            instruction="",
            status=TaskStatus.DONE,
            summary="",
            plan="",
            created_at=start.isoformat(),
            updated_at=(start + timedelta(minutes=n)).isoformat(),
        )
        for n in (1, 2, 9)
    }
    runs = [
        CaseRun(
            id=t,
            batch="b",
            case_id="TC-001",
            task_id=t,
            status=RunStatus.PASSED,
            actual="",
            evidence_ids=[],
            created_at="",
        )
        for t in tasks
    ]
    assert case_minutes(runs, tasks) == 2
    assert case_minutes(runs[:2], tasks) == 0
