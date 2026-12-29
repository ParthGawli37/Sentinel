"""Professional QA documents filled into saved templates (ADR-017).

The layout lives in two template files kept in ``<SENTINEL_HOME>/templates``:
``qa-workbook.xlsx`` and ``qa-document.docx``. Sentinel writes default ones the first time;
a team can restyle them (logo, colours, wording) and Sentinel only fills in the data:

- ``{{name}}`` anywhere (a cell, a paragraph) becomes a document field, e.g. ``{{project}}``.
- A table row (Excel or Word) holding ``{{tc.xxx}}`` tokens is the template row of a list:
  it is repeated once per test case. Prefixes: ``ts`` scenarios, ``tc`` cases, ``bug``
  defects, ``mod`` modules.

Built only from stored records (CLAUDE.md rule 6).
"""

from __future__ import annotations

import contextlib
import copy
import re
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast

from pydantic import BaseModel

from sentinel.history.case_import import RESULT_HEADS
from sentinel.history.cases import CaseRun, TestCase
from sentinel.reporting.findings import Finding
from sentinel.reporting.places import Place
from sentinel.reporting.word_page import WordPage
from sentinel.workspace.knowledge import Workflow

EXCEL_TEMPLATE = "qa-workbook.xlsx"
WORD_TEMPLATE = "qa-document.docx"

_TOKEN = re.compile(r"\{\{\s*([a-z_]+)(?:\.([a-z_]+))?\s*\}\}")
_NEGATIVE = re.compile(
    r"\b(invalid|wrong|empty|blank|missing|without|no |not |incorrect|error|fail|reject|"
    r"duplicate|exceed|too long|too short|special char|unauthori[sz]ed|denied|negative|"
    r"mismatch|expired|locked|cannot|can't|boundary)",
    re.IGNORECASE,
)
TO_CONFIRM = "To be confirmed"  # what nobody said yet; shown in yellow in a Word document
STATUS_LABELS = {"passed": "Pass", "failed": "Fail", "blocked": "Blocked", "error": "Blocked"}


class CaseLine(BaseModel):
    """One case under its page in the Excel and Word files."""

    case: str
    title: str
    status: str
    expected: str = ""
    actual: str = ""
    defect: str = ""
    png: bytes = b""  # the screen, when it did not pass


class PageCases(BaseModel):
    """The cases of one page. Pages of a module follow each other."""

    module: str
    page: str
    lines: list[CaseLine]


class QaDocData(BaseModel):
    """Everything a QA document shows: single fields and the rows of each list."""

    fields: dict[str, str]
    tables: dict[str, list[dict[str, str]]]
    pages: list[PageCases] = []

    @property
    def shots(self) -> list[tuple[PageCases, CaseLine]]:
        return [(p, x) for p in self.pages for x in p.lines if x.png]


def case_type(case: TestCase) -> str:
    text = f"{case.scenario} {case.title} {case.expected}"
    return "Negative" if _NEGATIVE.search(text) else "Positive"


