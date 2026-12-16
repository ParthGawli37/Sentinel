# ADR-019: Run a team's own test cases, reviewed first, in their order

- Status: Accepted (2026-12-16, from Parth: "I have already generated test scenarios and
  test cases and want Sentinel to perform them in order"; "it must read it first, then
  perform, if it has no weak spots")
- Relates to: ADR-011 (QA workflow), ADR-014 (one yes per run), ADR-017 (QA documents)

## Decision

- **Giving the file in a terminal**: drag it into the window (that pastes its path; quotes
  are fine), type `/import PATH`, or type `/import` alone to pick from the newest Excel,
  CSV or Word files in the project's `inbox` folder, Downloads, Desktop and Documents.
  A sentence with a path ("run my cases in C:\QA\x.xlsx") does the same.
- **Reading**: `.xlsx`/`.xlsm`, `.csv`, `.docx`. On every sheet or table the first heading
  row that names a title or steps column and an expected result column is used; headings
  are matched by many common names (TC ID, Test Case ID, Test Steps, Expected Result ...).
  Scenario names come from a scenario column, a TS sheet, the module, or the row above
  (merged cells). Sentinel's own exported workbook reads back unchanged. Old `.xls` is
  refused with "save it as .xlsx".
- **Order**: cases keep the file order (they are stored in that order and run by it).
  They are approved on import, since a person wrote them. Importing the same file again
  retires the earlier copy.
- **Review before running**: fixed rules (one short step, a step that only says
  "verify", an expected result that cannot fail, typing with no test data, duplicates,
  a scenario with no negative case) plus, when a model is set, a senior QA review that
  suggests rewrites and missing cases (at most 10 of each). The review is saved; nothing
  changes until the person picks **run with the fixes** or **run as written** (one yes).
  `/runfile` without that choice asks it.
- **Results**: Status (Pass/Fail/Blocked), Actual Result and Executed On go into a copy
  next to the original, "NAME - Sentinel results.xlsx" (CSV the same; Word fills existing
  columns or adds a results table). The original file is never changed. Cases the review
  added have no row in the file and appear in Sentinel's own report and workbook.
- CLI: `sentinel cases import FILE -p NAME` (reads and reviews), `sentinel qa runfile
  [FILE] -p NAME [--fixed]`.

## Update: any heading names, workflow sheets, file before project (16 Dec 2026)

Parth's step-by-step workflow workbook was rejected ("No test cases found").

- **Headings by meaning.** Exact names first, then words in the heading ("Step
  Description" = steps, "Workflow Name" = title, "Expected Outcome" = expected,
  "Step #" / "S.No" = step number; Status, Remarks, Date ... are ignored). Every sheet,
  heading row anywhere in the first 40 rows. The data is checked too: a "Step" column
  of plain numbers is the step number, and the steps are in the next text column.
- **Workflow sheets.** One step per row, grouped by workflow ID or name (a blank cell,
  as under merged cells, continues the one above; a step number back at 1 starts a new
  one). Each workflow becomes one case; a step's expected result stays with the step
  ("... (expect: ...)"), the last one is the case's. No expected column: "Each step
  works with no error".
- **The model, when the rules find nothing.** It gets the first 12 rows of each sheet
  and answers which row is the heading and which column holds what (JSON, checked).
- **Plain lines.** No heading row at all: a title line followed by numbered or bulleted
  lines is a workflow; "Expected: ..." and "Precondition: ..." lines are kept.
- **Nothing found** lists each sheet and the heading row it saw.
- **Chat.** `/import FILE` with no project open remembers the file and imports it as
  soon as a project is picked (URL or /open). "PATH /import" works like "/import PATH".
