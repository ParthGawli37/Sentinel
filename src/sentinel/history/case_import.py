"""Test cases a person already wrote, read from Excel, CSV or Word (ADR-019).

The columns are found by their headings, whatever the team calls them ("TC ID",
"Test Case ID", "Steps", "Test Steps", "Expected Result" ...), on any sheet or table.
Rows keep their file order, so the cases run in the order the person wrote them. Each
case remembers where it came from, so results can be written back into a copy of the
file next to the original.
"""

from __future__ import annotations

import csv
import json
import re
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from pydantic import BaseModel

from sentinel.core.errors import ConfigError, NotFoundError
from sentinel.history.cases import CaseRun, Priority, TestCase

FORMATS = (".xlsx", ".xlsm", ".csv", ".docx")

# Normalised heading (letters only, lower case) -> field.
HEADINGS: dict[str, str] = {
    **dict.fromkeys(
        ["tcid", "testcaseid", "caseid", "id", "tc", "testid", "tcno", "testcaseno", "tcref"],
        "tc_id",
    ),
    **dict.fromkeys(["tsid", "scenarioid", "testscenarioid", "tsno", "tsref"], "ts_id"),
    **dict.fromkeys(["scenario", "testscenario", "scenarioname", "testscenarioname"], "scenario"),
    **dict.fromkeys(["module", "feature", "area", "component", "modulename", "page"], "module"),
    **dict.fromkeys(
        [
            "title", "testcase", "testcasetitle", "testcasename", "testcasedescription",
            "description", "summary", "name", "objective", "testobjective", "testcasesummary",
        ],
        "title",
    ),
    **dict.fromkeys(
        ["steps", "teststeps", "stepstoreproduce", "procedure", "testprocedure", "actions",
         "stepstoexecute", "teststep"],
        "steps",
    ),
    **dict.fromkeys(
        ["expected", "expectedresult", "expectedresults", "expectedoutcome",
         "expectedbehaviour", "expectedbehavior", "expectedoutput"],
        "expected",
    ),
    **dict.fromkeys(
        ["precondition", "preconditions", "prerequisite", "prerequisites", "prereq"],
        "preconditions",
    ),
    **dict.fromkeys(["testdata", "data", "inputdata"], "data"),
    "priority": "priority",
}  # fmt: skip

RESULT_HEADINGS = {"status": "Status", "actual": "Actual Result", "executed": "Executed On"}
STATUS_LABELS = {"passed": "Pass", "failed": "Fail", "blocked": "Blocked", "error": "Blocked"}
_STEP_MARK = re.compile(r"^\s*(?:step\s*)?(?:\d+\s*[.):-]|[-*•])\s*", re.IGNORECASE)
_INLINE_STEPS = re.compile(r"\s+(?=\d+[.)]\s)")


class ImportedCase(BaseModel):
    title: str
    scenario: str
    area: str
    priority: Priority
    steps: list[str]
    expected: str
    preconditions: str = ""
    data: str = ""
    ref: dict[str, Any]  # file, sheet / table, row, header row, the file's own IDs


class ImportResult(BaseModel):
    file: str
    cases: list[ImportedCase]
    scenarios: list[str]


def _key(heading: object) -> str:
    return re.sub(r"[^a-z]", "", str(heading or "").lower())


def _columns(row: list[object]) -> dict[str, int]:
    found: dict[str, int] = {}
    for i, cell in enumerate(row):
        field = HEADINGS.get(_key(cell))
        if field and field not in found:
            found[field] = i
    return found


def _is_header(cols: dict[str, int]) -> bool:
    return (
        ("title" in cols or "steps" in cols)
        and ("expected" in cols or "steps" in cols)
        and (len(cols) >= 2)
    )


def _steps(text: str) -> list[str]:
    lines = [ln for ln in str(text or "").replace("\r", "\n").split("\n") if ln.strip()]
    if len(lines) == 1:
        lines = _INLINE_STEPS.split(lines[0])
    return [s for s in (_STEP_MARK.sub("", ln).strip() for ln in lines) if s]


def _priority(text: str) -> Priority:
    t = text.strip().lower()
    if t in ("high", "p1", "p0", "critical", "urgent", "1", "blocker", "highest"):
        return Priority.HIGH
    if t in ("low", "p3", "p4", "3", "4", "lowest", "trivial", "minor"):
        return Priority.LOW
    return Priority.MEDIUM


def _cell(row: list[object], cols: dict[str, int], field: str) -> str:
    i = cols.get(field)
    if i is None or i >= len(row) or row[i] is None:
        return ""
    value = row[i]
    if isinstance(value, datetime):
        return value.date().isoformat()
    return str(value).strip()


