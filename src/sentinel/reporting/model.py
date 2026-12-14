"""The report data model, built only from stored records (CLAUDE.md rule 6)."""

from __future__ import annotations

from collections import Counter

from pydantic import BaseModel

from sentinel.evidence.store import EvidenceItem
from sentinel.history.store import StepRecord, TaskRecord
from sentinel.reporting.findings import Finding, Severity, Verification

_EXT = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "application/json": ".json",
    "text/html": ".html",
    "text/plain": ".txt",
}


def evidence_filename(item: EvidenceItem) -> str:
    return item.id + _EXT.get(item.media_type, ".bin")


class ReportCounts(BaseModel):
    steps: int
    steps_failed: int
    steps_denied: int
    findings: int
    by_severity: dict[str, int]
    by_status: dict[str, int]
    evidence: int
    screenshots: int


class TaskReport(BaseModel):
    project: str
    generated_at: str
    task: TaskRecord
    steps: list[StepRecord]
    findings: list[Finding]
    evidence: list[EvidenceItem]
    counts: ReportCounts

    @property
    def evidence_by_id(self) -> dict[str, EvidenceItem]:
        return {e.id: e for e in self.evidence}

    @property
    def verdict(self) -> str:
        if self.task.status.value != "done":
            return f"Incomplete ({self.task.status.value})"
        return "Issues found" if self.findings else "No issues found"


def build_task_report(
    *,
    project: str,
    generated_at: str,
    task: TaskRecord,
    steps: list[StepRecord],
    findings: list[Finding],
    evidence: list[EvidenceItem],
) -> TaskReport:
    sev = Counter(f.severity.value for f in findings)
    status = Counter(f.status.value for f in findings)
    counts = ReportCounts(
        steps=len(steps),
        steps_failed=sum(1 for s in steps if not s.ok and s.decision != "deny"),
        steps_denied=sum(1 for s in steps if s.decision == "deny"),
        findings=len(findings),
        by_severity={s.value: sev.get(s.value, 0) for s in Severity},
        by_status={v.value: status.get(v.value, 0) for v in Verification},
        evidence=len(evidence),
        screenshots=sum(1 for e in evidence if e.kind == "screenshot"),
    )
    order = {s: i for i, s in enumerate(Severity)}
    return TaskReport(
        project=project,
        generated_at=generated_at,
        task=task,
        steps=steps,
        findings=sorted(findings, key=lambda f: order[f.severity]),
        evidence=evidence,
        counts=counts,
    )