def build_doc_data(
    *,
    project: str,
    url: str,
    generated_at: str,
    cases: list[TestCase],
    runs: list[CaseRun],
    findings: list[Finding],
    workflows: list[Workflow],
    places: dict[str, Place],
) -> QaDocData:
    from sentinel.reporting.qa import scenario_ids  # same TS IDs as everywhere else

    ts = scenario_ids(cases)
    latest: dict[str, CaseRun] = {}
    for r in sorted(runs, key=lambda r: r.created_at):
        latest[r.case_id] = r
    bug_ids = {f.id: f.code for f in findings}
    bugs_by_task: dict[str, list[str]] = {}
    for f in findings:
        bugs_by_task.setdefault(f.task_id, []).append(bug_ids[f.id])
    case_by_task = {r.task_id: r.case_id for r in runs}

    def scenario(c: TestCase) -> str:
        return c.scenario or c.area or "General"

    tc_rows: list[dict[str, str]] = []
    for c in cases:
        run = latest.get(c.id)
        tc_rows.append(
            {
                "id": c.id,
                "ts": ts[scenario(c)],
                "module": places[c.id].module,
                "scenario": scenario(c),
                "title": c.title,
                "type": case_type(c),
                "priority": c.priority.value.title(),
                "preconditions": c.preconditions or "-",
                "steps": "\n".join(f"{i}. {s}" for i, s in enumerate(c.steps, 1)),
                "data": c.data or "-",
                "expected": c.expected,
                "actual": " ".join(run.actual.split())[:500] if run else "",
                "status": STATUS_LABELS.get(run.status.value, "Not run") if run else "Not run",
                "executed": run.created_at[:10] if run else "",
                "defect": ", ".join(bugs_by_task.get(run.task_id, [])) if run else "",
                "remarks": f"Re-check: {run.recheck.value}" if run and run.recheck.value else "",
            }
        )
    order = {"High": 0, "Medium": 1, "Low": 2}
    ts_rows: list[dict[str, str]] = []
    for name, tid in ts.items():
        group = [r for r in tc_rows if r["ts"] == tid]
        kinds = sorted({r["type"] for r in group})
        ts_rows.append(
            {
                "id": tid,
                "module": ", ".join(dict.fromkeys(r["module"] for r in group)),
                "scenario": name,
                "type": " and ".join(kinds),
                "count": str(len(group)),
                "cases": ", ".join(r["id"] for r in group),
                "priority": min((r["priority"] for r in group), key=lambda p: order.get(p, 9)),
            }
        )
    bug_rows = [
        {
            "id": bug_ids[f.id],
            "title": f.title,
            "severity": f.severity.value.title(),
            "status": f.status.value.title(),
            "case": case_by_task.get(f.task_id, "-"),
            "description": f.description,
            "expected": f.expected,
            "actual": f.actual,
            "page": f.url or "-",
            "date": f.created_at[:10],
            "ref": f.id,
        }
        for f in findings
        if not f.same_as  # a bug seen again is one row (ADR-044)
    ]
    mod_rows = [
        {
            "name": w.module,
            "purpose": w.purpose or "-",
            "page": w.url or "-",
            "tabs": ", ".join(w.tabs) or "-",
            "fields": ", ".join(w.fields) or "-",
            "steps": "\n".join(f"{i}. {s}" for i, s in enumerate(w.steps, 1)) or "-",
        }
        for w in workflows
    ]
    status = Counter(r["status"] for r in tc_rows)
    prio = Counter(r["priority"] for r in tc_rows)
    executed = status["Pass"] + status["Fail"]
    modules = sorted({r["module"] for r in tc_rows} | {m["name"] for m in mod_rows})
    date = generated_at[:10]
    fields = {
        "project": project,
        "url": url or "-",
        "date": date,
        "generated": generated_at[:16].replace("T", " "),
        "doc_id": f"QA-{project.upper()}-{date.replace('-', '')}",
        "version": "1.0",
        "author": "Sentinel (QA agent)",
        "modules": ", ".join(modules) or "-",
        "n_modules": str(len(modules)),
        "n_scenarios": str(len(ts_rows)),
        "n_cases": str(len(tc_rows)),
        "n_positive": str(sum(r["type"] == "Positive" for r in tc_rows)),
        "n_negative": str(sum(r["type"] == "Negative" for r in tc_rows)),
        "n_high": str(prio["High"]),
        "n_medium": str(prio["Medium"]),
        "n_low": str(prio["Low"]),
        "n_pass": str(status["Pass"]),
        "n_fail": str(status["Fail"]),
        "n_blocked": str(status["Blocked"]),
        "n_not_run": str(status["Not run"]),
        "n_executed": str(len(tc_rows) - status["Not run"]),
        "pass_rate": f"{status['Pass'] / executed:.0%}" if executed else "-",
        "n_bugs": str(len(bug_rows)),
    }
    return QaDocData(
        fields=fields, tables={"ts": ts_rows, "tc": tc_rows, "bug": bug_rows, "mod": mod_rows}
    )


def _fill_text(text: str, data: QaDocData, row: dict[str, str] | None = None) -> str:
    def sub(m: re.Match[str]) -> str:
        head, key = m.group(1), m.group(2)
        if key is None:
            return data.fields.get(head, "")
        return (row or {}).get(key, "")

    return _TOKEN.sub(sub, text)


def _row_prefix(texts: list[str]) -> str:
    for text in texts:
        for m in _TOKEN.finditer(text):
            if m.group(2) is not None:
                return m.group(1)
    return ""