def _table_cases(
    rows: list[list[object]], where: str, file: Path, scenario_names: dict[str, str]
) -> list[ImportedCase]:
    """Cases from one sheet or table: the first heading row that names the columns."""
    out: list[ImportedCase] = []
    header = None
    cols: dict[str, int] = {}
    for n, row in enumerate(rows[:40]):
        cols = _columns(row)
        if _is_header(cols):
            header = n
            break
    if header is None:
        return out
    last_scenario = ""
    for n, row in enumerate(rows[header + 1 :], start=header + 1):
        title, steps_text = _cell(row, cols, "title"), _cell(row, cols, "steps")
        if not title and not steps_text:
            continue
        if "{{" in title or "{{" in steps_text:
            continue  # an unfilled Sentinel template row
        ts_id = _cell(row, cols, "ts_id")
        module = _cell(row, cols, "module")
        scenario = _cell(row, cols, "scenario") or scenario_names.get(ts_id.upper(), "") or module
        scenario = scenario or last_scenario or "General"  # merged cells: the one above
        last_scenario = scenario
        steps = _steps(steps_text) or [title]
        out.append(
            ImportedCase(
                title=title or steps[0][:80],
                scenario=scenario,
                area=module or scenario,
                priority=_priority(_cell(row, cols, "priority")),
                steps=steps,
                expected=_cell(row, cols, "expected") or "As described in the steps",
                preconditions=_cell(row, cols, "preconditions"),
                data=_cell(row, cols, "data"),
                ref={
                    "file": str(file),
                    "where": where,
                    "row": n,
                    "header": header,
                    "tc": _cell(row, cols, "tc_id"),
                    "ts": ts_id,
                },
            )
        )
    return out


def _scenario_sheet(rows: list[list[object]]) -> dict[str, str]:
    """A sheet of scenarios (TS ID and a name, no steps): TS ID -> scenario name."""
    for n, row in enumerate(rows[:40]):
        cols = _columns(row)
        if "ts_id" in cols and ("scenario" in cols or "title" in cols) and "steps" not in cols:
            name_col = "scenario" if "scenario" in cols else "title"
            out: dict[str, str] = {}
            for r in rows[n + 1 :]:
                ts, name = _cell(r, cols, "ts_id"), _cell(r, cols, name_col)
                if ts and name and "{{" not in ts:
                    out[ts.upper()] = name
            return out
    return {}


def read_cases(path: Path) -> ImportResult:
    """Read every test case in the file, in file order."""
    path = Path(str(path).strip().strip('"').strip("'")).expanduser()
    if not path.is_file():
        raise NotFoundError(f"No file at {path}. Give the full path, e.g. C:\\QA\\cases.xlsx")
    suffix = path.suffix.lower()
    if suffix == ".xls":
        raise ConfigError("Old .xls files are not supported: save it as .xlsx and try again.")
    if suffix not in FORMATS:
        raise ConfigError(f"Use an Excel (.xlsx), CSV or Word (.docx) file, not {suffix}.")
    tables = list(_tables(path))
    names: dict[str, str] = {}
    for _, rows in tables:
        names.update(_scenario_sheet(rows))
    cases = [c for where, rows in tables for c in _table_cases(rows, where, path, names)]
    if not cases:
        raise ConfigError(
            "No test cases found. The file needs a heading row with at least a title or "
            "steps column and an expected result column (e.g. TC ID | Title | Steps | "
            "Expected Result)."
        )
    scenarios = list(dict.fromkeys(c.scenario for c in cases))
    return ImportResult(file=str(path), cases=cases, scenarios=scenarios)


def _tables(path: Path) -> Iterable[tuple[str, list[list[object]]]]:
    suffix = path.suffix.lower()
    if suffix == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as f:
            yield "csv", [list(r) for r in csv.reader(f)]
    elif suffix == ".docx":
        from docx import Document

        doc: Any = Document(str(path))
        for t, table in enumerate(doc.tables):
            rows = [[c.text for c in row.cells] for row in table.rows]
            yield f"table {t + 1}", cast(list[list[object]], rows)
    else:
        from openpyxl import load_workbook

        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            for ws in wb.worksheets:
                yield ws.title, [list(r) for r in ws.iter_rows(values_only=True)]
        finally:
            wb.close()


# -- results back into a copy of the file --------------------------------------------
def results_path(source: Path) -> Path:
    return source.with_name(f"{source.stem} - Sentinel results{source.suffix}")


