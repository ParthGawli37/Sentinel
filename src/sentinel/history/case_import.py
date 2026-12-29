"""Test cases a person already wrote, read from Excel, CSV or Word (ADR-019).

The columns are found by their headings, whatever the team calls them ("TC ID",
"Test Case ID", "Steps", "Step Description", "Expected Result" ...), on any sheet or
table and any heading row; by meaning when the name is new, and by the model when the
rules find nothing. Workflow sheets (one step per row) become one case per workflow.
Rows keep their file order, so the cases run in the order the person wrote them. Each
case remembers where it came from, so results can be written back into a copy of the
file next to the original.
"""

from __future__ import annotations

import csv
import itertools
import json
import re
from collections.abc import Callable, Iterable
from datetime import datetime
from pathlib import Path
from typing import Any, cast

from pydantic import BaseModel

from sentinel.core.errors import ConfigError, NotFoundError, SentinelError
from sentinel.history.cases import CaseRun, Priority, TestCase

FORMATS = (".xlsx", ".xlsm", ".csv", ".docx")

# Normalised heading (letters only, lower case, "#" read as "no") -> field.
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
         "stepstoexecute", "teststep", "step"],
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
    **dict.fromkeys(
        ["no", "sno", "srno", "slno", "sn", "stepno", "stepnumber", "seq", "sequence", "number",
         "num", "stepid", "stepseq", "order"],
        "step_no",
    ),
    "priority": "priority",
}  # fmt: skip

# Headings matched by meaning when no exact name fits: the first rule whose word is in
# the heading wins ("Step Description" -> steps, "Workflow Name" -> title).
_SKIP = "skip"
_MEANING: list[tuple[str, tuple[str, ...]]] = [
    ("expected", ("expect", "outcome", "shouldsee", "verify", "verification", "checkpoint")),
    ("preconditions", ("precondition", "prereq", "prerequisite", "beforeyoustart")),
    (_SKIP, ("actual", "status", "result", "remark", "comment", "executed", "tester",
             "testedby", "date", "bug", "defect", "jira", "screenshot", "evidence", "owner",
             "assignee", "time", "duration", "note")),
    ("step_no", ("stepno", "stepnum", "stepid", "stepseq", "serial")),
    ("ts_id", ("scenarioid", "scenariono", "scenarioref", "tsid")),
    ("tc_id", ("caseid", "tcid", "testid", "caseno", "tcno", "caseref", "workflowid",
               "workflowno", "flowid", "flowno")),
    ("scenario", ("scenario",)),
    ("module", ("module", "feature", "area", "component", "menu", "section", "screen",
                "category", "page", "tab")),
    ("steps", ("step", "action", "procedure", "instruction", "navigation", "howto",
               "clickpath", "path", "whattodo")),
    ("title", ("workflow", "flow", "journey", "process", "usecase", "title", "name",
               "description", "objective", "purpose", "summary", "task", "testcase", "case",
               "goal")),
    ("data", ("data", "input", "value")),
    ("priority", ("priority", "severity", "importance")),
]  # fmt: skip

RESULT_HEADINGS = {"status": "Status", "actual": "Actual Result", "executed": "Executed On"}
STATUS_LABELS = {"passed": "Pass", "failed": "Fail", "blocked": "Blocked", "error": "Blocked"}
_STEP_MARK = re.compile(r"^\s*(?:step\s*)?(?:\d+\s*[.):-]|[-*•])\s*", re.IGNORECASE)
_INLINE_STEPS = re.compile(r"\s+(?=\d+[.)]\s)")
_NUMBER = re.compile(r"^\s*(?:step\s*)?\d+(?:\.0)?\s*[.)]?\s*$", re.IGNORECASE)
_EXPECT_LINE = re.compile(r"^\s*(?:expected(?:\s+result)?|result|outcome)\s*[:=-]\s*", re.I)
_PRE_LINE = re.compile(r"^\s*(?:pre-?conditions?|prerequisites?)\s*[:=-]\s*", re.I)
# The headings of the results by module and page in Sentinel's Excel and Word files.
RESULT_HEADS = ("Case", "Title", "Result", "Expected Result", "Actual Result", "Defect ID")
HEADER_ROWS = 40  # a heading row can be this far down a sheet
NO_EXPECTED = "Each step works with no error"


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
    how: str = "headings"  # headings | model | list: how the cases were found