# -- Excel ---------------------------------------------------------------------------------
def fill_excel(template: Path, out: Path, data: QaDocData) -> Path:
    from openpyxl import load_workbook

    wb = load_workbook(template)
    for ws in wb.worksheets:
        tpl_row = 0
        prefix = ""
        for row in ws.iter_rows():
            texts = [c.value for c in row if isinstance(c.value, str)]
            p = _row_prefix(texts)
            if p:
                tpl_row, prefix = row[0].row, p
                break
        # single fields everywhere outside the template row
        for row in ws.iter_rows():
            for found in row:
                cell: Any = found
                if isinstance(cell.value, str) and cell.row != tpl_row and "{{" in cell.value:
                    cell.value = _fill_text(cell.value, data)
        if not tpl_row:
            continue
        items = data.tables.get(prefix, [])
        width = ws.max_column
        template_cells = [ws.cell(row=tpl_row, column=c) for c in range(1, width + 1)]
        styles = [copy.copy(c._style) for c in template_cells]  # pyright: ignore[reportPrivateUsage]
        values = [c.value for c in template_cells]
        dims: Any = ws.row_dimensions
        height = dims[tpl_row].height
        for i, item in enumerate(items):
            r = tpl_row + i
            for col in range(1, width + 1):
                target: Any = ws.cell(row=r, column=col)
                v = values[col - 1]
                target.value = _fill_text(v, data, item) if isinstance(v, str) else v
                target._style = copy.copy(styles[col - 1])
            dims[r].height = height
        if not items:
            for col in range(1, width + 1):
                blank: Any = ws.cell(row=tpl_row, column=col)
                blank.value = None
    if data.pages:
        _module_sheets(wb, data.pages)
    if data.shots:
        _shot_sheet(wb, data.shots)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    return out


_LINE_SHARES = (0.08, 0.24, 0.08, 0.25, 0.25, 0.1)
_FILLS = {"Pass": "C6EFCE", "Fail": "FFC7CE", "Blocked": "FFEB9C", "Not run": "EDEDED"}
OVERVIEW_SHEET = "Modules and Pages"


def _line_texts(x: CaseLine) -> tuple[str, ...]:
    return (x.case, x.title, x.status, x.expected, x.actual, x.defect)


def _counted(lines: list[CaseLine]) -> str:
    count = Counter(x.status for x in lines)
    names = {"Pass": "passed", "Fail": "failed", "Blocked": "blocked", "Not run": "not run"}
    return ", ".join(f"{count[k]} {name}" for k, name in names.items() if count[k])


def _sheet_name(wb: Any, name: str) -> str:
    """A name Excel takes: 31 letters, none of []:*?/\\, not used yet."""
    base = re.sub(r"[\[\]:*?/\\]", " ", name).strip(" '")[:27] or "Module"
    taken = {n.lower() for n in wb.sheetnames}
    if base.lower() not in taken:
        return base
    return next(f"{base} {n}" for n in range(2, 1000) if f"{base} {n}".lower() not in taken)


def _module_sheets(wb: Any, pages: list[PageCases]) -> None:
    """An overview, then one sheet for each module with its pages one under the other.
    Sheets of their own, so they also work with a template the team restyled."""
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.worksheet.hyperlink import Hyperlink

    line = Side(style="thin", color="A6A6A6")
    box = Border(left=line, right=line, top=line, bottom=line)
    wrap = Alignment(wrap_text=True, vertical="top")

    def put(ws: Any, row: int, texts: Sequence[str | int], *, head: bool = False) -> None:
        for col, text in enumerate(texts, 1):
            cell = ws.cell(row=row, column=col, value=text)
            if isinstance(text, str):
                cell.data_type = "s"  # page text is never a formula
            cell.border, cell.alignment = box, wrap
            if head:
                cell.font = Font(name="Calibri", bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor="1F3864")
            elif text in _FILLS:
                cell.fill = PatternFill("solid", fgColor=_FILLS[str(text)])

    def widths(ws: Any, sizes: Sequence[int]) -> None:
        for col, size in zip("ABCDEFG", sizes, strict=False):
            ws.column_dimensions[col].width = size
        ws.sheet_view.showGridLines = False
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True

    over = wb.create_sheet(_sheet_name(wb, OVERVIEW_SHEET))
    widths(over, (26, 30, 10, 10, 10, 10, 10))
    put(over, 1, ("Module", "Page", "Cases", *_FILLS), head=True)
    over.freeze_panes = "A2"
    sheets: dict[str, Any] = {}
    at: dict[str, int] = {}
    for n, p in enumerate(pages, 2):
        count = Counter(x.status for x in p.lines)
        put(over, n, (p.module, p.page or p.module, len(p.lines), *(count[k] for k in _FILLS)))
        if p.module not in sheets:
            ws = sheets[p.module] = wb.create_sheet(_sheet_name(wb, p.module))
            widths(ws, (10, 40, 11, 44, 44, 14))
            ws["A1"].value, ws["A1"].font = (
                p.module,
                Font(name="Calibri", bold=True, size=16, color="1F3864"),
            )
            ws["A1"].data_type = "s"
            at[p.module] = 3
        ws, row = sheets[p.module], at[p.module]
        link = over.cell(row=n, column=1)
        name = ws.title.replace("'", "''")
        link.hyperlink = Hyperlink(ref=link.coordinate, location=f"'{name}'!A{row}")
        link.font = Font(name="Calibri", color="0563C1", underline="single")
        title = ws.cell(row=row, column=1, value=f"{p.page or p.module} ({_counted(p.lines)})")
        title.font, title.data_type = Font(name="Calibri", bold=True, size=13, color="1F3864"), "s"
        put(ws, row + 1, RESULT_HEADS, head=True)
        for i, x in enumerate(p.lines, row + 2):
            put(ws, i, _line_texts(x))
        at[p.module] = row + 3 + len(p.lines)


