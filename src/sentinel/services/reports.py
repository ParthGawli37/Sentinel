"""ReportService (HTML + PDF from stored records) and FindingsService (triage)."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from pydantic import BaseModel

from sentinel.evidence.store import EvidenceStore
from sentinel.history.store import HistoryStore, StepRecord, TaskStatus
from sentinel.reporting.findings import Finding, FindingStore, Severity, Verification
from sentinel.reporting.html import render_html, render_summary
from sentinel.reporting.model import (
    ModulePages,
    StepWords,
    TaskReport,
    build_task_report,
    finding_page,
)
from sentinel.reporting.places import Places
from sentinel.reporting.summary import RunInput, build_summary
from sentinel.tools.wording import outcome, plain_call
from sentinel.workspace.knowledge import KnowledgeStore
from sentinel.workspace.profiles import Project, ProjectStore

Bugs = list[Finding]
PdfPrinter = Callable[[Path, Path], None]
_ACTIVE = {TaskStatus.QUEUED, TaskStatus.PLANNING, TaskStatus.EXECUTING}


def places_of(project: Project) -> Places:
    """The modules and pages this project's menu and workflows name."""
    knowledge = KnowledgeStore(project.db)
    return Places(knowledge.navigation(), knowledge.workflows())


def step_words(step: StepRecord) -> StepWords:
    """A recorded step in the words the screen used (ADR-026), without element numbers."""
    try:
        loaded: Any = json.loads(step.arguments or "{}")
    except ValueError:
        loaded = {}
    args = cast(dict[str, object], loaded) if isinstance(loaded, dict) else {}
    label = " ".join(str(args.get("label") or "").split())
    if label:
        args["element"] = f'"{label}"'
    else:
        args.pop("element", None)
    result = outcome(step.ok, step.decision, step.observation)
    if step.decision == "deny":
        result = "not done: it was not allowed"
    return StepWords(
        what=plain_call(step.tool, args), why=str(args.get("why") or ""), result=result
    )


class ReportFiles(BaseModel):
    html: str
    pdf: str | None = None


class ReportService:
    def __init__(self, home: Path, pdf: PdfPrinter | None = None) -> None:
        self._projects = ProjectStore(home)
        self._pdf = pdf

    def build(self, project_name: str, task_id: str, *, pdf: bool = False) -> ReportFiles:
        project = self._projects.open(project_name)
        try:
            report = self._read(project, task_id)
            store = EvidenceStore(project.evidence_dir, project.db)
            out = project.root / "reports" / task_id
            index = render_html(report, out, store.read)
        finally:
            project.close()
        pdf_path: Path | None = None
        if pdf and self._pdf is not None:
            pdf_path = out / "report.pdf"
            self._pdf(index, pdf_path)
        return ReportFiles(html=str(index), pdf=str(pdf_path) if pdf_path else None)

    def _read(self, project: Project, task_id: str) -> TaskReport:
        history = HistoryStore(project.db, project.log_dir)
        steps = history.steps(task_id)
        return build_task_report(
            project=project.profile.name,
            generated_at=datetime.now(UTC).isoformat(),
            task=history.get(task_id),
            steps=steps,
            findings=FindingStore(project.db).list(task_id),
            evidence=EvidenceStore(project.evidence_dir, project.db).for_task(task_id),
            places=places_of(project),
            words={s.seq: step_words(s) for s in steps},
        )

    def modules(self, project_name: str, task_id: str) -> list[ModulePages]:
        """What a job did, by module and page: the same sections as in its report."""
        project = self._projects.open(project_name)
        try:
            return self._read(project, task_id).modules
        finally:
            project.close()

    def summary(self, project_name: str, *, pdf: bool = False, limit: int = 200) -> ReportFiles:
        """One page across all runs. Builds any missing per-run reports so links work."""
        project = self._projects.open(project_name)
        reports = project.root / "reports"
        try:
            history = HistoryStore(project.db, project.log_dir)
            store = EvidenceStore(project.evidence_dir, project.db)
            findings = FindingStore(project.db)
            runs: list[RunInput] = []
            for task in history.list(limit):
                if task.status in _ACTIVE:
                    continue
                found = findings.list(task.id)
                by_id = {e.id: e for e in store.for_task(task.id)}
                runs.append(
                    RunInput(
                        task=task,
                        steps=len(history.steps(task.id)),
                        findings=found,
                        pages={f.id: finding_page(f, by_id) for f in found},
                    )
                )
            summary = build_summary(
                project=project.profile.name,
                generated_at=datetime.now(UTC).isoformat(),
                runs=runs,
            )
            missing = [r.task.id for r in runs if not (reports / r.task.id / "index.html").exists()]
        finally:
            project.close()
        for task_id in missing:
            self.build(project_name, task_id)
        index = render_summary(summary, reports / "summary")
        pdf_path: Path | None = None
        if pdf and self._pdf is not None:
            pdf_path = index.parent / "summary.pdf"
            self._pdf(index, pdf_path)
        return ReportFiles(html=str(index), pdf=str(pdf_path) if pdf_path else None)


class FindingsService:
    def __init__(self, home: Path) -> None:
        self._projects = ProjectStore(home)

    def list(self, project_name: str, task_id: str | None = None) -> list[Finding]:
        project = self._projects.open(project_name)
        try:
            return FindingStore(project.db).list(task_id)
        finally:
            project.close()

    def bugs(self, project_name: str) -> Bugs:
        """Each bug once, however often it was recorded (ADR-044)."""
        project = self._projects.open(project_name)
        try:
            return FindingStore(project.db).bugs()
        finally:
            project.close()

    def merge(self, project_name: str, codes: Iterable[str], into: str) -> Finding:
        project = self._projects.open(project_name)
        try:
            store = FindingStore(project.db)
            for code in codes:
                store.merge(code, into)
            return store.get(into)
        finally:
            project.close()

    def set_severity(self, project_name: str, finding_id: str, severity: Severity) -> Finding:
        project = self._projects.open(project_name)
        try:
            return FindingStore(project.db).set_severity(finding_id, severity)
        finally:
            project.close()

    def set_status(
        self, project_name: str, finding_id: str, status: Verification, note: str = ""
    ) -> Finding:
        """Only a person (through an interface) or a deterministic re-check calls this."""
        project = self._projects.open(project_name)
        try:
            return FindingStore(project.db).set_status(finding_id, status, note)
        finally:
            project.close()
