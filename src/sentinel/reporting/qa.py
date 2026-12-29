"""QA run report (one batch of test-case runs) and the Excel export of cases and results.

Built only from stored case, run and finding records (CLAUDE.md rule 6).
"""

from __future__ import annotations

from collections import Counter

from pydantic import BaseModel

from sentinel.evidence.store import EvidenceItem
from sentinel.history.cases import CaseRun, Recheck, RunStatus, TestCase
from sentinel.reporting.findings import Finding
from sentinel.reporting.model import OUTCOME_COLORS, SEVERITY_COLORS, case_shot
from sentinel.reporting.places import Group, Place, Places, grouped

STATUS_COLORS = {
    RunStatus.PASSED.value: OUTCOME_COLORS["ok"],
    RunStatus.FAILED.value: OUTCOME_COLORS["problem"],
    RunStatus.BLOCKED.value: OUTCOME_COLORS["denied"],
    RunStatus.ERROR.value: SEVERITY_COLORS["low"],
}
PRIORITIES = ("high", "medium", "low")


class QaRow(BaseModel):
    case: TestCase
    run: CaseRun
    findings: list[Finding]
    place: Place = Place("General")
    shot: EvidenceItem | None = None  # the screen that shows the result


class StatusBar(BaseModel):
    status: str
    value: int
    share: float
    color: str


class ModuleRows(BaseModel):
    """One module of the report: its pages, each with its cases."""

    name: str
    pages: list[Group[QaRow]]

    def count(self, *statuses: str) -> int:
        return sum(r.run.status.value in statuses for p in self.pages for r in p.items)


class QaReport(BaseModel):
    project: str
    batch: str
    generated_at: str
    rows: list[QaRow]
    modules: list[ModuleRows]
    counts: dict[str, int]
    bars: list[StatusBar]
    pass_rate: float
    by_priority: dict[str, dict[str, int]]
    rechecks: dict[str, int]

    @property
    def verdict(self) -> str:
        bad = self.counts["failed"] + self.counts["blocked"] + self.counts["error"]
        return "All cases passed" if self.rows and not bad else f"{bad} case(s) need attention"


def build_qa_report(
    *,
    project: str,
    batch: str,
    generated_at: str,
    cases: dict[str, TestCase],
    runs: list[CaseRun],
    findings_by_task: dict[str, list[Finding]],
    evidence_by_task: dict[str, list[EvidenceItem]] | None = None,
    places: Places | None = None,
) -> QaReport:
    places = places or Places([])
    shots = evidence_by_task or {}
    rows = [
        QaRow(
            case=cases[r.case_id],
            run=r,
            findings=(found := findings_by_task.get(r.task_id, [])),
            place=places.of(cases[r.case_id], shots.get(r.task_id, [])),
            shot=case_shot(r.evidence_ids, found, shots.get(r.task_id, [])),
        )
        for r in runs
        if r.case_id in cases
    ]
    rows.sort(key=lambda r: r.case.seq)
    c = Counter(r.run.status.value for r in rows)
    counts = {s.value: c.get(s.value, 0) for s in RunStatus}
    total = len(rows)
    bars = [
        StatusBar(status=k, value=v, share=v / total if total else 0.0, color=STATUS_COLORS[k])
        for k, v in counts.items()
    ]
    executed = counts["passed"] + counts["failed"]
    by_priority = {
        p: {s.value: sum(1 for r in rows if r.case.priority.value == p and r.run.status is s)
            for s in RunStatus}
        for p in PRIORITIES
    }  # fmt: skip
    rc = Counter(r.run.recheck.value for r in rows if r.run.recheck is not Recheck.NONE)
    return QaReport(
        project=project,
        batch=batch,
        generated_at=generated_at,
        rows=rows,
        modules=[
            ModuleRows(name=name, pages=pages) for name, pages in grouped(rows, lambda r: r.place)
        ],
        counts=counts,
        bars=bars,
        pass_rate=counts["passed"] / executed if executed else 0.0,
        by_priority=by_priority,
        rechecks={k.value: rc.get(k.value, 0) for k in Recheck if k is not Recheck.NONE},
    )


def scenario_ids(cases: list[TestCase]) -> dict[str, str]:
    """TS-01, TS-02... for each scenario, in the order the cases first name it."""
    ids: dict[str, str] = {}
    for c in cases:
        name = _scenario(c)
        if name not in ids:
            ids[name] = f"TS-{len(ids) + 1:02d}"
    return ids


def _scenario(c: TestCase) -> str:
    return c.scenario or c.area or "General"
