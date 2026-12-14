"""ReportService (HTML + PDF from stored records) and FindingsService (triage)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

from sentinel.evidence.store import EvidenceStore
from sentinel.history.store import HistoryStore
from sentinel.reporting.findings import Finding, FindingStore, Verification
from sentinel.reporting.html import render_html
from sentinel.reporting.model import build_task_report
from sentinel.workspace.profiles import ProjectStore

PdfPrinter = Callable[[Path, Path], None]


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


class FindingsService:
    def __init__(self, home: Path) -> None:
        self._projects = ProjectStore(home)

    def list(self, project_name: str, task_id: str | None = None) -> list[Finding]:
        project = self._projects.open(project_name)
        try:
            return FindingStore(project.db).list(task_id)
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
