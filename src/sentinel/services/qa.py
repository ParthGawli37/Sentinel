"""QAService: the QA workflow (assess and design, execute, investigate, report).

Every stage is an ordinary task in the single agent loop (CLAUDE.md rule 1); the
re-check is a replay of recorded actions without the model. Results are stored, so
any stage can be run, reviewed and resumed on its own.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import re
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel

from sentinel.analysis.case_review import CaseReview, lint_cases, parse_review, review_prompt
from sentinel.analysis.recheck import RecheckResult, RecheckVerdict, compare
from sentinel.core.errors import ConfigError, NotFoundError, SentinelError
from sentinel.core.ids import new_id
from sentinel.evidence.store import EvidenceStore
from sentinel.history.case_import import FORMATS, read_cases, results_path, write_results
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
from sentinel.history.suites import Suite, SuiteStore, ordered
from sentinel.llm.client import LLMClient
from sentinel.llm.types import Message
from sentinel.playbooks import Playbooks, written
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
from sentinel.reporting.model import case_shot
from sentinel.reporting.places import Group, Place, Places, grouped
from sentinel.reporting.qa import QaReport, build_qa_report
from sentinel.reporting.qa_docs import (
    CaseLine,
    PageCases,
    QaDocData,
    build_doc_data,
    fill_excel,
    fill_word,
    templates,
)
from sentinel.runtime.cancellation import CancellationToken
from sentinel.services.tasks import TaskService, role_of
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
   it: page, field label, exact value. Give `steps` as a list. When the work of one person
   goes on to another (sent for approval, paid, raised, assigned), add a case that checks
   the other person sees it and can act on it, signed in as them.
4. Do not execute the cases now. If you see an obvious bug, record it.
5. Call `finish` with the scenarios you planned, one per line."""

EXECUTE_SUFFIX = """

Carry out these steps exactly with the tools, then compare what you see with the
expected result. Call `case_result` once: passed, failed or blocked, quoting any error
text exactly and citing evidence IDs. If it failed, also call `record_finding` with
the same evidence. Then call `finish` (passed = true only if the case passed)."""


GUIDE_SUFFIX = """

Guide me: the person does these steps themselves in the browser on their screen; you
watch and tell them what to do. Open the start page and, if a login form appears, log
in with browser_login. Then, for each step, call `wait_for_person` with the next step
in plain words, naming the button or link by its words on screen and where it is.
After each one, look at the page: if it is what the step should give, go on to the next
step; if they went somewhere else, tell them with `wait_for_person` how to get back
(for example: That is the Notices page; click 'Bills' in the left menu instead).
Never click or type for them. At the end compare the page with the expected result,
call `case_result` (passed, failed or blocked, citing evidence IDs), then `finish`."""


log = logging.getLogger(__name__)

LOOK_PROMPT = """Look again at one bug from an earlier run: is it still there?
Bug: {title}
Page: {page}
How to see it: {how}
Expected: {expected}
What was seen then: {actual}

Open that page (log in if it asks and `browser_login` is offered) and do only what is
needed to see this one thing. Do not test anything else and do not record a finding. Do
not save, send, delete or pay unless the bug cannot be seen without it. Then call
`finish` with one or two plain sentences on what you saw, quoting any error text exactly:
passed = true if it works as expected now, passed = false if the bug is still there. If
you could not get to the place, start the summary with "Could not check"."""
_NO_LOOK = re.compile(r"\s*could\s?n[o']t\s+check|\s*could not check", re.IGNORECASE)


class GuidedApprovals:
    """Guide me: Sentinel only looks and logs in; the person does every click."""

    def request(self, request: ApprovalRequest) -> ApprovalDecision:
        if request.action in ("browser_login", "browser_open", "browser_read"):
            return ApprovalDecision.ALLOW
        return ApprovalDecision.DENY


