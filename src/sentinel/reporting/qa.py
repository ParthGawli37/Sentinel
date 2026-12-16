"""QA run report (one batch of test-case runs) and the Excel export of cases and results.

Built only from stored case, run and finding records (CLAUDE.md rule 6).
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from sentinel.history.cases import CaseRun, Recheck, RunStatus, TestCase
from sentinel.reporting.findings import Finding
from sentinel.reporting.model import OUTCOME_COLORS, SEVERITY_COLORS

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


class StatusBar(BaseModel):
    status: str
    value: int
    share: float
    color: str


class QaReport(BaseModel):
    project: str
    batch: str
    generated_at: str
    rows: list[QaRow]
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
) -> QaReport:
    rows = [
        QaRow(case=cases[r.case_id], run=r, findings=findings_by_task.get(r.task_id, []))
        for r in runs
        if r.case_id in cases
    ]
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
        rows=sorted(rows, key=lambda r: r.case.seq),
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


def write_excel(path: Path, cases: list[TestCase], report: QaReport | None = None) -> Path:
    """A test scenarios sheet (TS IDs) and a test cases sheet (TC IDs, with the TS ID of
    each case), plus a results sheet for one QA run when given."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    head_font = Font(bold=True, color="FFFFFF")
    head_fill = PatternFill("solid", fgColor="0F1B2D")
    wrap = Alignment(wrap_text=True, vertical="top")

    def sheet(ws: Any, header: list[str], rows: list[list[str]], widths: list[int]) -> None:
        ws.append(header)
        for cell in ws[1]:
            cell.font = head_font
            cell.fill = head_fill
        for row in rows:
            ws.append(row)
        for col, width in enumerate(widths, start=1):
            ws.column_dimensions[chr(64 + col)].width = width
        for row in ws.iter_rows(min_row=2):
            for cell in row:
                cell.alignment = wrap
        ws.freeze_panes = "A2"

    ts = scenario_ids(cases)
    first = wb.active or wb.create_sheet()
    first.title = "Test scenarios"
    sheet(
        first,
        ["TS ID", "Test scenario", "Test cases", "Case IDs", "Highest priority"],
        [
            [
                tid, name, str(len(group)), ", ".join(c.id for c in group),
                next((p for p in PRIORITIES if any(c.priority.value == p for c in group)), ""),
            ]
            for name, tid in ts.items()
            for group in [[c for c in cases if _scenario(c) == name]]
        ],
        [8, 44, 12, 40, 16],
    )  # fmt: skip
    ws = wb.create_sheet("Test cases")
    sheet(
        ws,
        [
            "TC ID", "TS ID", "Test scenario", "Title", "Priority", "Preconditions", "Steps",
            "Expected", "Data", "Status",
        ],
        [
            [
                c.id, ts[_scenario(c)], _scenario(c), c.title, c.priority.value, c.preconditions,
                "\n".join(f"{i}. {s}" for i, s in enumerate(c.steps, 1)),
                c.expected, c.data, c.status.value,
            ]
            for c in cases
        ],
        [8, 8, 30, 40, 10, 24, 60, 40, 24, 10],
    )  # fmt: skip
    if report is not None:
        res = wb.create_sheet(f"Results {report.batch[-8:]}")
        fills = {k: PatternFill("solid", fgColor=v.lstrip("#")) for k, v in STATUS_COLORS.items()}
        sheet(
            res,
            ["Case", "Title", "Priority", "Result", "Actual", "Re-check", "Findings", "Task"],
            [
                [
                    r.case.id, r.case.title, r.case.priority.value, r.run.status.value,
                    r.run.actual, r.run.recheck.value, ", ".join(f.id for f in r.findings),
                    r.run.task_id,
                ]
                for r in report.rows
            ],
            [8, 40, 10, 10, 50, 16, 24, 20],
        )  # fmt: skip
        for row in res.iter_rows(min_row=2, min_col=4, max_col=4):
            for cell in row:
                fill = fills.get(str(cell.value))
                if fill is not None:
                    cell.fill = fill
                    cell.font = Font(bold=True, color="FFFFFF")
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


def write_word(path: Path, cases: list[TestCase], project: str) -> Path:
    """A test case specification document (.docx): cases grouped by scenario."""
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    doc.add_heading(f"Test case specification: {project}", level=0)
    counts = Counter(c.priority.value for c in cases)
    doc.add_paragraph(
        f"{len(cases)} test cases ("
        + ", ".join(f"{counts.get(p, 0)} {p}" for p in PRIORITIES)
        + " priority). Generated by Sentinel from its stored test case records."
    )
    ts = scenario_ids(cases)
    groups: dict[str, list[TestCase]] = {}
    for c in cases:
        groups.setdefault(_scenario(c), []).append(c)
    for scenario, items in groups.items():
        doc.add_heading(f"{ts[scenario]}  {scenario}", level=1)
        for c in items:
            doc.add_heading(f"{c.id}  {c.title}", level=2)
            table = doc.add_table(rows=0, cols=2)
            table.style = "Light Grid Accent 1"
            rows = [
                ("Priority", c.priority.value),
                ("Status", c.status.value),
                ("Preconditions", c.preconditions or "-"),
                ("Steps", "\n".join(f"{i}. {s}" for i, s in enumerate(c.steps, 1))),
                ("Expected result", c.expected),
                ("Test data", c.data or "-"),
            ]
            for key, value in rows:
                cells = table.add_row().cells
                cells[0].text = key
                cells[1].text = value
                for run in cells[0].paragraphs[0].runs:
                    run.bold = True
                    run.font.size = Pt(10)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))
    return path