# A model that reads a few rows of each sheet and says which column holds what. Given
# a prompt, returns its raw answer. Optional: without one only the rules are used.
Mapper = Callable[[str], str]


def _key(heading: object) -> str:
    return re.sub(r"[^a-z]", "", str(heading or "").lower().replace("#", "no"))


def _field(heading: object) -> str | None:
    k = _key(heading)
    if not k:
        return None
    if k in HEADINGS:
        return HEADINGS[k]
    for field, words in _MEANING:
        if any(w in k for w in words):
            return None if field == _SKIP else field
    return None


def _all_columns(row: list[object]) -> dict[str, list[int]]:
    found: dict[str, list[int]] = {}
    for i, cell in enumerate(row):
        if isinstance(cell, (int, float)) and not isinstance(cell, bool):
            continue  # a number is data, not a heading
        field = _field(cell)
        if field:
            found.setdefault(field, []).append(i)
    return found


def _columns(row: list[object]) -> dict[str, int]:
    return {f: idx[0] for f, idx in _all_columns(row).items()}


def _is_header(cols: dict[str, int]) -> bool:
    return ("title" in cols or "steps" in cols) and (
        "expected" in cols or "steps" in cols or "step_no" in cols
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


def _text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _cell(row: list[object], cols: dict[str, int], field: str) -> str:
    i = cols.get(field)
    if i is None or i >= len(row):
        return ""
    return _text(row[i])


def _numeric(values: list[str]) -> bool:
    filled = [v for v in values if v]
    return bool(filled) and sum(bool(_NUMBER.match(v)) for v in filled) >= 0.7 * len(filled)


def _fix_columns(
    rows: list[list[object]], header: int, found: dict[str, list[int]]
) -> dict[str, int]:
    """Check the guessed columns against the data: a "Step" column of plain numbers is
    the step number, and the steps are then in the next text column."""
    cols = {f: idx[0] for f, idx in found.items()}
    data = rows[header + 1 : header + 60]

    def values(i: int) -> list[str]:
        return [_text(r[i]) if i < len(r) else "" for r in data]

    if "steps" in cols and _numeric(values(cols["steps"])):
        cols.setdefault("step_no", cols["steps"])
        rest = [i for i in found["steps"][1:] if not _numeric(values(i))]
        if rest:
            cols["steps"] = rest[0]
        else:
            del cols["steps"]
    if "step_no" in cols and not _numeric(values(cols["step_no"])):
        del cols["step_no"]  # "No" that is not a number
    if "steps" not in cols and "step_no" in cols:
        # The text column right after the step number holds the steps, unless it is a
        # column that already has a job (e.g. the expected result).
        taken = {i for f, i in cols.items() if f != "title"}
        width = max((len(r) for r in data), default=0)
        for i in range(cols["step_no"] + 1, width):
            if i not in taken and any(values(i)) and not _numeric(values(i)):
                cols["steps"] = i
                if cols.get("title") == i:
                    del cols["title"]
                break
    return cols


def find_header(rows: list[list[object]]) -> tuple[int, dict[str, int]] | None:
    """The first heading row (within the first rows) that names the columns."""
    for n, row in enumerate(rows[:HEADER_ROWS]):
        found = _all_columns(row)
        named = sum(len(i) for i in found.values())  # "Step | Action": two step columns
        if named >= 2 and _is_header({f: i[0] for f, i in found.items()}):
            cols = _fix_columns(rows, n, found)
            if "steps" in cols or "title" in cols:
                return n, cols
    return None


def _workflow_layout(rows: list[list[object]], header: int, cols: dict[str, int]) -> bool:
    """One step per row (a workflow), rather than one test case per row?"""
    if "step_no" not in cols or "steps" not in cols:
        return False
    data = [r for r in rows[header + 1 :] if _cell(r, cols, "steps")]
    if not data:
        return False
    group = next((f for f in ("tc_id", "title", "scenario") if f in cols), None)
    if group is None:
        return all("\n" not in _cell(r, cols, "steps").strip() for r in data)
    keys = [_cell(r, cols, group) for r in data]
    filled = [k for k in keys if k]
    numbers = [_cell(r, cols, "step_no") for r in data]
    restarts = any(_number(b) <= _number(a) for a, b in itertools.pairwise(numbers) if a and b)
    return len(filled) < len(keys) or len(set(filled)) < len(filled) or restarts


def _number(text: str) -> int:
    digits = re.sub(r"\D", "", text)
    return int(digits) if digits else 0


def _ref(file: Path, where: str, row: int, header: int, tc: str, ts: str) -> dict[str, Any]:
    return {"file": str(file), "where": where, "row": row, "header": header, "tc": tc, "ts": ts}


def _table_cases(
    rows: list[list[object]],
    where: str,
    file: Path,
    scenario_names: dict[str, str],
    found: tuple[int, dict[str, int]] | None = None,
) -> list[ImportedCase]:
    """Cases from one sheet or table, from its heading row (found by the rules, or
    given by the model)."""
    found = found or find_header(rows)
    if found is None:
        return []
    header, cols = found
    if _workflow_layout(rows, header, cols):
        return _workflow_cases(rows, where, file, header, cols)
    out: list[ImportedCase] = []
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
                expected=_cell(row, cols, "expected") or NO_EXPECTED,
                preconditions=_cell(row, cols, "preconditions"),
                data=_cell(row, cols, "data"),
                ref=_ref(file, where, n, header, _cell(row, cols, "tc_id"), ts_id),
            )
        )
    return out