SHOT_SHEET = "Failure Screenshots"
SHOT_WIDTH = 640  # pixels in the sheet; the picture itself stays whole


def _shot_sheet(wb: Any, shots: list[tuple[PageCases, CaseLine]]) -> None:
    """One row per case that did not pass, with its screen. A sheet of its own, so it also
    works with a template the team restyled."""
    from io import BytesIO

    from openpyxl.drawing.image import Image
    from openpyxl.styles import Alignment, Font

    class Png(Image):
        """openpyxl asks Pillow for the size only; a PNG says it in its first bytes."""

        def __init__(self, png: bytes) -> None:
            self._png = png
            self.ref = BytesIO(png)
            self.format = "png"
            wide, high = (int.from_bytes(png[i : i + 4], "big") for i in (16, 20))
            self.width = min(wide, SHOT_WIDTH)
            self.height = round(high * self.width / wide)
            self.anchor = "A1"

        def _data(self) -> bytes:
            return self._png

    ws = wb.create_sheet(SHOT_SHEET)
    ws.append(["Module", "Page", "Case", "Title", "Result", "Actual Result", "Screen"])
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for col, size in zip("ABCDEFG", (18, 18, 10, 36, 10, 44, SHOT_WIDTH / 7 + 2), strict=True):
        ws.column_dimensions[col].width = size
    ws.freeze_panes = "A2"
    for row, (at, s) in enumerate(shots, 2):
        for col, text in enumerate((at.module, at.page, s.case, s.title, s.status, s.actual), 1):
            cell = ws.cell(row=row, column=col, value=text)
            cell.data_type = "s"  # page text is never a formula
            cell.alignment = Alignment(wrap_text=True, vertical="top")
        picture = Png(s.png)
        ws.add_image(picture, f"G{row}")
        ws.row_dimensions[row].height = min(picture.height * 0.75 + 6, 409)


