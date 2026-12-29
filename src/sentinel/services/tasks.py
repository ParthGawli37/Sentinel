"""TaskService: run a task end to end, and read task history and logs."""

from __future__ import annotations

import contextlib
import logging
import re
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel

from sentinel.core.errors import NotFoundError
from sentinel.core.ids import new_id
from sentinel.core.logs import add_secrets as add_log_secrets
from sentinel.core.redact import Redactor
from sentinel.evidence.store import EvidenceItem, EvidenceStore
from sentinel.history.discussion import DiscussionStore
from sentinel.history.store import HistoryStore, StepRecord, TaskRecord, TaskStatus
from sentinel.llm.client import LLMClient
from sentinel.orchestrator.agent import Agent
from sentinel.orchestrator.replay import Replayer
from sentinel.playbooks import Playbooks, for_run
from sentinel.policy.audit import AuditLog
from sentinel.policy.engine import EnvClass, Permission, PolicyEngine
from sentinel.ports.contracts import ApprovalPort, ProgressEvent, ProgressSink
from sentinel.reporting.findings import Finding, FindingStore, Verification
from sentinel.runtime.cancellation import CancellationToken
from sentinel.tools.builtin import ask_person_tool
from sentinel.tools.contract import Toolkit, ToolSpec
from sentinel.tools.pipeline import ToolPipeline
from sentinel.tools.registry import ToolRegistry
from sentinel.workspace.brief import read_brief
from sentinel.workspace.knowledge import KnowledgeStore
from sentinel.workspace.profiles import Project, ProjectStore, same_app

ToolsFactory = Callable[[Project], Toolkit]
ExtraTools = Callable[[Project], list[ToolSpec]]
Reporter = Callable[[str, str], Path | None]

log = logging.getLogger(__name__)


class TaskResult(BaseModel):
    task_id: str
    status: TaskStatus
    summary: str
    passed: bool | None
    steps: int
    findings: int = 0
    report: str | None = None


class ReplayResult(BaseModel):
    task_id: str
    source_task: str
    completed: bool
    summary: str
    original: list[StepRecord]
    replayed: list[StepRecord]


class TaskDetail(BaseModel):
    task: TaskRecord
    steps: list[StepRecord]
    evidence: list[EvidenceItem]
    findings: list[Finding]


class _Tee:
    """Sends each event to the interface and to the task's execution log."""

    def __init__(self, sink: ProgressSink, history: HistoryStore, redact: Redactor) -> None:
        self._sink = sink
        self._history = history
        self._redact = redact
        self.ended = False  # a model that answers after the run was stopped is not shown

    def publish(self, event: ProgressEvent) -> None:
        if self.ended:
            return
        event = event.model_copy(update={"message": self._redact(event.message)})
        task_id = str(event.data.get("task_id", ""))
        if task_id:
            self._history.log(task_id, event.kind, {"message": event.message, **event.data})
        self._sink.publish(event)


