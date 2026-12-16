"""QAService: the QA workflow (assess and design, execute, investigate, report).

Every stage is an ordinary task in the single agent loop (CLAUDE.md rule 1); the
re-check is a replay of recorded actions without the model. Results are stored, so
any stage can be run, reviewed and resumed on its own.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

from sentinel.analysis.recheck import RecheckResult, RecheckVerdict, compare
from sentinel.core.errors import ConfigError, NotFoundError
from sentinel.core.ids import new_id
from sentinel.history.cases import (
    CaseRun,
    CaseStatus,
    CaseStore,
    Priority,
    Recheck,
    RunStatus,
    TestCase,
)
from sentinel.history.store import HistoryStore, TaskStatus
from sentinel.policy.engine import EnvClass, Permission
from sentinel.ports.contracts import (
    ApprovalDecision,
    ApprovalPort,
    ApprovalRequest,
    ProgressEvent,
    ProgressSink,
)
from sentinel.reporting.findings import Finding, FindingStore, Verification
from sentinel.reporting.html import render_qa
from sentinel.reporting.qa import QaReport, build_qa_report
from sentinel.reporting.qa_docs import QaDocData, build_doc_data, fill_excel, fill_word, templates
from sentinel.runtime.cancellation import CancellationToken
from sentinel.services.tasks import TaskService
from sentinel.tools.contract import ToolSpec
from sentinel.tools.qa import CaseOutcome, design_tools, result_tools
from sentinel.workspace.knowledge import KnowledgeStore
from sentinel.workspace.profiles import Project, ProjectStore

DESIGN_PROMPT = """QA design for this area: {area}

1. Understand the area. If "Workflows already documented" covers it, work from those
   notes and open a page only to check a detail; do not explore it again. Otherwise
   open its pages and read forms and messages. You may log in with test accounts the
   site shows. Do not submit real data, and do not run full test flows now.
2. Plan the test scenarios first: the user goals and risks, one scenario per module or
   page and goal, for example "Login", "PIM - Add employee", "Leave - Apply".
3. Save between 3 and {max_cases} test cases with `save_test_case`, each with its
   `scenario`. Cover every module or page in the area: for each one at least one
   positive case (the happy path) and one negative case (validation, wrong or missing
   input, no permission), then edge cases. Write each step so a person could follow
   it: page, field label, exact value. Give `steps` as a list.
4. Do not execute the cases now. If you see an obvious bug, record it.
5. Call `finish` with the scenarios you planned, one per line."""

EXECUTE_SUFFIX = """

