"""AutoService: hands-off QA (ADR-018).

Give it one or more features; for each, in order and without asking: learn (explore it
if there are no workflow notes yet), design positive and negative cases, run them (with
the deterministic re-check of failures), and save the report, Excel and Word files.

Every stage is saved in the job queue as soon as it ends. A stage that fails is tried
again (3 tries, with a wait between); after that it is marked blocked and the job moves
on to the next feature. The job ends DONE when every feature is done, PARTIAL when some
are blocked, STOPPED when a person stops it and FAILED when nothing can go on (for
example no model key). ``resume`` continues a job that did not end DONE and gives its
blocked stages a fresh set of tries (ADR-022).
With ``every_minutes`` the approved cases run again on that interval until stopped,
reporting only what changed. One agent loop at a time (CLAUDE.md rule 1).
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from sentinel.core.errors import ConfigError, NotFoundError, SentinelError
from sentinel.history.auto import (
    AutoJob,
    AutoJobStore,
    AutoRound,
    AutoStage,
    JobStatus,
    StageStatus,
)
from sentinel.history.cases import CaseStatus, RunStatus
from sentinel.history.store import TaskStatus
from sentinel.policy.engine import Permission
from sentinel.ports.contracts import ProgressEvent, ProgressSink
from sentinel.ports.headless import HeadlessApprovalPort
from sentinel.runtime.cancellation import CancellationToken
from sentinel.services.qa import CaseRunView, QAService
from sentinel.services.tasks import TaskService
from sentinel.workspace.knowledge import KnowledgeStore, NavStatus, matches
from sentinel.workspace.profiles import Project, ProjectStore

LEARN_PROMPT = """Learn this part of the app before testing it: {feature}.
Open it by clicking its link in the navigation (menu, sidebar, top bar). Look at its main
page, then open each of its tabs or sub-pages once. Do not save or delete anything.
Then call `save_workflow` for it: its page, what users do there every day, the workflow
steps, tabs, fields and buttons. Call `finish` (passed = true) once it is saved.{order}
The browser keeps the login from earlier runs; log in only if a login form is shown."""

WHOLE = """This task is one part of a bigger job. The whole job, in the person's words:
{said}
Do your part the way the whole job says (for example with every company it names)."""

TRIES = 3
WAIT_SECONDS = 20.0  # first wait between tries; doubles each time
LEARN_STEPS = 40
DESIGN_STEPS = 60
CASES_PER_FEATURE = 12
# Stages a feature cannot do without; a blocked learn stage alone leaves the job DONE.
REQUIRED = ("design", "run", "save")

log = logging.getLogger(__name__)


def split_features(text: str) -> list[str]:
    """``"login, PIM and leave"`` -> ``["login", "PIM", "leave"]``."""
    parts = [p.strip(" .") for chunk in text.split(",") for p in chunk.split(" and ")]
    seen: list[str] = []
    for p in parts:
        if p and p.lower() not in (s.lower() for s in seen):
            seen.append(p)
    return seen


class AutoService:
    def __init__(
        self,
        home: Path,
        tasks: TaskService,
        qa: QAService,
        *,
        wait_seconds: float = WAIT_SECONDS,
        tries: int = TRIES,
        minute: float = 60.0,  # seconds per minute of --every (tests use 0)
    ) -> None:
        self._projects = ProjectStore(home)
        self._tasks = tasks
        self._qa = qa
        self._wait = wait_seconds
        self._tries = max(tries, 1)
        self._minute = minute

    # -- public ------------------------------------------------------------------------
    def start(
        self,
        project_name: str,
        features: list[str] | str,
        *,
        sink: ProgressSink,
        cancel: CancellationToken | None = None,
        grants: list[Permission] | None = None,
        every_minutes: int = 0,
        said: str = "",
    ) -> AutoJob:
        names = split_features(features) if isinstance(features, str) else features
        if not names:
            raise ConfigError('Name what to test, e.g. "test login, PIM and leave on autopilot"')
        job = self._with(
            project_name, lambda p: AutoJobStore(p.db).create(names, every_minutes, said)
        )
        return self._drive(project_name, job, sink, cancel or CancellationToken(), grants or [])

    def resume(
        self,
        project_name: str,
        *,
        sink: ProgressSink,
        cancel: CancellationToken | None = None,
        grants: list[Permission] | None = None,
    ) -> AutoJob:
        job = self._with(project_name, lambda p: AutoJobStore(p.db).latest(unfinished=True))
        if job is None:
            raise NotFoundError(
                'No stopped autopilot run to continue. Start one with "test X on autopilot".'
            )
        job.status, job.reason = JobStatus.RUNNING, ""
        for stage in job.stages:
            if stage.status is StageStatus.BLOCKED:  # a fresh set of tries
                stage.status, stage.tries = StageStatus.PENDING, 0
        self._save(project_name, job)
        return self._drive(project_name, job, sink, cancel or CancellationToken(), grants or [])

    def latest(self, project_name: str) -> AutoJob | None:
        return self._with(project_name, lambda p: AutoJobStore(p.db).latest())

    # -- the loop -----------------------------------------------------------------------
    def _drive(
        self,
        project_name: str,
        job: AutoJob,
        sink: ProgressSink,
        cancel: CancellationToken,
        grants: list[Permission],
    ) -> AutoJob:
        # Unattended: nothing may wait for a person. Test and local sites get clicking
        # and typing; production stays look-only (anything beyond is denied, not asked).
        whole = job.said or ", ".join(job.features)
        cancel.talk = f"{cancel.talk}\n\n{WHOLE.format(said=whole)}".strip()
        run_grants = self._qa.run_grants(project_name, grants)
        job.pid, job.left = os.getpid(), False
        self._save(project_name, job)
        log.info("Auto job %s started on %s: %s", job.id, project_name, ", ".join(job.features))
        ctx = _Ctx(project_name, job, sink, cancel, run_grants)
        try:
            for feature in job.features:
                if cancel.cancelled:
                    break
                self._feature(ctx, feature)
            if not cancel.cancelled:
                self._repeat(ctx)
        except ConfigError as exc:
            job.status, job.reason = JobStatus.FAILED, f"Cannot go on: {exc}"
            self._save(project_name, job)
            log.error("Auto job %s failed: %s", job.id, job.reason)
            self._say(ctx, "auto.stopped", job.reason)
            return job
        job.status, job.reason = _outcome(job, cancel)
        self._save(project_name, job)
        log.info("Auto job %s ended %s: %s", job.id, job.status.value, job.reason)
        self._say(ctx, "auto.finished", f"{job.status.value}: {job.reason}")
        return job

    def _feature(self, ctx: _Ctx, feature: str) -> None:
        job = ctx.job
        for name in ("learn", "design", "run", "save"):
            stage = job.stage(feature, name)
            if stage.status is not StageStatus.PENDING:
                if stage.status is StageStatus.BLOCKED and name != "learn":
                    return  # the rest of this feature needs this stage
                continue
            if ctx.cancel.cancelled:
                return
            action = {
                "learn": self._learn,
                "design": self._design,
                "run": self._run,
                "save": self._export,
            }[name]
            if not self._attempt(ctx, stage, action) and name != "learn":
                return  # learning is optional: design can still read the pages itself

    def _attempt(
        self, ctx: _Ctx, stage: AutoStage, action: Callable[[_Ctx, AutoStage], bool]
    ) -> bool:
        """Try a stage until it works or runs out of tries; False if it is blocked."""
        while stage.tries < self._tries and not ctx.cancel.cancelled:
            stage.tries += 1
            self._say(ctx, "auto.stage", f"{stage.feature}: {stage.stage} (try {stage.tries})")
            try:
                ok = action(ctx, stage)
            except ConfigError:
                raise  # nothing can go on: no model key, bad profile
            except SentinelError as exc:  # model, browser or network trouble: try again
                ok, stage.note = False, str(exc)
                log.warning(
                    "Auto job %s: %s %s try %d failed: %s",
                    ctx.job.id, stage.feature, stage.stage, stage.tries, exc,
                )  # fmt: skip
            if ctx.cancel.cancelled and not ok:
                stage.tries -= 1  # a stopped try does not count; resume repeats it
                break
            if ok:
                if stage.status is StageStatus.PENDING:
                    stage.status = StageStatus.DONE
                break
            if stage.tries >= self._tries:
                stage.status = StageStatus.BLOCKED
                self._say(ctx, "auto.blocked", f"{stage.feature}: {stage.stage}: {stage.note}")
            elif ctx.cancel.wait(self._wait * 2 ** (stage.tries - 1)):
                break
        self._save(ctx.project, ctx.job)
        return stage.status is not StageStatus.BLOCKED

    # -- stages ------------------------------------------------------------------------
    def _learn(self, ctx: _Ctx, stage: AutoStage) -> bool:
        def known(p: Project) -> int:
            flows = KnowledgeStore(p.db).workflows()
            want = stage.feature.lower()
            if any(want in f.module.lower() or f.module.lower() in want for f in flows):
                return -1
            return len(flows)

        before = self._with(ctx.project, known)
        if before < 0:
            stage.status, stage.note = StageStatus.SKIPPED, "already documented"
            return True

        def order(p: Project) -> str:
            words = [w for w in re.findall(r"\w{3,}", stage.feature.lower())]
            store = KnowledgeStore(p.db)
            items = [
                i for i in store.navigation() if i.status == NavStatus.PENDING and matches(i, words)
            ]
            if not words or not items:
                return ""
            names = "; ".join(i.path for i in items[:12])
            return (
                "\nIn the navigation map this is, in the app's order: "
                f"{names}. Explore them in that order and save one workflow per item, "
                "with module = the item's name as written here."
            )

        result = self._tasks.run(
            ctx.project,
            LEARN_PROMPT.format(feature=stage.feature, order=self._with(ctx.project, order)),
            approvals=HeadlessApprovalPort(),
            sink=ctx.sink,
            grants=ctx.grants,
            cancel=ctx.cancel,
            max_steps=LEARN_STEPS,
            report=False,
        )
        documented = self._with(ctx.project, known) != before
        if documented or result.passed is True:
            stage.note = f"learned: {result.summary}"
            return True
        if ctx.cancel.cancelled or result.status is TaskStatus.CANCELLED:
            stage.note = f"interrupted: {result.summary}"
        elif result.passed is False:
            stage.note = f"failed: {result.summary}"
        else:  # ran out of steps or broke off without calling finish
            stage.note = f"incomplete: {result.summary}"
        return False

    def _design(self, ctx: _Ctx, stage: AutoStage) -> bool:
        design = self._qa.design(
            ctx.project,
            stage.feature,
            approvals=HeadlessApprovalPort(),
            sink=ctx.sink,
            grants=ctx.grants,
            cancel=ctx.cancel,
            max_cases=CASES_PER_FEATURE,
            max_steps=DESIGN_STEPS,
        )
        ids = [c.id for c in design.cases]
        if ctx.cancel.cancelled and design.status is not TaskStatus.DONE:
            # Cut off halfway: keep what was written so far; resume designs again.
            stage.cases = list(dict.fromkeys([*stage.cases, *ids]))
            stage.note = f"interrupted after {len(stage.cases)} case(s)"
            return False
        ids = list(dict.fromkeys([*stage.cases, *ids]))
        if not ids:  # nothing new: reuse the cases this feature already has
            ids = [
                c.id
                for c in self._qa.cases(ctx.project, area=stage.feature)
                if c.status is not CaseStatus.RETIRED
            ]
        stage.note = design.plan or f"{len(ids)} case(s)"
        if not ids:
            stage.note = "no test cases were written"
            return False
        self._qa.set_status(ctx.project, ids, CaseStatus.APPROVED)
        stage.cases = ids
        return True

    def _run(self, ctx: _Ctx, stage: AutoStage) -> bool:
        ids = ctx.job.stage(stage.feature, "design").cases
        result = self._qa.run(
            ctx.project,
            approvals=HeadlessApprovalPort(),
            sink=ctx.sink,
            case_ids=ids,
            grants=ctx.grants,
            cancel=ctx.cancel,
        )
        statuses = [v.run.status for v in result.runs]
        ctx.job.last.update({v.case.id: v.run.status.value for v in result.runs})
        stage.passed = statuses.count(RunStatus.PASSED)
        stage.failed = statuses.count(RunStatus.FAILED)
        stage.blocked = len(statuses) - stage.passed - stage.failed
        stage.files = [f for f in (result.report, result.excel) if f]
        stage.note = f"batch {result.batch}"
        if ctx.cancel.cancelled and not _complete(result.runs, ids):
            stage.note = f"interrupted after {len(result.runs)} of {len(ids)} case(s)"
            return False  # not done: resume runs the cases again
        return bool(result.runs)

    def _export(self, ctx: _Ctx, stage: AutoStage) -> bool:
        stage.files = [self._qa.export_cases(ctx.project, fmt) for fmt in ("excel", "word")]
        return True

    # -- repeat (CI-style) ---------------------------------------------------------------
    def _repeat(self, ctx: _Ctx) -> None:
        job = ctx.job
        if job.every_minutes <= 0 or not job.cases:
            return
        job.status, job.reason = JobStatus.RUNNING, f"repeating every {job.every_minutes} min"
        self._save(ctx.project, job)
        while not ctx.cancel.wait(job.every_minutes * self._minute):
            before = dict(job.last)
            try:
                result = self._qa.run(
                    ctx.project,
                    approvals=HeadlessApprovalPort(),
                    sink=ctx.sink,
                    case_ids=job.cases,
                    grants=ctx.grants,
                    cancel=ctx.cancel,
                )
            except ConfigError:
                raise
            except SentinelError as exc:
                self._say(ctx, "auto.blocked", f"repeat run: {exc}")
                continue
            now = {v.case.id: v.run.status.value for v in result.runs}
            job.last.update(now)
            failed, passed = RunStatus.FAILED.value, RunStatus.PASSED.value
            round_ = AutoRound(
                at=datetime.now(UTC).isoformat(),
                batch=result.batch,
                passed=sum(s == passed for s in now.values()),
                failed=sum(s == failed for s in now.values()),
                new_failures=[c for c, s in now.items() if s == failed and before.get(c) != failed],
                fixed=[c for c, s in now.items() if s != failed and before.get(c) == failed],
                report=result.report or "",
            )
            job.rounds.append(round_)
            self._save(ctx.project, job)
            changes = (
                f"new failures {', '.join(round_.new_failures) or 'none'}; "
                f"fixed {', '.join(round_.fixed) or 'none'}"
            )
            self._say(ctx, "auto.round", changes)

    # -- helpers -------------------------------------------------------------------------
    def _say(self, ctx: _Ctx, kind: str, message: str) -> None:
        level = logging.WARNING if kind == "auto.blocked" else logging.INFO
        log.log(level, "Auto job %s: %s", ctx.job.id, message)
        ctx.sink.publish(ProgressEvent(kind=kind, message=message, data={"job": ctx.job.id}))

    def _save(self, project_name: str, job: AutoJob) -> None:
        self._with(project_name, lambda p: AutoJobStore(p.db).save(job))

    def _with[T](self, project_name: str, fn: Callable[[Project], T]) -> T:
        project = self._projects.open(project_name)
        try:
            return fn(project)
        finally:
            project.close()


def _complete(runs: list[CaseRunView], ids: list[str]) -> bool:
    """Every case has a real result (a cancelled case ends as ERROR)."""
    done = {v.case.id for v in runs if v.run.status is not RunStatus.ERROR}
    return bool(ids) and set(ids) <= done


def _outcome(job: AutoJob, cancel: CancellationToken) -> tuple[JobStatus, str]:
    """The job's end state, from its stored stages (ADR-022)."""
    if cancel.cancelled:
        return JobStatus.STOPPED, cancel.reason or "stopped by a person"
    blocked = sorted(
        {s.feature for s in job.stages if s.stage in REQUIRED and s.status is StageStatus.BLOCKED},
        key=job.features.index,
    )
    if not blocked:
        return JobStatus.DONE, "every feature is done"
    if len(blocked) == len(job.features):
        return JobStatus.FAILED, "every feature is blocked"
    return JobStatus.PARTIAL, f"blocked: {', '.join(blocked)}"