def _workflow_cases(
    rows: list[list[object]], where: str, file: Path, header: int, cols: dict[str, int]
) -> list[ImportedCase]:
    """A workflow sheet: one step per row, grouped by workflow (its ID or name; a blank
    cell, as under merged cells, continues the one above). Each workflow is one case;
    the expected result of a step is kept with the step, the last one is the case's."""
    group = next((f for f in ("tc_id", "title", "scenario") if f in cols), None)
    out: list[ImportedCase] = []
    current: dict[str, Any] | None = None
    last = {"module": "", "scenario": "", "title": ""}

    def close() -> None:
        if current and current["steps"]:
            expected = [e for e in current["expected"] if e]
            steps = [
                f"{s} (expect: {e})" if e and i < len(current["steps"]) - 1 else s
                for i, (s, e) in enumerate(zip(current["steps"], current["expected"], strict=True))
            ]
            title = current["title"] or current["tc"] or current["module"]
            title = title or f"{where} workflow {len(out) + 1}"
            scenario = current["scenario"] or current["module"] or where
            out.append(
                ImportedCase(
                    title=title,
                    scenario=scenario,
                    area=current["module"] or scenario,
                    priority=_priority(current["priority"]),
                    steps=steps,
                    expected=expected[-1] if expected else NO_EXPECTED,
                    preconditions=current["pre"],
                    data="; ".join(d for d in current["data"] if d),
                    ref=_ref(file, where, current["row"], header, current["tc"], ""),
                )
            )

    for n, row in enumerate(rows[header + 1 :], start=header + 1):
        step = _cell(row, cols, "steps")
        key = _cell(row, cols, group) if group else ""
        number = _cell(row, cols, "step_no")
        for f in ("module", "scenario", "title"):
            last[f] = _cell(row, cols, f) or (last[f] if not key else "")
        if not step and not key:
            continue
        if "{{" in step:
            continue
        restart = number and _number(number) <= 1 and current is not None and current["steps"]
        if current is None or (key and key != current["key"]) or (not key and restart):
            close()
            current = {
                "key": key, "row": n, "steps": [], "expected": [], "data": [],
                "tc": _cell(row, cols, "tc_id"), "title": last["title"],
                "scenario": last["scenario"], "module": last["module"],
                "priority": _cell(row, cols, "priority"),
                "pre": _cell(row, cols, "preconditions"),
            }  # fmt: skip
        if step:
            current["steps"].append(_STEP_MARK.sub("", step).strip() or step)
            current["expected"].append(_cell(row, cols, "expected"))
            current["data"].append(_cell(row, cols, "data"))
    close()
    return out


