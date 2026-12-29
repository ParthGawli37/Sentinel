"""Render a TaskReport to a self-contained folder: index.html plus evidence files."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from jinja2 import Environment, PackageLoader, select_autoescape

from sentinel.evidence.store import EvidenceItem
from sentinel.history.automation import AutomationRun
from sentinel.reporting.model import (
    OUTCOME_COLORS,
    SEVERITY_COLORS,
    TaskReport,
    evidence_filename,
    step_outcome,
)
from sentinel.reporting.qa import QaReport
from sentinel.reporting.summary import RUN_COLORS, ProjectSummary

ReadBlob = Callable[[EvidenceItem], bytes]


def _env() -> Environment:
    env = Environment(
        loader=PackageLoader("sentinel.reporting", "templates"),
        autoescape=select_autoescape(["html", "j2"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters["evfile"] = evidence_filename  # pyright: ignore[reportUnknownMemberType]
    env.filters["outcome"] = step_outcome  # pyright: ignore[reportUnknownMemberType]
    env.globals["OUTCOME_COLORS"] = OUTCOME_COLORS  # pyright: ignore[reportUnknownMemberType]
    env.globals["SEVERITY_COLORS"] = SEVERITY_COLORS  # pyright: ignore[reportUnknownMemberType]
    env.globals["RUN_COLORS"] = RUN_COLORS  # pyright: ignore[reportUnknownMemberType]
    return env


def render_html(report: TaskReport, out_dir: Path, read_blob: ReadBlob) -> Path:
    """Write the report and copy (hash-checked) evidence next to it."""
    ev_dir = out_dir / "evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)
    for item in report.evidence:
        (ev_dir / evidence_filename(item)).write_bytes(read_blob(item))
    html = _env().get_template("task_report.html.j2").render(r=report)
    index = out_dir / "index.html"
    index.write_text(html, encoding="utf-8")
    return index


def render_summary(summary: ProjectSummary, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    index = out_dir / "index.html"
    index.write_text(_env().get_template("summary.html.j2").render(s=summary), encoding="utf-8")
    return index


def render_qa(report: QaReport, out_dir: Path, read_blob: ReadBlob) -> Path:
    ev_dir = out_dir / "evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)
    for row in report.rows:
        if row.shot is not None:
            (ev_dir / evidence_filename(row.shot)).write_bytes(read_blob(row.shot))
    index = out_dir / "index.html"
    index.write_text(_env().get_template("qa_report.html.j2").render(q=report), encoding="utf-8")
    return index


def render_automation(run: AutomationRun, project: str, line: str, out_dir: Path) -> Path:
    """One run of the person's own framework (ADR-051)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    index = out_dir / "index.html"
    page = (
        _env().get_template("automation_report.html.j2").render(r=run, project=project, line=line)
    )
    index.write_text(page, encoding="utf-8")
    return index