class TaskService:
    def __init__(
        self,
        home: Path,
        *,
        llm: Callable[[ProgressSink], LLMClient],
        tools: ToolsFactory,
        planner: Callable[[ProgressSink], LLMClient] | None = None,
        secrets: Iterable[str] = (),
        reporter: Reporter | None = None,
        project_secrets: Callable[[str], Iterable[str]] | None = None,
    ) -> None:
        """``project_secrets`` gives extra values to mask for one project, such as its
        saved test-login password; it is read again at the start of every run."""
        self._projects = ProjectStore(home)
        self._playbooks = Playbooks(home)
        self._llm = llm
        self._planner = planner
        self._tools = tools
        self._secrets = list(secrets)
        self._project_secrets = project_secrets
        self._redact = Redactor(self._secrets)
        self._reporter = reporter

    def _mask_for(self, project: str) -> None:
        extra = list(self._project_secrets(project)) if self._project_secrets else []
        self._redact = Redactor([*self._secrets, *extra])
        add_log_secrets([*self._secrets, *extra])  # a login saved since start-up

    def run(
        self,
        project_name: str,
        instruction: str,
        *,
        approvals: ApprovalPort,
        sink: ProgressSink,
        cancel: CancellationToken | None = None,
        grants: Iterable[Permission] = (),
        max_steps: int = 20,
        extra_tools: ExtraTools | None = None,
        report: bool = True,
        role: str = "",
        paced: bool = False,
        playbooks: Sequence[str] = (),
        ask: Callable[[str], str | None] | None = None,
        talk: str = "",
    ) -> TaskResult:
        """Run one task with the agent. ``extra_tools`` adds tools for this task only
        (the QA workflow uses it for ``save_test_case`` and ``case_result``). ``role``
        signs in with that role's saved login and session (ADR-033); the task's
        instruction starts with "[as ROLE]" so a re-check replays as the same role.
        ``playbooks``: names of the methods this run follows (ADR-057). ``ask``: how to ask
        the person something in the middle, when one is there. ``talk``: what was said in
        the chat lately, so the run knows it too (ADR-061)."""
        project = self._projects.open(project_name)
        talk = talk or (cancel.talk if cancel else "")
        project.role = role.strip()
        project.paced = paced
        if project.role:
            instruction = f"[as {project.role}] {instruction}"
        self._mask_for(project.profile.name)
        toolkit: Toolkit | None = None
        history = HistoryStore(project.db, project.log_dir, self._redact)
        tee = _Tee(sink, history, self._redact)
        task_id = ""
        try:
            llm = self._llm(tee)
            planner = self._planner(tee) if self._planner else None
            task_id = new_id("task")
            history.create_task(task_id, instruction)
            log.info("Run %s started on %s: %s", task_id, project_name, self._redact(instruction))
            toolkit = self._tools(project)
            extra = extra_tools(project) if extra_tools else []
            if ask is not None:
                extra = [*extra, ask_person_tool(ask)]
            registry = ToolRegistry([*toolkit.specs, *extra])
            pipeline = self._pipeline(project, registry, approvals, grants, toolkit.capture)
            agent = Agent(
                llm=llm,
                planner=planner,
                registry=registry,
                pipeline=pipeline,
                history=history,
                sink=tee,
                max_steps=max_steps,
            )
            books = self._playbooks.named(*playbooks)
            if books:
                names = ", ".join(b.title for b in books)
                tee.publish(
                    ProgressEvent(kind="task.playbook", message=names, data={"task_id": task_id})
                )
            result = agent.run(
                method=for_run(books),
                task_id=task_id,
                instruction=instruction,
                project=project.profile.name,
                targets=[f"{t.name}: {t.url} ({t.env.value})" for t in project.profile.targets],
                cancel=cancel or CancellationToken(),
                knowledge="\n\n".join(
                    t
                    for t in (
                        DiscussionStore(project.db).people(),
                        read_brief(project.root),
                        talk
                        and "What was said in the chat before this task (background; the "
                        "task itself is what to do now, but keep to what they asked you to "
                        f"leave out or to remember):\n{talk}",
                        KnowledgeStore(project.db).prompt_context() + known_bugs(project),
                    )
                    if t
                ),
            )
            toolkit.close()
            toolkit = None
            findings = len(FindingStore(project.db).list(task_id))
            log.info(
                "Run %s ended %s after %d steps, %d finding(s): %s",
                task_id, result.status.value, result.steps, findings,
                self._redact(result.summary)[:300],
            )  # fmt: skip
        except BaseException:
            if task_id:  # broken off: it can be told apart, and gone on with
                with contextlib.suppress(Exception):
                    history.update(task_id, status=TaskStatus.INTERRUPTED)
            raise
        finally:
            tee.ended = True
            if toolkit is not None:
                toolkit.close()
            project.close()
        path = self._reporter(project_name, task_id) if self._reporter and report else None
        return TaskResult(
            task_id=task_id,
            findings=findings,
            report=str(path) if path else None,
            **result.__dict__,
        )

    def replay(
        self,
        project_name: str,
        source_task: str,
        *,
        approvals: ApprovalPort,
        sink: ProgressSink,
        grants: Iterable[Permission] = (),
        upto_seq: int | None = None,
    ) -> ReplayResult:
        """Repeat a task's recorded actions without the model (a deterministic re-check).

        Only actions on the system under test are repeated (see ``REPLAYABLE``), each
        through the same tool pipeline, so policy, evidence and audit still apply.
        """
        project = self._projects.open(project_name)
        self._mask_for(project.profile.name)
        toolkit: Toolkit | None = None
        try:
            history = HistoryStore(project.db, project.log_dir, self._redact)
            tee = _Tee(sink, history, self._redact)
            original = history.steps(source_task)
            project.role = role_of(history.get(source_task).instruction)
            if not original:
                raise NotFoundError(f"Task {source_task} has no recorded steps to replay.")
            task_id = new_id("task")
            history.create_task(task_id, f"Re-check of {source_task}: replay without the model")
            history.update(task_id, status=TaskStatus.EXECUTING)
            toolkit = self._tools(project)
            registry = ToolRegistry(toolkit.specs)
            pipeline = self._pipeline(project, registry, approvals, grants, toolkit.capture)
            replayer = Replayer(pipeline=pipeline, history=history, sink=tee)
            outcome = replayer.run(task_id, original, upto_seq=upto_seq)
            history.update(
                task_id,
                status=TaskStatus.DONE if outcome.completed else TaskStatus.FAILED,
                summary=outcome.summary,
            )
            toolkit.close()
            toolkit = None
            replayed = history.steps(task_id)
        finally:
            if toolkit is not None:
                toolkit.close()
            project.close()
        return ReplayResult(
            task_id=task_id,
            source_task=source_task,
            completed=outcome.completed,
            summary=outcome.summary,
            original=[s for s in original if upto_seq is None or s.seq <= upto_seq],
            replayed=replayed,
        )

    def _pipeline(
        self,
        project: Project,
        registry: ToolRegistry,
        approvals: ApprovalPort,
        grants: Iterable[Permission],
        capture: Callable[[], tuple[str, bytes] | None] | None,
    ) -> ToolPipeline:
        return ToolPipeline(
            registry=registry,
            policy=PolicyEngine(grants),
            approvals=approvals,
            evidence=EvidenceStore(project.evidence_dir, project.db),
            audit=AuditLog(project.db),
            classify=_classifier(project),
            redact=self._redact,
            capture=capture,
        )

    def list(self, project_name: str, limit: int = 20) -> list[TaskRecord]:
        return self._with_history(project_name, lambda h, _p: h.list(limit))

    def detail(self, project_name: str, task_id: str) -> TaskDetail:
        def read(h: HistoryStore, p: Project) -> TaskDetail:
            return TaskDetail(
                task=h.get(task_id),
                steps=h.steps(task_id),
                evidence=EvidenceStore(p.evidence_dir, p.db).for_task(task_id),
                findings=FindingStore(p.db).list(task_id),
            )

        return self._with_history(project_name, read)

    def log(self, project_name: str, task_id: str) -> list[dict[str, Any]]:
        return self._with_history(project_name, lambda h, _p: h.read_log(task_id))

    def recover(self, project_name: str) -> list[str]:
        """Mark tasks a crash left running as INTERRUPTED."""
        return self._with_history(project_name, lambda h, _p: h.mark_interrupted())

    def _with_history[T](self, project_name: str, fn: Callable[[HistoryStore, Project], T]) -> T:
        project = self._projects.open(project_name)
        try:
            return fn(HistoryStore(project.db, project.log_dir), project)
        finally:
            project.close()


