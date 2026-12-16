"""Headless counterpart of `sentinel auto` and `/auto` (ADR-018): hands-off QA."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest

from sentinel.core.errors import ConfigError, ProviderError
from sentinel.history.auto import JobStatus, StageStatus
from sentinel.history.cases import CaseRun, CaseStatus, Priority, RunStatus, TestCase
from sentinel.history.store import TaskStatus
from sentinel.ports import RecordingProgressSink
from sentinel.runtime.cancellation import CancellationToken
from sentinel.services import ProjectService
from sentinel.services.auto import AutoService, split_features, summary
from sentinel.services.qa import CaseRunView, DesignResult, QaRunResult
from sentinel.services.tasks import TaskResult
from sentinel.workspace import ProjectStore
from sentinel.workspace.knowledge import KnowledgeStore, Workflow

NOW = "2026-12-16T10:00:00+00:00"


def _tc(cid: str, area: str) -> TestCase:
    return TestCase(
        id=cid, seq=int(cid[3:]), title=f"{area} case", area=area, priority=Priority.HIGH,
        expected="ok", status=CaseStatus.DRAFT, created_at=NOW, updated_at=NOW,
    )  # fmt: skip


class _Tasks:
    """Learning runs: each one documents the module it was asked about."""

    def __init__(self, home: Path) -> None:
        self.home = home
        self.learned: list[str] = []

    def run(self, project_name: str, instruction: str, **_: Any) -> TaskResult:
        feature = instruction.split(": ", 1)[1].split(".\n", 1)[0]
        self.learned.append(feature)
        project = ProjectStore(self.home).open(project_name)
        KnowledgeStore(project.db).save_workflow(Workflow(module=feature, url="", purpose="x"))
        project.close()
        return TaskResult(task_id="t", status=TaskStatus.DONE, summary="ok", passed=True, steps=3)


class _Qa:
    """Scripted QA stages. ``fail`` maps a stage name to errors to raise first."""

    def __init__(self, fail: dict[str, list[Exception]] | None = None) -> None:
        self.fail = fail or {}
        self.cases: dict[str, TestCase] = {}
        self.runs = 0
        self.outcomes: list[dict[str, RunStatus]] = []  # per run call, by case ID
        self.cancel_after_runs = 0
        self.cancel: CancellationToken | None = None
        self.exports: list[str] = []

    def _maybe_fail(self, stage: str) -> None:
        errors = self.fail.get(stage, [])
        if errors:
            raise errors.pop(0)

    def run_grants(self, project_name: str, grants: Any = ()) -> list[Any]:
        return list(grants)

    def design(self, project_name: str, area: str, **_: Any) -> DesignResult:
        self._maybe_fail(f"design:{area}")
        new = [_tc(f"TC-{len(self.cases) + i:02d}", area) for i in (1, 2)]
        self.cases.update({c.id: c for c in new})
        return DesignResult(task_id="d", status=TaskStatus.DONE, cases=new, plan="2 cases")

    def set_status(self, project_name: str, ids: list[str], status: CaseStatus) -> list[Any]:
        for i in ids:
            self.cases[i] = self.cases[i].model_copy(update={"status": status})
        return []

    def run(self, project_name: str, *, case_ids: list[str], **kw: Any) -> QaRunResult:
        self._maybe_fail("run")
        self.runs += 1
        script = self.outcomes.pop(0) if self.outcomes else {}
        views = [
            CaseRunView(
                case=self.cases[i],
                run=CaseRun(
                    id=f"r{self.runs}{i}",
                    batch=f"qa_{self.runs}",
                    case_id=i,
                    task_id="t",
                    status=script.get(i, RunStatus.PASSED),
                    actual="",
                    evidence_ids=[],
                    created_at=NOW,
                ),
            )
            for i in case_ids
        ]
        if self.cancel and self.runs >= self.cancel_after_runs:
            self.cancel.cancel("stopped in test")
        return QaRunResult(
            batch=f"qa_{self.runs}", runs=views, report=f"r{self.runs}.html", excel="r.xlsx"
        )

    def export_cases(self, project_name: str, fmt: str = "excel") -> str:
        self.exports.append(fmt)
        return f"cases.{'xlsx' if fmt == 'excel' else 'docx'}"


@pytest.fixture
def shop(tmp_path: Path) -> Path:
    ProjectService(tmp_path).create("shop", url="https://shop.test")
    project = ProjectStore(tmp_path).open("shop")
    KnowledgeStore(project.db).save_workflow(Workflow(module="Login", url="", purpose="sign in"))
    project.close()
    return tmp_path


def _auto(home: Path, qa: _Qa, tasks: _Tasks | None = None) -> AutoService:
    return AutoService(
        home, cast(Any, tasks or _Tasks(home)), cast(Any, qa), wait_seconds=0, minute=0
    )


def test_split_features() -> None:
    assert split_features("login, PIM and leave.") == ["login", "PIM", "leave"]
    assert split_features("Login, login ,") == ["Login"]


def test_every_feature_learned_designed_run_and_saved(shop: Path) -> None:
    qa, tasks = _Qa(), _Tasks(shop)
    qa.outcomes = [{"TC-02": RunStatus.FAILED}, {}]
    sink = RecordingProgressSink()
    job = _auto(shop, qa, tasks).start("shop", "login, PIM", sink=sink)

    assert job.status is JobStatus.DONE
    assert tasks.learned == ["PIM"]  # login was already documented
    assert job.stage("login", "learn").status is StageStatus.SKIPPED
    assert all(s.status is StageStatus.DONE for s in job.stages if s.stage != "learn")
    assert job.stage("login", "run").failed == 1 and job.stage("PIM", "run").passed == 2
    assert qa.exports == ["excel", "word", "excel", "word"]
    assert all(c.status is CaseStatus.APPROVED for c in qa.cases.values())
    text = summary(job)
    assert "- login: 1 passed, 1 failed" in text and "- PIM: 2 passed, 0 failed" in text
    assert "  cases.docx" in text and "  r1.html" in text
    kinds = [e.kind for e in sink.events]
    assert kinds.count("auto.stage") == 8 and kinds[-1] == "auto.finished"
    # Saved after every stage: what is stored is what was returned.
    assert _auto(shop, qa).latest("shop") == job


def test_failed_stage_is_retried_then_blocked_and_the_job_moves_on(shop: Path) -> None:
    trouble = ProviderError("model timed out")
    qa = _Qa({"design:login": [trouble, trouble], "design:cart": [trouble] * 3})
    job = _auto(shop, qa).start("shop", "login, cart, orders", sink=RecordingProgressSink())

    assert job.status is JobStatus.DONE
    assert job.stage("login", "design").tries == 3
    assert job.stage("login", "run").status is StageStatus.DONE
    cart = job.stage("cart", "design")
    assert cart.status is StageStatus.BLOCKED and cart.note == "model timed out"
    assert job.stage("cart", "run").status is StageStatus.PENDING  # needs design
    assert job.stage("orders", "save").status is StageStatus.DONE
    assert "- cart: blocked at design" in summary(job)


def test_nothing_can_go_on_then_resume(shop: Path) -> None:
    qa = _Qa({"run": [ConfigError("No API key for nim")]})
    auto = _auto(shop, qa)
    job = auto.start("shop", "login", sink=RecordingProgressSink())
    assert job.status is JobStatus.FAILED and "No API key" in job.reason
    assert job.stage("login", "design").status is StageStatus.DONE

    resumed = auto.resume("shop", sink=RecordingProgressSink())
    assert resumed.id == job.id and resumed.status is JobStatus.DONE
    assert qa.runs == 1  # design was not repeated
    with pytest.raises(Exception, match="No stopped autonomous job"):
        auto.resume("shop", sink=RecordingProgressSink())


def test_stop_and_resume_where_it_was(shop: Path) -> None:
    qa = _Qa()
    cancel = CancellationToken()
    qa.cancel, qa.cancel_after_runs = cancel, 1
    auto = _auto(shop, qa)
    job = auto.start("shop", "login, PIM", sink=RecordingProgressSink(), cancel=cancel)
    assert job.status is JobStatus.STOPPED and job.reason == "stopped in test"
    assert job.stage("login", "run").status is StageStatus.DONE
    assert job.stage("PIM", "design").status is StageStatus.PENDING

    qa.cancel = None
    job = auto.resume("shop", sink=RecordingProgressSink())
    assert job.status is JobStatus.DONE and qa.runs == 2


def test_every_repeats_and_reports_only_changes(shop: Path) -> None:
    qa = _Qa()
    cancel = CancellationToken()
    qa.cancel, qa.cancel_after_runs = cancel, 3
    qa.outcomes = [
        {"TC-01": RunStatus.FAILED},  # first run
        {"TC-02": RunStatus.FAILED},  # repeat 1: TC-01 fixed, TC-02 new
        {"TC-02": RunStatus.FAILED},  # repeat 2: nothing changed
    ]
    sink = RecordingProgressSink()
    job = _auto(shop, qa).start("shop", "login", sink=sink, cancel=cancel, every_minutes=30)

    assert job.status is JobStatus.STOPPED and len(job.rounds) == 2
    first, second = job.rounds
    assert first.fixed == ["TC-01"] and first.new_failures == ["TC-02"]
    assert second.fixed == [] and second.new_failures == []
    assert "Repeats: 2. Last: 1 passed, 1 failed" in summary(job)
    assert [e.kind for e in sink.events].count("auto.round") == 2