Carry out these steps exactly with the tools, then compare what you see with the
expected result. Call `case_result` once: passed, failed or blocked, quoting any error
text exactly and citing evidence IDs. If it failed, also call `record_finding` with
the same evidence. Then call `finish` (passed = true only if the case passed)."""


class DesignResult(BaseModel):
    task_id: str
    status: TaskStatus
    cases: list[TestCase]
    plan: str = ""  # the scenarios, as the agent summarised them


class CaseRunView(BaseModel):
    case: TestCase
    run: CaseRun
    recheck_reason: str = ""


class QaRunResult(BaseModel):
    batch: str
    runs: list[CaseRunView]
    report: str | None = None
    excel: str | None = None


class RecheckReport(BaseModel):
    finding: Finding
    replay_task: str
    result: RecheckResult


class QAService:
    def __init__(self, home: Path, tasks: TaskService) -> None:
        self._home = home
        self._projects = ProjectStore(home)
        self._tasks = tasks

    # -- Stage 1 + 2: assess and design ------------------------------------------
    def design(
        self,
        project_name: str,
        area: str,
        *,
        approvals: ApprovalPort,
        sink: ProgressSink,
        grants: Iterable[Permission] = (),
        cancel: CancellationToken | None = None,
        max_cases: int = 8,
        max_steps: int = 30,
    ) -> DesignResult:
        area = area.strip() or "the whole app"
        before = {c.id for c in self.cases(project_name)}

        def extra(project: Project) -> list[ToolSpec]:
            return design_tools(CaseStore(project.db), area)

        result = self._tasks.run(
            project_name,
            DESIGN_PROMPT.format(area=area, max_cases=max_cases),
            approvals=approvals,
            sink=sink,
            grants=self.run_grants(project_name, grants),
            cancel=cancel,
            max_steps=max_steps,
            extra_tools=extra,
            report=False,
        )
        new = [c for c in self.cases(project_name) if c.id not in before]
        return DesignResult(
            task_id=result.task_id, status=result.status, cases=new, plan=result.summary
        )

    def full(
        self,
        project_name: str,
        area: str,
        *,
        approvals: ApprovalPort,
        sink: ProgressSink,
        grants: Iterable[Permission] = (),
        cancel: CancellationToken | None = None,
        auto: bool = False,
        max_cases: int = 8,
    ) -> tuple[DesignResult, QaRunResult | None]:
        """All five stages. Between Design and Execute a person approves the new cases
        through ``approvals`` (headless: denied, so it stops after Design) unless ``auto``."""
        grants = list(grants)
        design = self.design(
            project_name,
            area,
            approvals=approvals,
            sink=sink,
            grants=grants,
            cancel=cancel,
            max_cases=max_cases,
        )
        if not design.cases or (cancel and cancel.cancelled):
            return design, None
        ids = [c.id for c in design.cases]
        sink.publish(
            ProgressEvent(
                kind="qa.designed",
                message="\n".join(f"{c.id} [{c.priority.value}] {c.title}" for c in design.cases),
            )
        )
        if not auto:
            answer = approvals.request(
                ApprovalRequest(
                    action="approve and run the new test cases (clicking and typing allowed)",
                    target=", ".join(ids),
                    permission="review",
                    reason="cases run only after a person approves them",
                )
            )
            if answer is not ApprovalDecision.ALLOW:
                return design, None
        self.set_status(project_name, ids, CaseStatus.APPROVED)
        run = self.run(
            project_name,
            approvals=approvals,
            sink=sink,
            case_ids=ids,
            grants=grants,
            cancel=cancel,
        )
        return design, run

    def run_grants(self, project_name: str, grants: Iterable[Permission] = ()) -> list[Permission]:
        """Grants for QA work the person already chose to run (ADR-014): clicking and typing
        on test and local sites without asking per step. Production stays look-only."""
        out = list(grants)

        def production(p: Project) -> bool:
            return any(t.env is EnvClass.PRODUCTION for t in p.profile.targets)

        if Permission.EXECUTE not in out and not self._with(project_name, production):
            out.append(Permission.EXECUTE)
        return out

    # -- case management -----------------------------------------------------------
    def cases(
        self, project_name: str, status: CaseStatus | None = None, area: str = ""
    ) -> list[TestCase]:
        return self._with(project_name, lambda p: CaseStore(p.db).list(status, area))

    def case(self, project_name: str, case_id: str) -> TestCase:
        return self._with(project_name, lambda p: CaseStore(p.db).get(case_id))

    def set_status(
        self, project_name: str, case_ids: Iterable[str], status: CaseStatus
    ) -> list[TestCase]:
        """Approve or retire cases. ``["all"]`` means every draft (or every case)."""
        ids = [i.strip() for i in case_ids if i.strip()]
        if not ids:
            raise ConfigError("Name the cases, e.g. TC-01 TC-02, or 'all'.")

        def apply(p: Project) -> list[TestCase]:
            store = CaseStore(p.db)
            if [i.lower() for i in ids] == ["all"]:
                source = CaseStatus.DRAFT if status is CaseStatus.APPROVED else None
                ids[:] = [c.id for c in store.list(source)]
            return [store.set_status(i, status) for i in ids]

        return self._with(project_name, apply)

    def edit(self, project_name: str, case_id: str, **fields: object) -> TestCase:
        if "priority" in fields:
            fields["priority"] = Priority(str(fields["priority"]))
        return self._with(project_name, lambda p: CaseStore(p.db).update(case_id, **fields))

    # -- Stage 3 + 4: execute and investigate -------------------------------------
    def run(
        self,
        project_name: str,
        *,
        approvals: ApprovalPort,
        sink: ProgressSink,
        case_ids: Iterable[str] = (),
        area: str = "",
        grants: Iterable[Permission] = (),
        cancel: CancellationToken | None = None,
        recheck: bool = True,
        max_steps: int = 25,
    ) -> QaRunResult:
        """Run approved cases (or the named ones), re-check failures, write the report."""
        wanted = {i.upper() for i in case_ids}
        approved = self.cases(project_name, CaseStatus.APPROVED, area)
        selected = [c for c in approved if not wanted or c.id in wanted]
        if wanted - {c.id for c in selected}:
            missing = ", ".join(sorted(wanted - {c.id for c in selected}))
            raise NotFoundError(f"Not approved or not found: {missing}. Approve cases first.")
        if not selected:
            raise NotFoundError(
                "No approved test cases. Design some with `sentinel qa design`, review them "
                "with `sentinel cases list`, then `sentinel cases approve all`."
            )
        cancel = cancel or CancellationToken()
        grants = self.run_grants(project_name, grants)
        batch = new_id("qa")
        views: list[CaseRunView] = []
        for i, case in enumerate(selected, 1):
            if cancel.cancelled:
                break
            sink.publish(
                ProgressEvent(
                    kind="qa.case", message=f"{case.id} ({i}/{len(selected)}): {case.title}"
                )
            )
            view = self._run_case(
                project_name, case, batch, approvals, sink, grants, cancel, max_steps
            )
            if recheck and view.run.status is RunStatus.FAILED:
                view = self._recheck_case(project_name, view, approvals, sink, grants)
            sink.publish(
                ProgressEvent(
                    kind="qa.result",
                    message=f"{case.id}: {view.run.status.value}"
                    + (f" (re-check: {view.run.recheck.value})" if view.run.recheck.value else ""),
                    data={"status": view.run.status.value},
                )
            )
            views.append(view)
        files = self.report(project_name, batch) if views else None
        return QaRunResult(
            batch=batch,
            runs=views,
            report=files[0] if files else None,
            excel=files[1] if files else None,
        )

    def _run_case(
        self,
        project_name: str,
        case: TestCase,
        batch: str,
        approvals: ApprovalPort,
        sink: ProgressSink,
        grants: list[Permission],
        cancel: CancellationToken,
        max_steps: int,
    ) -> CaseRunView:
        outcome = CaseOutcome()
        result = self._tasks.run(
            project_name,
            case.as_instruction() + EXECUTE_SUFFIX,
            approvals=approvals,
            sink=sink,
            grants=grants,
            cancel=cancel,
            max_steps=max_steps,
            extra_tools=lambda _p: result_tools(outcome),
        )
        if outcome.status is not None:
            status, actual = outcome.status, outcome.actual
        elif result.status is TaskStatus.DONE:  # finished without case_result
            status = RunStatus.PASSED if result.passed else RunStatus.FAILED
            actual = result.summary
        else:
            status, actual = RunStatus.ERROR, result.summary
        run = self._with(
            project_name,
            lambda p: CaseStore(p.db).add_run(
                batch=batch,
                case_id=case.id,
                task_id=result.task_id,
                status=status,
                actual=actual,
                evidence_ids=outcome.evidence_ids,
            ),
        )
        return CaseRunView(case=case, run=run)

    def _recheck_case(
        self,
        project_name: str,
        view: CaseRunView,
        approvals: ApprovalPort,
        sink: ProgressSink,
        grants: list[Permission],
    ) -> CaseRunView:
        sink.publish(ProgressEvent(kind="qa.recheck", message=f"{view.case.id}: replaying"))
        replay = self._tasks.replay(
            project_name, view.run.task_id, approvals=approvals, sink=sink, grants=grants
        )
        verdict = compare(
            replay.original, replay.replayed, completed=replay.completed, actual=view.run.actual
        )
        recheck = Recheck(verdict.verdict.value)

        def store(p: Project) -> CaseRun:
            cases = CaseStore(p.db)
            cases.set_recheck(view.run.id, recheck, replay.task_id)
            if verdict.verdict is RecheckVerdict.REPRODUCED:
                findings = FindingStore(p.db)
                for f in findings.list(view.run.task_id):
                    if f.status is Verification.UNVERIFIED:
                        findings.set_status(
                            f.id, Verification.VERIFIED, _note(replay.task_id, verdict)
                        )
            return next(r for r in cases.runs(batch=view.run.batch) if r.id == view.run.id)

        run = self._with(project_name, store)
        return CaseRunView(case=view.case, run=run, recheck_reason=verdict.reason)

    def recheck_finding(
        self,
        project_name: str,
        finding_id: str,
        *,
        approvals: ApprovalPort,
        sink: ProgressSink,
        grants: Iterable[Permission] = (),
    ) -> RecheckReport:
        """Replay the run that found a finding, up to where it was recorded."""

        def locate(p: Project) -> tuple[Finding, int | None]:
            finding = FindingStore(p.db).get(finding_id)
            steps = HistoryStore(p.db, p.log_dir).steps(finding.task_id)
            recorded = [s for s in steps if s.tool == "record_finding"]
            seq = next((s.seq for s in recorded if _title(s.arguments) == finding.title), None)
            return finding, seq

        finding, upto = self._with(project_name, locate)
        replay = self._tasks.replay(
            project_name,
            finding.task_id,
            approvals=approvals,
            sink=sink,
            grants=grants,
            upto_seq=upto,
        )
        verdict = compare(
            replay.original, replay.replayed, completed=replay.completed, actual=finding.actual
        )
        if (
            verdict.verdict is RecheckVerdict.REPRODUCED
            and finding.status is Verification.UNVERIFIED
        ):
            note = _note(replay.task_id, verdict)
            finding = self._with(
                project_name,
                lambda p: FindingStore(p.db).set_status(finding.id, Verification.VERIFIED, note),
            )
        return RecheckReport(finding=finding, replay_task=replay.task_id, result=verdict)

    # -- Stage 5: report -----------------------------------------------------------
    def batches(self, project_name: str) -> list[str]:
        return self._with(project_name, lambda p: CaseStore(p.db).batches())

    def report(self, project_name: str, batch: str = "") -> tuple[str, str]:
        """HTML report and Excel file for one QA run (the latest when not named)."""

        def build(p: Project) -> tuple[QaReport, list[TestCase], Path]:
            store = CaseStore(p.db)
            chosen = batch or (store.batches() or [""])[-1]
            if not chosen:
                raise NotFoundError("No QA runs yet. Run cases with `sentinel qa run`.")
            runs = store.runs(batch=chosen)
            if not runs:
                raise NotFoundError(f"No QA run {chosen}.")
            findings = FindingStore(p.db)
            cases = store.list()
            report = build_qa_report(
                project=p.profile.name,
                batch=chosen,
                generated_at=datetime.now(UTC).isoformat(),
                cases={c.id: c for c in cases},
                runs=runs,
                findings_by_task={r.task_id: findings.list(r.task_id) for r in runs},
            )
            return report, cases, p.root / "reports" / chosen

        report, _cases, out = self._with(project_name, build)
        index = render_qa(report, out)
        data = self._doc_data(project_name, batch=report.batch)
        excel_tpl, _ = templates(self._home / "templates")
        excel = fill_excel(excel_tpl, out / f"{project_name}-test-run.xlsx", data)
        return str(index), str(excel)

    def export_cases(self, project_name: str, fmt: str = "excel") -> str:
        """The test scenarios and cases (with latest results and defects) as a QA workbook
        or a QA document, filled into the saved templates in ``<home>/templates``."""
        kind = fmt.lower().strip()
        if kind not in ("excel", "xlsx", "word", "docx"):
            raise ConfigError("Export as excel or word.")
        data = self._doc_data(project_name)
        if not data.tables["tc"]:
            raise NotFoundError("No test cases yet. Design some first.")
        excel_tpl, word_tpl = templates(self._home / "templates")
        folder = self._with(project_name, lambda p: p.root / "reports")
        if kind in ("word", "docx"):
            return str(fill_word(word_tpl, folder / f"{project_name}-test-cases.docx", data))
        return str(fill_excel(excel_tpl, folder / f"{project_name}-test-cases.xlsx", data))

    def _doc_data(self, project_name: str, batch: str = "") -> QaDocData:
        def build(p: Project) -> QaDocData:
            store = CaseStore(p.db)
            runs = store.runs(batch=batch) if batch else store.runs()
            target = p.profile.targets[0].url if p.profile.targets else ""
            return build_doc_data(
                project=p.profile.name,
                url=target,
                generated_at=datetime.now(UTC).isoformat(),
                cases=store.list(),
                runs=runs,
                findings=FindingStore(p.db).list(),
                workflows=KnowledgeStore(p.db).workflows(),
            )

        return self._with(project_name, build)

    def _with[T](self, project_name: str, fn: Callable[[Project], T]) -> T:
        project = self._projects.open(project_name)
        try:
            return fn(project)
        finally:
            project.close()


def _title(arguments: str) -> str:
    try:
        return str(json.loads(arguments).get("title", ""))
    except (ValueError, AttributeError):
        return ""


def _note(replay_task: str, verdict: RecheckResult) -> str:
    return f"Verified by deterministic re-check {replay_task}: {verdict.reason}"