def _classifier(project: Project) -> Callable[[str], EnvClass]:
    def classify(target: str) -> EnvClass:
        if target.startswith(("http://", "https://")):
            env = project.profile.env_for(target)
            if env is EnvClass.UNCLASSIFIED:
                # The app's own API on another host (seen in its pages' network calls)
                # takes the class of the page that called it.
                host = urlsplit(target).hostname or ""
                page = KnowledgeStore(project.db).api_page(host)
                if page and same_app(host, urlsplit(page).hostname or ""):
                    return project.profile.env_for(page)
            return env
        if target == "android://device":
            # Before an app is in the foreground, a device action takes the class of the
            # project's first Android target (the device is attached for that app).
            apps = [t for t in project.profile.targets if t.url.startswith("android://")]
            return apps[0].env if apps else EnvClass.UNCLASSIFIED
        if target.startswith("android://"):
            return project.profile.env_for(target)
        if target.startswith("sentinel:"):
            return EnvClass.LOCAL
        return EnvClass.UNCLASSIFIED

    return classify


_AS_ROLE = re.compile(r"^\[as ([^\]]+)\] ")


def known_bugs(project: Project, limit: int = 40) -> str:
    """The open bugs, so a run does not write one of them down as a new one."""
    bugs = [b for b in FindingStore(project.db).bugs() if b.status is not Verification.REJECTED]
    if not bugs:
        return ""
    lines = [f"- {b.code} {b.title} ({b.url})" for b in bugs[-limit:]]
    return "\n".join(
        ["\nBugs already recorded (if you see one again, give its code as `same_as`):", *lines]
    )


def role_of(instruction: str) -> str:
    """The role a task ran as ("" for the site's one login)."""
    m = _AS_ROLE.match(instruction)
    return m.group(1) if m else ""