def make_excel_template(path: Path) -> Path:
    """The default QA workbook: cover, summary (live formulas), modules, scenarios, cases
    and defects, styled the way a QA team hands it over."""
    from openpyxl import Workbook
    from openpyxl.formatting import rule as cf_rule
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    cell_is: Any = cast(Any, cf_rule).CellIsRule
    navy, light, grey = "1F3864", "D9E2F3", "F2F2F2"
    thin = Side(style="thin", color="A6A6A6")
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    head_font = Font(name="Calibri", bold=True, color="FFFFFF", size=11)
    head_fill = PatternFill("solid", fgColor=navy)
    title_font = Font(name="Calibri", bold=True, size=16, color=navy)
    sub_font = Font(name="Calibri", italic=True, size=10, color="595959")
    wrap = Alignment(wrap_text=True, vertical="top")
    center = Alignment(horizontal="center", vertical="top", wrap_text=True)
    last = 5000

    wb = Workbook()

    # Cover
    cover = wb.active or wb.create_sheet()
    cover.title = "Cover"
    cover.sheet_view.showGridLines = False
    cover["B2"] = "Test Scenarios and Test Cases"
    cover["B2"].font = Font(name="Calibri", bold=True, size=22, color=navy)
    cover["B3"] = "{{project}}"
    cover["B3"].font = Font(name="Calibri", bold=True, size=14, color="404040")
    info = [
        ("Document ID", "{{doc_id}}"),
        ("Application", "{{project}}"),
        ("Application URL", "{{url}}"),
        ("Version", "{{version}}"),
        ("Date", "{{date}}"),
        ("Prepared by", "{{author}}"),
        ("Modules in scope", "{{modules}}"),
        ("Document status", "Draft for review"),
    ]
    for i, (label, value) in enumerate(info, start=5):
        a, b = cover.cell(row=i, column=2, value=label), cover.cell(row=i, column=3, value=value)
        a.font, a.fill, a.border, a.alignment = (
            Font(bold=True),
            PatternFill("solid", fgColor=light),
            box,
            wrap,
        )
        b.border, b.alignment = box, wrap
    cover.cell(row=15, column=2, value="Revision history").font = Font(
        bold=True, size=12, color=navy
    )
    for col, text in enumerate(["Version", "Date", "Description", "Author"], start=2):
        c = cover.cell(row=16, column=col, value=text)
        c.font, c.fill, c.border = head_font, head_fill, box
    for col, text in enumerate(
        ["{{version}}", "{{date}}", "Generated from Sentinel's test records", "{{author}}"], start=2
    ):
        c = cover.cell(row=17, column=col, value=text)
        c.border, c.alignment = box, wrap
    cover.column_dimensions["A"].width = 3
    cover.column_dimensions["B"].width = 24
    cover.column_dimensions["C"].width = 60
    cover.column_dimensions["D"].width = 40
    cover.column_dimensions["E"].width = 22

    def table_sheet(
        title: str,
        heading: str,
        columns: list[tuple[str, str, int]],
        prefix: str,
    ) -> Any:
        ws = wb.create_sheet(title)
        ws.sheet_view.showGridLines = False
        ws["A1"] = heading
        ws["A1"].font = title_font
        ws["A2"] = "{{project}} · {{doc_id}} · generated {{generated}}"
        ws["A2"].font = sub_font
        for col, (name, key, width) in enumerate(columns, start=1):
            h = ws.cell(row=4, column=col, value=name)
            h.font, h.fill, h.border, h.alignment = head_font, head_fill, box, center
            t = ws.cell(row=5, column=col, value=f"{{{{{prefix}.{key}}}}}")
            t.border, t.alignment = box, wrap
            if col == 1:
                t.font = Font(bold=True, color=navy)
            ws.column_dimensions[get_column_letter(col)].width = width
        ws.row_dimensions[4].height = 30
        ws.freeze_panes = "B5"
        ws.auto_filter.ref = f"A4:{get_column_letter(len(columns))}{last}"
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.print_title_rows = "4:4"
        return ws

    # Summary (formulas read the Test Cases sheet, so edits in Excel update it)
    summ = wb.create_sheet("Summary")
    summ.sheet_view.showGridLines = False
    summ["B2"] = "Test Summary"
    summ["B2"].font = title_font
    summ["B3"] = "{{project}} · {{doc_id}}"
    summ["B3"].font = sub_font
    tc = "'Test Cases'!"
    metrics = [
        ("Modules covered", "={{n_modules}}"),
        ("Test scenarios", f"=COUNTA('Test Scenarios'!A5:A{last})"),
        ("Test cases", f"=COUNTA({tc}A5:A{last})"),
        ("Positive cases", f'=COUNTIF({tc}F5:F{last},"Positive")'),
        ("Negative cases", f'=COUNTIF({tc}F5:F{last},"Negative")'),
        ("High priority", f'=COUNTIF({tc}G5:G{last},"High")'),
        ("Medium priority", f'=COUNTIF({tc}G5:G{last},"Medium")'),
        ("Low priority", f'=COUNTIF({tc}G5:G{last},"Low")'),
        ("Passed", f'=COUNTIF({tc}M5:M{last},"Pass")'),
        ("Failed", f'=COUNTIF({tc}M5:M{last},"Fail")'),
        ("Blocked", f'=COUNTIF({tc}M5:M{last},"Blocked")'),
        ("Not run", f'=COUNTIF({tc}M5:M{last},"Not run")'),
        ("Pass rate (of executed)", "=IFERROR(C13/(C13+C14),0)"),
        ("Defects logged", f"=COUNTA(Defects!A5:A{last})"),
    ]
    for col, text in ((2, "Metric"), (3, "Value")):
        c = summ.cell(row=4, column=col, value=text)
        c.font, c.fill, c.border, c.alignment = head_font, head_fill, box, center
    for i, (label, formula) in enumerate(metrics, start=5):
        a = summ.cell(row=i, column=2, value=label)
        b = summ.cell(row=i, column=3, value=formula)
        a.border, b.border = box, box
        a.fill = PatternFill("solid", fgColor=grey if i % 2 else "FFFFFF")
        b.alignment = Alignment(horizontal="center")
    summ.cell(row=17, column=3).number_format = "0%"
    summ.column_dimensions["A"].width = 3
    summ.column_dimensions["B"].width = 30
    summ.column_dimensions["C"].width = 16

    table_sheet(
        "Modules",
        "Modules and Workflows",
        [
            ("Module", "name", 18), ("Purpose", "purpose", 40), ("Page", "page", 40),
            ("Tabs / sub-pages", "tabs", 30), ("Key fields", "fields", 36),
            ("Daily workflow", "steps", 60),
        ],
        "mod",
    )  # fmt: skip
    table_sheet(
        "Test Scenarios",
        "Test Scenarios",
        [
            ("TS ID", "id", 9), ("Module", "module", 16), ("Test Scenario", "scenario", 44),
            ("Coverage", "type", 20), ("No. of TCs", "count", 11), ("Test Cases", "cases", 30),
            ("Priority", "priority", 11),
        ],
        "ts",
    )  # fmt: skip
    cases = table_sheet(
        "Test Cases",
        "Test Cases",
        [
            ("TC ID", "id", 9), ("TS ID", "ts", 9), ("Module", "module", 14),
            ("Test Scenario", "scenario", 26), ("Test Case Title", "title", 36),
            ("Type", "type", 10), ("Priority", "priority", 10),
            ("Preconditions", "preconditions", 26), ("Test Steps", "steps", 52),
            ("Test Data", "data", 22), ("Expected Result", "expected", 36),
            ("Actual Result", "actual", 36), ("Status", "status", 11),
            ("Executed On", "executed", 12), ("Defect ID", "defect", 12),
            ("Remarks", "remarks", 24),
        ],
        "tc",
    )  # fmt: skip
    status_list = DataValidation(type="list", formula1='"Pass,Fail,Blocked,Not run"')
    cases.add_data_validation(status_list)
    cast(Any, status_list).add(f"M5:M{last}")
    cases_cf: Any = cases.conditional_formatting
    fills = {"Pass": "C6EFCE", "Fail": "FFC7CE", "Blocked": "FFEB9C", "Not run": "EDEDED"}
    for value, color in fills.items():
        cases_cf.add(
            f"M5:M{last}",
            cell_is(
                operator="equal", formula=[f'"{value}"'], fill=PatternFill("solid", fgColor=color)
            ),
        )
    bugs = table_sheet(
        "Defects",
        "Defect Log",
        [
            ("Bug ID", "id", 10), ("Title", "title", 36), ("Severity", "severity", 11),
            ("Status", "status", 12), ("Linked TC", "case", 11),
            ("Description / Steps", "description", 48), ("Expected", "expected", 30),
            ("Actual", "actual", 30), ("Page", "page", 36), ("Reported On", "date", 12),
            ("Sentinel ref", "ref", 18),
        ],
        "bug",
    )  # fmt: skip
    bugs_cf: Any = bugs.conditional_formatting
    sev = {"Critical": "FF9999", "High": "FFC7CE", "Medium": "FFEB9C", "Low": "DDEBF7"}
    for value, color in sev.items():
        bugs_cf.add(
            f"C5:C{last}",
            cell_is(
                operator="equal", formula=[f'"{value}"'], fill=PatternFill("solid", fgColor=color)
            ),
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


# -- Word ----------------------------------------------------------------------------------
def _replace_in_paragraph(paragraph: Any, data: QaDocData, row: dict[str, str] | None) -> None:
    text = "".join(r.text for r in paragraph.runs)
    if "{{" not in text:
        return
    filled = _fill_text(text, data, row)
    runs = [r for r in paragraph.runs if r.text]  # an empty first run has no style of its own
    runs[0].text = filled
    for r in runs[1:]:
        r.text = ""


def fill_word(template: Path, out: Path, data: QaDocData) -> Path:
    from docx import Document
    from docx.enum.text import WD_COLOR_INDEX

    doc = Document(str(template))
    for table in list(doc.tables):
        owners = {_row_prefix([c.text for c in row.cells]) for row in table.rows}
        if len(table.rows) > 1 and len(owners) == 1 and "" not in owners:
            _repeat_table(table, data, owners.pop())  # every row is about one item
            continue
        tpl = None
        prefix = ""
        for row in table.rows:
            p = _row_prefix([c.text for c in row.cells])
            if p:
                tpl, prefix = row, p
                break
        if tpl is None:
            continue
        anchor: Any = tpl._tr  # pyright: ignore[reportPrivateUsage]
        for item in data.tables.get(prefix, []):
            new = copy.deepcopy(anchor)
            anchor.addprevious(new)
            from docx.table import _Row  # pyright: ignore[reportPrivateUsage]

            for cell in _Row(new, table).cells:
                for paragraph in cell.paragraphs:
                    _replace_in_paragraph(paragraph, data, item)
                    if "\n" in paragraph.text:
                        _split_lines(paragraph)
        anchor.getparent().remove(anchor)
    for paragraph in list(doc.paragraphs):  # a bullet with row tokens repeats like a table row
        prefix = _row_prefix([paragraph.text])
        if not prefix:
            continue
        start: Any = paragraph._p  # pyright: ignore[reportPrivateUsage]
        for item in data.tables.get(prefix, []):
            line = copy.deepcopy(start)
            start.addprevious(line)
            _replace_in_paragraph(type(paragraph)(line, paragraph._parent), data, item)  # pyright: ignore[reportPrivateUsage]
        start.getparent().remove(start)
    for paragraph in _all_paragraphs(doc):
        _replace_in_paragraph(paragraph, data, None)
        if TO_CONFIRM.lower() in paragraph.text.lower():
            for run in paragraph.runs:
                run.font.highlight_color = WD_COLOR_INDEX.YELLOW
    if data.pages:
        _module_pages(doc, data.pages)
    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out))
    return out