class _Ctx:
    def __init__(
        self,
        project: str,
        job: AutoJob,
        sink: ProgressSink,
        cancel: CancellationToken,
        grants: list[Permission],
    ) -> None:
        self.project = project
        self.job = job
        self.sink = sink
        self.cancel = cancel
        self.grants = grants


def summary(job: AutoJob) -> str:
    """Plain-text end summary, built only from the stored job (CLAUDE.md rule 6)."""
    lines = [f"Autonomous QA {job.id}: {job.status.value} ({job.reason})."]
    for feature in job.features:
        stages = [s for s in job.stages if s.feature == feature]
        run = next(s for s in stages if s.stage == "run")
        blocked = [s.stage for s in stages if s.status is StageStatus.BLOCKED]
        state = f"blocked at {', '.join(blocked)}" if blocked else ""
        if run.status is StageStatus.DONE:
            counts = f"{run.passed} passed, {run.failed} failed"
            if run.blocked:
                counts += f", {run.blocked} blocked"
            state = f"{counts}; {state}" if state else counts
        elif not state:
            state = "not finished"
        lines.append(f"- {feature}: {state}")
    files = [f for s in job.stages if s.stage in ("run", "save") for f in s.files]
    if files:
        lines.append("Files:")
        lines += [f"  {f}" for f in dict.fromkeys(files)]
    if job.rounds:
        r = job.rounds[-1]
        lines.append(
            f"Repeats: {len(job.rounds)}. Last: {r.passed} passed, {r.failed} failed; "
            f"new failures {', '.join(r.new_failures) or 'none'}, "
            f"fixed {', '.join(r.fixed) or 'none'}."
        )
    return "\n".join(lines)