class DesignResult(BaseModel):
    task_id: str
    status: TaskStatus
    cases: list[TestCase]
    plan: str = ""  # the scenarios, as the agent summarised them


class CaseRunView(BaseModel):
    case: TestCase
    run: CaseRun
    recheck_reason: str = ""
    place: Place = Place("General")  # the module and page of the app it was about


class QaRunResult(BaseModel):
    batch: str
    runs: list[CaseRunView]
    report: str | None = None
    excel: str | None = None

    def by_module(self) -> list[tuple[str, list[Group[CaseRunView]]]]:
        """The results by module and page, as every report shows them."""
        return grouped(self.runs, lambda v: v.place)


class ImportSummary(BaseModel):
    file: str
    cases: list[TestCase]
    scenarios: list[str]
    replaced: int = 0  # cases from an earlier import of the same file, now retired
    how: str = "headings"  # headings | model | list: how the columns were understood


class FileRunResult(BaseModel):
    run: QaRunResult
    results: str  # the copy of the person's file with Status / Actual Result filled in


class SuiteView(BaseModel):
    suite: Suite
    runs: int
    last_scope: str = ""
    last_passed: int = 0
    last_total: int = 0


class SuiteRunResult(BaseModel):
    suite: str
    scope: str
    run: QaRunResult


class BugOutcome(StrEnum):
    REAL = "real"  # the recording showed it again: confirmed
    STILL_THERE = "still there"  # seen on the page by the model: a person decides
    NOT_SEEN = "not seen"
    NOT_CHECKED = "not checked"


class RecheckReport(BaseModel):
    finding: Finding
    replay_task: str
    result: RecheckResult


class BugCheck(BaseModel):
    """What checking one bug again showed (ADR-044)."""

    finding: Finding
    outcome: BugOutcome
    saw: str  # one plain sentence