def _list_cases(rows: list[list[object]], where: str, file: Path) -> list[ImportedCase]:
    """A sheet written as plain lines, no heading row: a line that is not a step starts
    a workflow ("Create a society"), numbered or bulleted lines are its steps,
    "Expected: ..." and "Precondition: ..." lines are kept with it."""
    out: list[ImportedCase] = []
    title, start, pre = "", 0, ""
    steps: list[str] = []
    expected: list[str] = []

    def close() -> None:
        if steps:
            name = title or f"{where} workflow {len(out) + 1}"
            out.append(
                ImportedCase(
                    title=name[:120], scenario=where, area=where, priority=Priority.MEDIUM,
                    steps=list(steps), expected=expected[-1] if expected else NO_EXPECTED,
                    preconditions=pre, ref=_ref(file, where, start, start, "", ""),
                )
            )  # fmt: skip

    for n, row in enumerate(rows):
        cells = [_text(c) for c in row if _text(c)]
        if not cells:
            continue
        line = " ".join(cells)
        if len(cells) > 1 and _NUMBER.match(cells[0]):
            steps.append(" ".join(cells[1:]))
        elif _EXPECT_LINE.match(line):
            expected.append(_EXPECT_LINE.sub("", line))
        elif _PRE_LINE.match(line):
            pre = _PRE_LINE.sub("", line)
        elif _STEP_MARK.match(line) and _STEP_MARK.sub("", line).strip():
            steps.append(_STEP_MARK.sub("", line).strip())
        else:
            close()
            title, start, pre = line.rstrip(":").strip(), n, ""
            steps, expected = [], []
    close()
    return [c for c in out if len(c.steps) >= 2]  # one stray numbered line is not a workflow


def _scenario_sheet(rows: list[list[object]]) -> dict[str, str]:
    """A sheet of scenarios (TS ID and a name, no steps): TS ID -> scenario name."""
    for n, row in enumerate(rows[:HEADER_ROWS]):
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


# -- the model reads the headings (when the rules found nothing) ----------------------
FIELDS = ("title", "steps", "expected", "step_no", "tc_id", "scenario", "module",
          "preconditions", "data", "priority")  # fmt: skip

MAP_PROMPT = """A QA engineer gave a spreadsheet of test cases or step-by-step workflows.
Below are the first rows of each sheet (row numbers from 0, cells separated by " | ",
columns numbered from 0). For each sheet that holds test cases or workflows, say which
row is the heading row and which column holds what. Fields: title (case or workflow
name), steps (the actions; one per row in a workflow sheet, or all in one cell),
expected (expected result), step_no (step number, workflow sheets only), tc_id,
scenario, module, preconditions, data, priority. Leave out fields the sheet does not
have and sheets with no cases. Reply with ONE JSON object and nothing else:
{{"sheets": {{"SHEET NAME": {{"header_row": 0, "columns": {{"steps": 1, "title": 0}}}}}}}}

{tables}"""


def preview(tables: list[tuple[str, list[list[object]]]], rows: int = 12) -> str:
    parts: list[str] = []
    for where, table in tables:
        lines = [f"Sheet: {where}"]
        for n, row in enumerate(table[:rows]):
            cells = [_text(c)[:60].replace("\n", " / ") for c in row]
            while cells and not cells[-1]:
                cells.pop()
            if cells:
                lines.append(f"  row {n}: " + " | ".join(f"[{i}] {c}" for i, c in enumerate(cells)))
        parts.append("\n".join(lines))
    return "\n\n".join(parts)