def _module_pages(doc: Any, pages: list[PageCases]) -> None:
    """Results by module and page, at the end of the document: a heading for each, a table
    of its cases, then the screens of those that did not pass."""
    from io import BytesIO

    from docx.oxml import OxmlElement  # pyright: ignore[reportUnknownVariableType]
    from docx.oxml.ns import qn
    from docx.shared import RGBColor

    paper = doc.sections[-1]
    room = paper.page_width - paper.left_margin - paper.right_margin
    doc.add_page_break()
    doc.add_heading("Results by module and page", level=1)
    module = ""
    for p in pages:
        if p.module != module:
            if module:  # every module starts on a page of its own
                doc.add_page_break()
            module = p.module
            doc.add_heading(module, level=2)
        doc.add_heading(f"{p.page or p.module} ({_counted(p.lines)})", level=3)
        grid = doc.add_table(rows=1, cols=len(RESULT_HEADS))
        with contextlib.suppress(KeyError):  # a restyled template may not have this style
            grid.style = "Table Grid"
        for cell, name in zip(grid.rows[0].cells, RESULT_HEADS, strict=True):
            cell.text = ""
            run = cell.paragraphs[0].add_run(name)
            run.bold, run.font.color.rgb = True, RGBColor(0xFF, 0xFF, 0xFF)
            cell.paragraphs[0].paragraph_format.keep_with_next = True  # never alone at the end
            shade = cast(Any, OxmlElement("w:shd"))
            shade.set(qn("w:val"), "clear")
            shade.set(qn("w:fill"), "1F3864")
            cell._tc.get_or_add_tcPr().append(shade)
        for line in p.lines:
            for cell, text in zip(grid.add_row().cells, _line_texts(line), strict=True):
                cell.text = text
        grid.autofit = False
        for column, share in zip(grid.columns, _LINE_SHARES, strict=True):
            column.width = int(room * share)
        for row in grid.rows:
            for cell, share in zip(row.cells, _LINE_SHARES, strict=True):
                cell.width = int(room * share)
        for line in p.lines:
            if line.png:
                doc.add_paragraph().add_run(f"Screen of {line.case}: {line.status}").bold = True
                doc.add_picture(BytesIO(line.png), width=int(room * 0.75))