def write_results(
    source: Path, cases: list[TestCase], runs: dict[str, CaseRun], out: Path | None = None
) -> Path:
    """Copy ``source`` with Status, Actual Result and Executed On filled in for each
    imported case that ran. The original file is never changed."""
    out = out or results_path(source)
    rows: dict[tuple[str, int], dict[str, str]] = {}
    headers: dict[str, int] = {}
    for case in cases:
        ref: dict[str, Any] = json.loads(case.ref) if case.ref else {}
        run = runs.get(case.id)
        if not ref or "row" not in ref or Path(ref.get("file", "")) != source or run is None:
            continue  # cases the review added have no row in the file
        rows[(ref["where"], int(ref["row"]))] = {
            "status": STATUS_LABELS.get(run.status.value, run.status.value.title()),
            "actual": run.actual,
            "executed": run.created_at[:10],
        }
        headers[ref["where"]] = int(ref["header"])
    if not rows:
        raise NotFoundError("None of the cases from that file has run yet.")
    suffix = source.suffix.lower()
    if suffix == ".csv":
        _write_csv(source, out, rows, headers.get("csv", 0))
    elif suffix == ".docx":
        _write_docx(source, out, rows, headers)
    else:
        _write_xlsx(source, out, rows, headers)
    return out


def _result_columns(header: list[object], width: int) -> tuple[dict[str, int], list[str]]:
    """Existing result columns by heading, and the headings to add at the end."""
    have: dict[str, int] = {}
    for i, cell in enumerate(header):
        k = _key(cell)
        if k in ("status", "result", "teststatus", "passfail", "executionstatus"):
            have.setdefault("status", i)
        elif k in ("actual", "actualresult", "actualresults", "actualoutcome"):
            have.setdefault("actual", i)
        elif k in ("executedon", "executiondate", "dateexecuted", "testedon", "rundate"):
            have.setdefault("executed", i)
    add = [f for f in RESULT_HEADINGS if f not in have]
    for n, f in enumerate(add):
        have[f] = width + n
    return have, [RESULT_HEADINGS[f] for f in add]


def _write_xlsx(
    source: Path, out: Path, rows: dict[tuple[str, int], dict[str, str]], headers: dict[str, int]
) -> None:
    from openpyxl import load_workbook

    wb = load_workbook(source)
    for sheet, header_row in headers.items():
        ws: Any = wb[sheet]
        width = ws.max_column
        header = [ws.cell(row=header_row + 1, column=c + 1).value for c in range(width)]
        cols, added = _result_columns(header, width)
        style_from = ws.cell(row=header_row + 1, column=width)
        for n, title in enumerate(added):
            cell = ws.cell(row=header_row + 1, column=width + n + 1, value=title)
            if style_from.has_style:
                cell._style = style_from._style
        for (where, row), values in rows.items():
            if where != sheet:
                continue
            for field, value in values.items():
                ws.cell(row=row + 1, column=cols[field] + 1, value=value)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)


def _write_csv(
    source: Path, out: Path, rows: dict[tuple[str, int], dict[str, str]], header_row: int
) -> None:
    with source.open(encoding="utf-8-sig", newline="") as f:
        table = [list(r) for r in csv.reader(f)]
    width = max(len(r) for r in table)
    cols, added = _result_columns(cast(list[object], table[header_row]), width)
    table[header_row] += [""] * (width - len(table[header_row])) + added
    for (_, row), values in rows.items():
        line = table[row]
        line += [""] * (max(cols.values()) + 1 - len(line))
        for field, value in values.items():
            line[cols[field]] = value
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows(table)


def _write_docx(
    source: Path, out: Path, rows: dict[tuple[str, int], dict[str, str]], headers: dict[str, int]
) -> None:
    """Fill result columns a table already has; otherwise add a results table at the end."""
    from docx import Document

    doc: Any = Document(str(source))
    leftover: list[tuple[str, int, dict[str, str]]] = []
    for where, header_row in headers.items():
        table = doc.tables[int(where.split()[-1]) - 1]
        header = [c.text for c in table.rows[header_row].cells]
        cols, added = _result_columns(cast(list[object], header), len(header))
        for (w, row), values in rows.items():
            if w != where:
                continue
            first = table.rows[row].cells[0].text.strip()
            if added:
                leftover.append((first, row, values))
                continue
            for field, value in values.items():
                table.rows[row].cells[cols[field]].text = value
    if leftover:
        doc.add_heading("Sentinel results", level=1)
        results = doc.add_table(rows=1, cols=4)
        results.style = "Table Grid"
        for i, title in enumerate(("Test case", "Status", "Actual Result", "Executed On")):
            results.rows[0].cells[i].text = title
        for first, _row, values in leftover:
            cells = results.add_row().cells
            cells[0].text = first
            cells[1].text = values["status"]
            cells[2].text = values["actual"]
            cells[3].text = values["executed"]
    doc.save(str(out))
