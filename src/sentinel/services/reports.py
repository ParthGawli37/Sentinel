"""ReportService (HTML + PDF from stored records) and FindingsService (triage)."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

from sentinel.evidence.store import EvidenceStore
from sentinel.history.store import HistoryStore, TaskStatus
from sentinel.reporting.findings import Finding, FindingStore, Severity, Verification
from sentinel.reporting.html import render_html, render_summary
from sentinel.reporting.model import build_task_report, finding_page
from sentinel.reporting.summary import RunInput, build_summary
from sentinel.workspace.profiles import ProjectStore

Bugs = list[Finding]
PdfPrinter = Callable[[Path, Path], None]
_ACTIVE = {TaskStatus.QUEUED, TaskStatus.PLANNING, TaskStatus.EXECUTING}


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
            history = HistoryStore(project.db, project.log_dir)
            store = EvidenceStore(project.evidence_dir, project.db)
            report = build_task_report(
                project=project.profile.name,
                generated_at=datetime.now(UTC).isoformat(),
                task=history.get(task_id),
                steps=history.steps(task_id),
                findings=FindingStore(project.db).list(task_id),
                evidence=store.for_task(task_id),
            )
            out = project.root / "reports" / task_id
            index = render_html(report, out, store.read)
        finally:
            project.close()
        pdf_path: Path | None = None
        if pdf and self._pdf is not None:
            pdf_path = out / "report.pdf"
            self._pdf(index, pdf_path)
        return ReportFiles(html=str(index), pdf=str(pdf_path) if pdf_path else None)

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