def parse_mapping(raw: str, names: list[str]) -> dict[str, tuple[int, dict[str, int]]]:
    """The model's answer -> sheet -> (heading row, field -> column). Unknown sheets and
    fields, and answers that are not JSON, are dropped."""
    match = re.search(r"\{.*\}", raw or "", re.DOTALL)
    try:
        data: Any = json.loads(match.group(0)) if match else {}
    except ValueError:
        return {}
    sheets: Any = cast(dict[str, Any], data).get("sheets", {}) if isinstance(data, dict) else {}
    out: dict[str, tuple[int, dict[str, int]]] = {}
    if not isinstance(sheets, dict):
        return out
    for name, spec in cast(dict[str, Any], sheets).items():
        if name not in names or not isinstance(spec, dict):
            continue
        spec = cast(dict[str, Any], spec)
        cols_raw: Any = spec.get("columns", {})
        if not isinstance(cols_raw, dict):
            continue
        cols = {
            f: int(i) for f, i in cast(dict[str, Any], cols_raw).items()
            if f in FIELDS and isinstance(i, int) and not isinstance(i, bool) and i >= 0
        }  # fmt: skip
        header = spec.get("header_row", 0)
        if ("steps" in cols or "title" in cols) and isinstance(header, int) and header >= 0:
            out[name] = (header, cols)
    return out


def _seen(tables: list[tuple[str, list[list[object]]]]) -> str:
    """What each sheet looks like, for the "nothing found" message."""
    lines: list[str] = []
    for where, rows in tables:
        head = next(
            (
                (n, cells)
                for n, row in enumerate(rows[:HEADER_ROWS])
                if len(cells := [_text(c)[:30] for c in row if _text(c)]) >= 2
            ),
            None,
        )
        if head is None:
            lines.append(f"  - {where}: no heading row (empty or one column)")
        else:
            n, cells = head
            more = " | ..." if len(cells) > 8 else ""
            lines.append(f"  - {where}, row {n + 1}: " + " | ".join(cells[:8]) + more)
    return "\n".join(lines) or "  (no sheets or tables)"


def read_cases(path: Path, mapper: Mapper | None = None) -> ImportResult:
    """Read every test case in the file, in file order. Headings are matched by name,
    then by meaning; if that finds nothing, the model (when given) says which column
    holds what; then plain numbered lines are tried."""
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
    how = "headings"
    cases = [c for where, rows in tables for c in _table_cases(rows, where, path, names)]
    if not cases and mapper is not None:
        try:
            mapping = parse_mapping(
                mapper(MAP_PROMPT.format(tables=preview(tables))), [w for w, _ in tables]
            )
        except SentinelError:
            mapping = {}
        cases = [
            c
            for where, rows in tables
            if where in mapping
            for c in _table_cases(rows, where, path, names, mapping[where])
        ]
        how = "model"
    if not cases:
        cases = [c for where, rows in tables for c in _list_cases(rows, where, path)]
        how = "list"
    if not cases:
        raise ConfigError(
            f"No test cases found in {path.name}. What I saw:\n{_seen(tables)}\n"
            "I need a column with the steps (or the test case name), e.g. "
            "TC ID | Title | Steps | Expected Result, or a workflow sheet with "
            "Workflow | Step No | Action. Rename a heading, or tell me which column holds what."
        )
    scenarios = list(dict.fromkeys(c.scenario for c in cases))
    return ImportResult(file=str(path), cases=cases, scenarios=scenarios, how=how)


def _tables(path: Path) -> Iterable[tuple[str, list[list[object]]]]:
    """The tables of a file, without Sentinel's own results by page: those show the cases
    of its other sheets again."""
    for name, rows in _all_tables(path):
        if not any(tuple(r[: len(RESULT_HEADS)]) == RESULT_HEADS for r in rows):
            yield name, rows


def _all_tables(path: Path) -> Iterable[tuple[str, list[list[object]]]]:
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