def _repeat_table(table: Any, data: QaDocData, prefix: str) -> None:
    """One copy of the whole table per item, with an empty line between them."""
    from docx.oxml.ns import qn
    from docx.table import Table

    start = table._tbl
    for item in data.tables.get(prefix, []):
        new = copy.deepcopy(start)
        start.addprevious(new)
        start.addprevious(start.makeelement(qn("w:p"), {}))
        rows = list(Table(new, table._parent).rows)
        for at, row in enumerate(rows, 1):
            for cell in row.cells:
                for paragraph in cell.paragraphs:
                    paragraph.paragraph_format.keep_with_next = at < len(rows)  # on one page
                    _replace_in_paragraph(paragraph, data, item)
                    if "\n" in paragraph.text:
                        _split_lines(paragraph)
    start.getparent().remove(start)


def _split_lines(paragraph: Any) -> None:
    """Multi-line values (test steps) become line breaks inside the cell."""
    run = next(r for r in paragraph.runs if r.text)
    lines = run.text.split("\n")
    run.text = lines[0]
    for line in lines[1:]:
        run.add_break()
        run.add_text(line)


def _all_paragraphs(doc: Any) -> list[Any]:
    out = list(doc.paragraphs)
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                out.extend(cell.paragraphs)
    for section in doc.sections:
        out.extend(section.header.paragraphs)
        out.extend(section.footer.paragraphs)
    return out


