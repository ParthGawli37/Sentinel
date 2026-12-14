"""TaskService: run a task end to end, and read task history and logs."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from sentinel.core.ids import new_id
from sentinel.core.redact import Redactor
from sentinel.evidence.store import EvidenceItem, EvidenceStore
from sentinel.history.store import HistoryStore, StepRecord, TaskRecord, TaskStatus
from sentinel.llm.client import LLMClient
from sentinel.orchestrator.agent import Agent
from sentinel.policy.audit import AuditLog
from sentinel.policy.engine import EnvClass, Permission, PolicyEngine
from sentinel.ports.contracts import ApprovalPort, ProgressEvent, ProgressSink
from sentinel.runtime.cancellation import CancellationToken
from sentinel.tools.contract import ToolSpec
from sentinel.tools.pipeline import ToolPipeline
from sentinel.tools.registry import ToolRegistry
from sentinel.workspace.profiles import Project, ProjectStore

ToolsFactory = Callable[[], Iterable[ToolSpec]]


class TaskResult(BaseModel):
    task_id: str
    status: TaskStatus
    summary: str
    passed: bool | None
    steps: int


class TaskDetail(BaseModel):
    task: TaskRecord
    steps: list[StepRecord]
    evidence: list[EvidenceItem]


class _Tee:
    """Sends each event to the interface and to the task's execution log."""

    def __init__(self, sink: ProgressSink, history: HistoryStore, redact: Redactor) -> None:
        self._sink = sink
        self._history = history
        self._redact = redact

    def publish(self, event: ProgressEvent) -> None:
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
        secrets: Iterable[str] = (),
    ) -> None:
        self._projects = ProjectStore(home)
        self._llm = llm
        self._tools = tools
        self._redact = Redactor(secrets)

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
    ) -> TaskResult:
        project = self._projects.open(project_name)
        try:
            history = HistoryStore(project.db, project.log_dir)
            tee = _Tee(sink, history, self._redact)
            llm = self._llm(tee)
            task_id = new_id("task")
            history.create_task(task_id, instruction)
            registry = ToolRegistry(self._tools())
            pipeline = ToolPipeline(
                registry=registry,
                policy=PolicyEngine(grants),
                approvals=approvals,
                evidence=EvidenceStore(project.evidence_dir, project.db),
                audit=AuditLog(project.db),
                classify=_classifier(project),
                redact=self._redact,
            )
            agent = Agent(
                llm=llm,
                registry=registry,
                pipeline=pipeline,
                history=history,
                sink=tee,
                max_steps=max_steps,
            )
            result = agent.run(
                task_id=task_id,
                instruction=instruction,
                project=project.profile.name,
                targets=[f"{t.name}: {t.url} ({t.env.value})" for t in project.profile.targets],
                cancel=cancel or CancellationToken(),
            )
            return TaskResult(task_id=task_id, **result.__dict__)
        finally:
            project.close()

    def list(self, project_name: str, limit: int = 20) -> list[TaskRecord]:
        return self._with_history(project_name, lambda h, _p: h.list(limit))

    def detail(self, project_name: str, task_id: str) -> TaskDetail:
        def read(h: HistoryStore, p: Project) -> TaskDetail:
            return TaskDetail(
                task=h.get(task_id),
                steps=h.steps(task_id),
                evidence=EvidenceStore(p.evidence_dir, p.db).for_task(task_id),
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
            return project.profile.env_for(target)
        if target.startswith("sentinel:"):
            return EnvClass.LOCAL
        return EnvClass.UNCLASSIFIED

    return classify