class QAService:
    def __init__(
        self,
        home: Path,
        tasks: TaskService,
        reviewer: Callable[[ProgressSink], LLMClient] | None = None,
        reader: Callable[[ProgressSink], LLMClient] | None = None,
    ) -> None:
        """``reviewer`` is the model that reviews imported cases like a senior QA; without
        one the review uses the fixed rules only. ``reader``: a fast one for headings."""
        self._reviewer = reviewer
        self._reader = reader or reviewer
        self._home = home
        self._projects = ProjectStore(home)
        self._playbooks = Playbooks(home)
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
            playbooks=self._methods(area),
        )
        new = [c for c in self.cases(project_name) if c.id not in before]
        return DesignResult(
            task_id=result.task_id, status=result.status, cases=new, plan=result.summary
        )

    def _methods(self, area: str) -> list[str]:
        """The playbooks for writing cases, and the one this area calls for (ADR-057)."""
        names = ["test-cases", "test-design"]
        more = [b.name for b in self._playbooks.pick(area) if not b.words_only]
        return names + [n for n in more if n not in names][:1]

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
                    plain="run the new test cases",
                    effect="approves them, then clicks and types on the site",
                    detail=", ".join(ids),
                    size=f"{len(ids)} case{'' if len(ids) == 1 else 's'}",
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

    # -- cases the person already wrote (ADR-019) -------------------------------------
    def import_cases(
        self, project_name: str, path: str | Path, *, sink: ProgressSink | None = None
    ) -> ImportSummary:
        """Read the person's own scenarios and cases, keep their order, approve them (a
        person wrote them). Importing the same file again replaces the earlier copy.
        Headings the rules do not know are read by the model (with ``sink``)."""
        mapper: Callable[[str], str] | None = None
        if self._reader is not None and sink is not None:
            reader, progress = self._reader, sink

            def read_headings(prompt: str) -> str:
                progress.publish(
                    ProgressEvent(kind="qa.import", message="reading the headings with the model")
                )
                answer = reader(progress).complete([Message(role="user", content=prompt)], [])
                return answer.message.content or ""

            mapper = read_headings

        found = read_cases(Path(path), mapper)

        def store(p: Project) -> ImportSummary:
            cases = CaseStore(p.db)
            old = [c for c in cases.list() if _from_file(c, found.file)]
            for c in old:
                if c.status is not CaseStatus.RETIRED:
                    cases.set_status(c.id, CaseStatus.RETIRED)
            added = [
                cases.add(
                    title=c.title, area=c.area, priority=c.priority, steps=c.steps,
                    expected=c.expected, preconditions=c.preconditions, data=c.data,
                    scenario=c.scenario, ref=json.dumps(c.ref), status=CaseStatus.APPROVED,
                    source_task="import",
                )
                for c in found.cases
            ]  # fmt: skip
            return ImportSummary(
                file=found.file, cases=added, scenarios=found.scenarios, replaced=len(old),
                how=found.how,
            )  # fmt: skip

        return self._with(project_name, store)

    def case_files(self, project_name: str, limit: int = 6) -> list[Path]:
        """Test case files to offer when no path is given: the project's inbox folder
        (made if missing), then Downloads, Desktop and Documents, newest first."""
        inbox = self.inbox(project_name)
        inbox.mkdir(parents=True, exist_ok=True)
        home = Path.home()
        found: list[Path] = []
        for folder in (inbox, home / "Downloads", home / "Desktop", home / "Documents"):
            with contextlib.suppress(OSError):
                found += [
                    f for f in folder.iterdir()
                    if f.is_file() and f.suffix.lower() in FORMATS and not f.name.startswith("~$")
                    and " - Sentinel results" not in f.stem
                ]  # fmt: skip
        found.sort(key=lambda f: f.stat().st_mtime, reverse=True)
        return found[:limit]

    def inbox(self, project_name: str) -> Path:
        return self._with(project_name, lambda p: p.root / "inbox")

    def review_file(self, project_name: str, file: str = "", *, sink: ProgressSink) -> CaseReview:
        """Review an imported file's cases as a senior QA before they run. Saved, so the
        person's choice (run with the fixes or as written) can use it later."""
        file = file or self.imported_file(project_name)
        cases = self._file_cases(project_name, file)
        issues = lint_cases(cases)
        review = CaseReview(issues=issues)
        if self._reviewer is not None:
            try:
                raw = self._reviewer(sink).complete(
                    [
                        Message(
                            role="user",
                            content=review_prompt(
                                cases, issues, written(self._playbooks.named("test-cases"))
                            ),
                        )
                    ],
                    [],
                )
                model = parse_review(raw.message.content or "", cases)
                review.issues += model.issues
                review.fixes, review.additions = model.fixes, model.additions
            except SentinelError as exc:  # no model: the rule review still stands
                note = f"model review skipped: {exc}"
                sink.publish(ProgressEvent(kind="qa.review", message=note))
        path = self._review_path(project_name, file)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(review.model_dump_json(indent=1), encoding="utf-8")
        return review

    def saved_review(self, project_name: str, file: str = "") -> CaseReview | None:
        path = self._review_path(project_name, file or self.imported_file(project_name))
        if not path.exists():
            return None
        return CaseReview.model_validate_json(path.read_text(encoding="utf-8"))

    def apply_review(self, project_name: str, file: str = "") -> list[TestCase]:
        """Apply the saved review's rewrites and add its new cases (after the file's own
        cases, same scenarios). Returns the changed and added cases."""
        file = file or self.imported_file(project_name)
        review = self.saved_review(project_name, file)
        if review is None:
            raise NotFoundError("No review for that file yet. Give me the file first (drag it in).")

        def apply(p: Project) -> list[TestCase]:
            store = CaseStore(p.db)
            out: list[TestCase] = []
            for f in review.fixes:
                fields: dict[str, object] = {
                    k: v for k, v in (("title", f.title), ("steps", f.steps),
                                      ("expected", f.expected), ("data", f.data)) if v
                }  # fmt: skip
                with contextlib.suppress(NotFoundError, ValueError):
                    out.append(store.update(f.case_id, **fields))
            for a in review.additions:
                out.append(
                    store.add(
                        title=a.title, area=a.scenario, priority=a.priority, steps=a.steps,
                        expected=a.expected, scenario=a.scenario, status=CaseStatus.APPROVED,
                        source_task="review", ref=json.dumps({"file": file, "added": True}),
                    )
                )  # fmt: skip
            return out

        changed = self._with(project_name, apply)
        self._review_path(project_name, file).unlink(missing_ok=True)  # applied once
        return changed

    def _review_path(self, project_name: str, file: str) -> Path:
        digest = hashlib.sha256(str(Path(file)).encode()).hexdigest()[:12]
        return self._with(project_name, lambda p: p.root / "reviews" / f"{digest}.json")

    def _file_cases(self, project_name: str, file: str) -> list[TestCase]:
        if not file:
            raise NotFoundError("No imported cases yet. Give me your file first (drag it in).")
        return [c for c in self.cases(project_name, CaseStatus.APPROVED) if _from_file(c, file)]

    def imported_file(self, project_name: str) -> str:
        """The file of the most recent import, or ""."""
        cases = [
            c for c in self.cases(project_name, CaseStatus.APPROVED)
            if c.ref and c.source_task == "import"
        ]  # fmt: skip
        return str(json.loads(cases[-1].ref).get("file", "")) if cases else ""

    def run_file(
        self,
        project_name: str,
        path: str | Path = "",
        *,
        approvals: ApprovalPort,
        sink: ProgressSink,
        grants: Iterable[Permission] = (),
        cancel: CancellationToken | None = None,
    ) -> FileRunResult:
        """Run an imported file's cases in file order, then write Pass / Fail into a
        copy of the file next to it (the original is not changed)."""
        file = str(Path(str(path).strip().strip('"').strip("'"))) if str(path).strip() else ""
        file = file or self.imported_file(project_name)
        if not file:
            raise NotFoundError("No imported cases yet. Give me your file first (drag it in).")
        cases = self._file_cases(project_name, file)
        if not cases:
            raise NotFoundError(
                f"No approved cases from {file}. Give me the file again (drag it in)."
            )
        run = self.run(
            project_name,
            approvals=approvals,
            sink=sink,
            case_ids=[c.id for c in cases],
            grants=grants,
            cancel=cancel,
        )
        latest = {v.case.id: v.run for v in run.runs}
        source = Path(file)
        try:
            out = write_results(source, cases, latest)
        except OSError:  # the folder is read-only: put the copy in the project
            folder = self._with(project_name, lambda p: p.root / "reports")
            out = write_results(source, cases, latest, folder / results_path(source).name)
        return FileRunResult(run=run, results=str(out))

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
        return self._execute(
            project_name, selected, approvals, sink, grants, cancel, recheck, max_steps
        )

    def guide(
        self,
        project_name: str,
        case_id: str,
        *,
        sink: ProgressSink,
        cancel: CancellationToken | None = None,
    ) -> QaRunResult:
        """Guide me (ADR-034): the person does the case's steps in the open browser;
        Sentinel says each next step, checks the page after it, and records the result
        like any case run. Sentinel itself only looks and logs in."""
        case = self.case(project_name, case_id)
        batch = new_id("qa")
        view = self._run_case(
            project_name, case, batch, GuidedApprovals(), sink, [],
            cancel or CancellationToken(), 80, paced=True,
        )  # fmt: skip
        files = self.report(project_name, batch)
        return QaRunResult(batch=batch, runs=[view], report=files[0], excel=files[1])

    def _execute(
        self,
        project_name: str,
        selected: list[TestCase],
        approvals: ApprovalPort,
        sink: ProgressSink,
        grants: Iterable[Permission],
        cancel: CancellationToken | None,
        recheck: bool = True,
        max_steps: int = 25,
    ) -> QaRunResult:
        """Run these cases in this order, re-check failures, write the report."""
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
        *,
        paced: bool = False,
    ) -> CaseRunView:
        outcome = CaseOutcome()
        result = self._tasks.run(
            project_name,
            case.as_instruction() + (GUIDE_SUFFIX if paced else EXECUTE_SUFFIX),
            approvals=approvals,
            sink=sink,
            grants=grants,
            cancel=cancel,
            max_steps=max_steps,
            extra_tools=lambda _p: result_tools(outcome),
            role=case.role,
            paced=paced,
        )
        if outcome.status is not None:
            status, actual = outcome.status, outcome.actual
        elif result.status is TaskStatus.DONE:  # finished without case_result
            status = RunStatus.PASSED if result.passed else RunStatus.FAILED
            actual = result.summary
        else:
            status, actual = RunStatus.ERROR, result.summary

        def store(p: Project) -> CaseRunView:
            run = CaseStore(p.db).add_run(
                batch=batch,
                case_id=case.id,
                task_id=result.task_id,
                status=status,
                actual=actual,
                evidence_ids=outcome.evidence_ids,
            )
            shots = EvidenceStore(p.evidence_dir, p.db).for_task(run.task_id)
            return CaseRunView(case=case, run=run, place=_places(p).of(case, shots))

        return self._with(project_name, store)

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
        return view.model_copy(update={"run": run, "recheck_reason": verdict.reason})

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
        # Only what the steps this bug cites showed: an unrelated error that is on every
        # page must not confirm it.
        cited = [
            s for s in replay.original
            if s.tool != "record_finding" and set(s.evidence_ids) & set(finding.evidence_ids)
        ]  # fmt: skip
        verdict = compare(
            cited or replay.original,
            replay.replayed,
            completed=replay.completed,
            actual=finding.actual,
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

    LOOK_STEPS = 15  # looking at one bug's page is a short job

    def check_bugs(
        self,
        project_name: str,
        codes: Iterable[str],
        *,
        approvals: ApprovalPort,
        sink: ProgressSink,
        grants: Iterable[Permission] = (),
        cancel: CancellationToken | None = None,
    ) -> list[BugCheck]:
        """Check bugs one after another; a problem with one never stops the rest."""
        codes, grants = list(codes), list(grants)
        cancel = cancel or CancellationToken()
        out: list[BugCheck] = []
        for i, code in enumerate(codes, 1):
            if cancel.cancelled:
                break
            bug = self._with(project_name, lambda p, c=code: FindingStore(p.db).get(c))
            sink.publish(
                ProgressEvent(
                    kind="bug.check", message=f"{i} of {len(codes)}: {bug.code} {bug.title}"
                )
            )
            out.append(self._check_bug(project_name, bug, approvals, sink, grants, cancel))
        return out

    def _check_bug(
        self,
        project_name: str,
        bug: Finding,
        approvals: ApprovalPort,
        sink: ProgressSink,
        grants: list[Permission],
        cancel: CancellationToken,
    ) -> BugCheck:
        """The recorded steps first (no model). When they do not settle it, open the page
        and look: that never confirms a bug by itself (CLAUDE.md rule 5)."""
        try:
            rep = self.recheck_finding(
                project_name, bug.id, approvals=approvals, sink=sink, grants=grants
            )
            if rep.result.verdict is RecheckVerdict.REPRODUCED:
                saw = "the same problem came back when I repeated the steps"
                return BugCheck(finding=rep.finding, outcome=BugOutcome.REAL, saw=saw)
        except SentinelError as exc:  # nothing recorded to repeat: look at the page
            log.info("Replay for %s: %s", bug.code, exc)
        if cancel.cancelled:
            return BugCheck(finding=bug, outcome=BugOutcome.NOT_CHECKED, saw="stopped")
        role = ""
        with contextlib.suppress(NotFoundError):  # the same login as the run that found it
            role = self._with(
                project_name,
                lambda p: role_of(HistoryStore(p.db, p.log_dir).get(bug.task_id).instruction),
            )
        sink.publish(ProgressEvent(kind="bug.look", message="looking at the page itself"))
        try:
            look = self._tasks.run(
                project_name,
                LOOK_PROMPT.format(
                    title=bug.title, page=bug.url or "the app's start page",
                    how=bug.description, expected=bug.expected, actual=bug.actual,
                ),
                approvals=approvals, sink=sink, grants=grants, cancel=cancel,
                max_steps=self.LOOK_STEPS, report=False, role=role,
            )  # fmt: skip
        except SentinelError as exc:
            return BugCheck(finding=bug, outcome=BugOutcome.NOT_CHECKED, saw=str(exc))
        saw = look.summary.strip() or "nothing was written down"
        if look.status is not TaskStatus.DONE or look.passed is None or _NO_LOOK.match(saw):
            outcome = BugOutcome.NOT_CHECKED
        else:
            outcome = BugOutcome.NOT_SEEN if look.passed else BugOutcome.STILL_THERE
        note = f"Looked again on {datetime.now(UTC):%Y-%m-%d} ({outcome.value}): {saw[:300]}"
        if bug.status is Verification.UNVERIFIED:
            bug = self._with(project_name, lambda p: FindingStore(p.db).set_note(bug.id, note))
        return BugCheck(finding=bug, outcome=outcome, saw=saw)

    # -- Suites (ADR-020) ------------------------------------------------------------
    def save_suite(self, project_name: str, name: str) -> Suite:
        """Lock the approved cases, in the app's order, as a suite."""

        def save(p: Project) -> Suite:
            cases = CaseStore(p.db).list(CaseStatus.APPROVED)
            modules = [f.module for f in KnowledgeStore(p.db).workflows()]
            return SuiteStore(p.db).save(name, ordered(cases, modules))

        return self._with(project_name, save)

    def suites(self, project_name: str) -> list[SuiteView]:
        def views(p: Project) -> list[SuiteView]:
            store, cases = SuiteStore(p.db), CaseStore(p.db)
            out: list[SuiteView] = []
            for suite in store.list():
                runs = store.runs(suite.name)
                last = cases.runs(batch=runs[-1].batch) if runs else []
                out.append(
                    SuiteView(
                        suite=suite,
                        runs=len(runs),
                        last_scope=runs[-1].scope if runs else "",
                        last_passed=sum(r.status is RunStatus.PASSED for r in last),
                        last_total=len(last),
                    )
                )
            return out

        return self._with(project_name, views)

    def suite(self, project_name: str, text: str) -> tuple[Suite, str]:
        """The suite named at the start of ``text`` (quotes optional), and the rest."""
        return self._with(project_name, lambda p: SuiteStore(p.db).split(text))

    def run_suite(
        self,
        project_name: str,
        text: str,
        *,
        approvals: ApprovalPort,
        sink: ProgressSink,
        grants: Iterable[Permission] = (),
        cancel: CancellationToken | None = None,
    ) -> SuiteRunResult:
        """Run a suite in its locked order: all of it, some modules or some cases."""
        suite, scope = self.suite(project_name, text)
        selected = suite.select(scope)
        sink.publish(
            ProgressEvent(
                kind="qa.suite",
                message=f"{suite.name}: {len(selected)} case(s) in order"
                + (f" ({scope})" if scope else ""),
            )
        )
        run = self._execute(project_name, selected, approvals, sink, grants, cancel)
        if run.runs:
            self._with(
                project_name, lambda p: SuiteStore(p.db).add_run(run.batch, suite.name, scope)
            )
        return SuiteRunResult(suite=suite.name, scope=scope, run=run)

    def export_suite(self, project_name: str, text: str, fmt: str = "excel") -> str:
        """A suite as the QA workbook or document, with the results of its own runs."""
        suite, rest = self.suite(project_name, text)
        kind = (rest or fmt).lower().strip()
        if kind not in ("excel", "xlsx", "word", "docx"):
            raise ConfigError("Export as excel or word.")

        def build(p: Project) -> tuple[QaDocData, Path]:
            batches = {r.batch for r in SuiteStore(p.db).runs(suite.name)}
            runs = [r for r in CaseStore(p.db).runs() if r.batch in batches]
            target = p.profile.targets[0].url if p.profile.targets else ""
            places = _case_places(p, suite.cases, runs)
            data = build_doc_data(
                project=f"{p.profile.name} - {suite.name}",
                url=target,
                generated_at=datetime.now(UTC).isoformat(),
                cases=suite.cases,
                runs=runs,
                findings=FindingStore(p.db).list(),
                workflows=KnowledgeStore(p.db).workflows(),
                places=places,
            )
            data.pages = _page_cases(p, data, suite.cases, runs, places)
            return data, p.root / "reports"

        data, folder = self._with(project_name, build)
        excel_tpl, word_tpl = templates(self._home / "templates")
        stem = re.sub(r"[^\w.-]+", "-", f"{project_name}-suite-{suite.name}").strip("-")
        if kind in ("word", "docx"):
            return str(fill_word(word_tpl, folder / f"{stem}.docx", data))
        return str(fill_excel(excel_tpl, folder / f"{stem}.xlsx", data))

    # -- Stage 5: report -----------------------------------------------------------
    def batches(self, project_name: str) -> list[str]:
        return self._with(project_name, lambda p: CaseStore(p.db).batches())

    def report(self, project_name: str, batch: str = "") -> tuple[str, str]:
        """HTML report and Excel file for one QA run (the latest when not named)."""

        def build(p: Project) -> tuple[QaReport, str]:
            store = CaseStore(p.db)
            chosen = batch or (store.batches() or [""])[-1]
            if not chosen:
                raise NotFoundError("No QA runs yet. Run cases with `sentinel qa run`.")
            runs = store.runs(batch=chosen)
            if not runs:
                raise NotFoundError(f"No QA run {chosen}.")
            findings = FindingStore(p.db)
            evidence = EvidenceStore(p.evidence_dir, p.db)
            cases = store.list()
            report = build_qa_report(
                project=p.profile.name,
                batch=chosen,
                generated_at=datetime.now(UTC).isoformat(),
                cases={c.id: c for c in cases},
                runs=runs,
                findings_by_task={r.task_id: findings.list(r.task_id) for r in runs},
                evidence_by_task={r.task_id: evidence.for_task(r.task_id) for r in runs},
                places=_places(p),
            )
            return report, str(render_qa(report, p.root / "reports" / chosen, evidence.read))

        report, index = self._with(project_name, build)
        out = Path(index).parent
        data = self.doc_data(project_name, batch=report.batch)
        excel_tpl, _ = templates(self._home / "templates")
        excel = fill_excel(excel_tpl, out / f"{project_name}-test-run.xlsx", data)
        return index, str(excel)

    def export_cases(self, project_name: str, fmt: str = "excel") -> str:
        """The test scenarios and cases (with latest results and defects) as a QA workbook
        or a QA document, filled into the saved templates in ``<home>/templates``."""
        kind = fmt.lower().strip()
        if kind not in ("excel", "xlsx", "word", "docx"):
            raise ConfigError("Export as excel or word.")
        data = self.doc_data(project_name)
        if not data.tables["tc"] and not data.tables["bug"]:
            raise NotFoundError("No test cases yet. Design some first.")
        excel_tpl, word_tpl = templates(self._home / "templates")
        folder = self._with(project_name, lambda p: p.root / "reports")
        if kind in ("word", "docx"):
            return str(fill_word(word_tpl, folder / f"{project_name}-test-cases.docx", data))
        return str(fill_excel(excel_tpl, folder / f"{project_name}-test-cases.xlsx", data))

    def doc_data(self, project_name: str, batch: str = "") -> QaDocData:
        """Every number and row a QA document may show, from the records only (rule 6)."""

        def build(p: Project) -> QaDocData:
            store = CaseStore(p.db)
            runs = store.runs(batch=batch) if batch else store.runs()
            target = p.profile.targets[0].url if p.profile.targets else ""
            cases = store.list()
            places = _case_places(p, cases, runs)
            data = build_doc_data(
                project=p.profile.name,
                url=target,
                generated_at=datetime.now(UTC).isoformat(),
                cases=cases,
                runs=runs,
                findings=FindingStore(p.db).list(),
                workflows=KnowledgeStore(p.db).workflows(),
                places=places,
            )
            if batch:  # one run: only what was run
                ran = {r.case_id for r in runs}
                cases = [c for c in cases if c.id in ran]
            data.pages = _page_cases(p, data, cases, runs, places)
            return data

        return self._with(project_name, build)

    def _with[T](self, project_name: str, fn: Callable[[Project], T]) -> T:
        project = self._projects.open(project_name)
        try:
            return fn(project)
        finally:
            project.close()


def _places(p: Project) -> Places:
    knowledge = KnowledgeStore(p.db)
    return Places(knowledge.navigation(), knowledge.workflows())


def _latest(runs: list[CaseRun]) -> dict[str, CaseRun]:
    return {r.case_id: r for r in sorted(runs, key=lambda r: r.created_at)}


def _case_places(p: Project, cases: list[TestCase], runs: list[CaseRun]) -> dict[str, Place]:
    """The module and page of every case, from its latest run when it has one."""
    places, latest = _places(p), _latest(runs)
    evidence = EvidenceStore(p.evidence_dir, p.db)
    return {
        c.id: places.of(c, evidence.for_task(latest[c.id].task_id) if c.id in latest else ())
        for c in cases
    }


def _page_cases(
    p: Project,
    data: QaDocData,
    cases: list[TestCase],
    runs: list[CaseRun],
    places: dict[str, Place],
) -> list[PageCases]:
    """The cases with their results by module and page, and the screen of every case whose
    latest run did not pass."""
    latest = _latest(runs)
    evidence, findings = EvidenceStore(p.evidence_dir, p.db), FindingStore(p.db)
    rows = {r["id"]: r for r in data.tables["tc"]}

    def picture(case: TestCase) -> bytes:
        run = latest.get(case.id)
        if run is None or run.status is RunStatus.PASSED:
            return b""
        shot = case_shot(
            run.evidence_ids, findings.list(run.task_id), evidence.for_task(run.task_id)
        )
        return evidence.read(shot) if shot and shot.media_type == "image/png" else b""

    def line(case: TestCase) -> CaseLine:
        r = rows[case.id]
        return CaseLine(
            case=case.id, title=case.title, status=r["status"], expected=r["expected"],
            actual=r["actual"], defect=r["defect"], png=picture(case),
        )  # fmt: skip

    return [
        PageCases(module=module, page=page.place.page, lines=[line(c) for c in page.items])
        for module, pages in grouped(cases, lambda c: places[c.id])
        for page in pages
    ]


def _from_file(case: TestCase, file: str) -> bool:
    if not case.ref:
        return False
    try:
        return Path(str(json.loads(case.ref).get("file", ""))) == Path(file)
    except (ValueError, AttributeError):
        return False


def _title(arguments: str) -> str:
    try:
        return str(json.loads(arguments).get("title", ""))
    except (ValueError, AttributeError):
        return ""


def _note(replay_task: str, verdict: RecheckResult) -> str:
    return f"Verified by deterministic re-check {replay_task}: {verdict.reason}"