def make_word_template(path: Path) -> Path:
    """The default QA document: title page, document control, scope and approach,
    summary, modules, scenarios, test cases, defects and sign-off."""
    page = WordPage(landscape=True)
    page.title(
        "Test Scenarios and Test Case Specification",
        "{{project}}",
        "Document {{doc_id}} · Version {{version}} · {{date}}",
    )
    page.heading("Document control")
    page.key_values(
        [
            ("Document ID", "{{doc_id}}"),
            ("Version", "{{version}}"),
            ("Date", "{{date}}"),
            ("Application", "{{project}}"),
            ("Application URL", "{{url}}"),
            ("Prepared by", "{{author}}"),
            ("Status", "Draft for review"),
        ],
        (6, 18),
    )

    page.heading("1. Introduction")
    page.text(
        "This document lists the test scenarios and test cases for {{project}}. It is the "
        "reference for planning, executing and reporting functional testing, and is kept "
        "up to date from the test records."
    )
    page.heading("1.1 Scope", 2)
    page.text("Modules in scope ({{n_modules}}): {{modules}}.")
    page.heading("1.2 Test approach", 2)
    page.bullets(
        "Each module's daily workflow is learnt first and written down.",
        "Every module gets positive cases (the happy path) and negative cases "
        "(validation, wrong or missing input, permissions), then edge cases.",
        "Priority: High = core business flow or data at risk; Medium = important but with "
        "a workaround; Low = cosmetic or rare.",
        "Every failure is re-checked by replaying the recorded steps; defects cite "
        "screenshots and page records as evidence.",
    )

    page.heading("2. Test summary")
    page.key_values(
        [
            ("Test scenarios", "{{n_scenarios}}"),
            ("Test cases", "{{n_cases}} ({{n_positive}} positive, {{n_negative}} negative)"),
            ("By priority", "{{n_high}} high · {{n_medium}} medium · {{n_low}} low"),
            ("Executed", "{{n_executed}} of {{n_cases}}"),
            ("Results", "{{n_pass}} passed · {{n_fail}} failed · {{n_blocked}} blocked · "
             "{{n_not_run}} not run"),
            ("Pass rate (of executed)", "{{pass_rate}}"),
            ("Defects logged", "{{n_bugs}}"),
        ],
        (6, 18),
    )  # fmt: skip

    page.heading("3. Modules and workflows")
    page.grid(
        ["Module", "Purpose", "Tabs / sub-pages", "Daily workflow"],
        ["{{mod.name}}", "{{mod.purpose}}", "{{mod.tabs}}", "{{mod.steps}}"],
        [3.5, 6.5, 5.5, 9.5],
    )

    page.heading("4. Test scenarios")
    page.grid(
        ["TS ID", "Module", "Test scenario", "Coverage", "Test cases", "Priority"],
        ["{{ts.id}}", "{{ts.module}}", "{{ts.scenario}}", "{{ts.type}}", "{{ts.cases}}",
         "{{ts.priority}}"],
        [2, 3.5, 8, 4, 5, 2.5],
    )  # fmt: skip

    page.heading("5. Test cases")
    page.grid(
        ["TC ID", "TS ID", "Title", "Type", "Priority", "Preconditions", "Test steps",
         "Expected result", "Status"],
        ["{{tc.id}}", "{{tc.ts}}", "{{tc.title}}", "{{tc.type}}", "{{tc.priority}}",
         "{{tc.preconditions}}", "{{tc.steps}}", "{{tc.expected}}", "{{tc.status}}"],
        [1.6, 1.6, 4, 1.8, 1.8, 3.2, 6.5, 4, 1.7],
    )  # fmt: skip

    page.heading("6. Defect log")
    page.grid(
        ["Bug ID", "Title", "Severity", "Status", "Linked TC", "Expected", "Actual"],
        ["{{bug.id}}", "{{bug.title}}", "{{bug.severity}}", "{{bug.status}}", "{{bug.case}}",
         "{{bug.expected}}", "{{bug.actual}}"],
        [2, 6, 2, 2.3, 2, 5.5, 5.5],
    )  # fmt: skip

    page.heading("7. Sign-off")
    signs = page.grid(["Role", "Name", "Signature", "Date"], None, [6, 7, 7, 5])
    for role in ("QA Lead", "Development Lead", "Product Owner"):
        signs.add_row().cells[0].text = role
    return page.save(path, "{{project}} · {{doc_id}} · Version {{version}} · Generated by Sentinel")


def templates(folder: Path) -> tuple[Path, Path]:
    """The workbook and document templates, written with the defaults when missing. A
    team can replace or restyle them; Sentinel only fills in the data."""
    excel, word = folder / EXCEL_TEMPLATE, folder / WORD_TEMPLATE
    if not excel.exists():
        make_excel_template(excel)
    if not word.exists():
        make_word_template(word)
    return excel, word
