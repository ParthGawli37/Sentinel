# ADR-017: Professional QA documents filled into saved templates

- Status: Accepted (2026-12-16, from Parth's request for professional Excel and Word files)
- Relates to: ADR-011 (QA workflow), ADR-014 (one yes per run), CLAUDE.md rule 6

## Context

The QA Excel and Word files were plain dumps: one sheet per list, one heading per case.
Parth asked for professional QA documentation with a saved format, where only the data
changes from run to run.

## Decision

- Two template files live in `<SENTINEL_HOME>/templates` (`%LOCALAPPDATA%\Sentinel\templates`
  on Windows): `qa-workbook.xlsx` and `qa-document.docx`. Sentinel writes default ones the
  first time and never overwrites them, so a team can restyle them (logo, colours, wording).
- The workbook has Cover, Summary (live COUNTIF formulas over the Test Cases sheet), Modules,
  Test Scenarios, Test Cases (status dropdown, coloured statuses) and Defects sheets.
  The document has a title page, document control, scope and approach, summary, modules,
  scenarios, test cases, defect log and sign-off.
- Filling: `{{field}}` tokens anywhere become document fields; a table row holding
  `{{ts.x}}`, `{{tc.x}}`, `{{bug.x}}` or `{{mod.x}}` tokens is repeated once per scenario,
  case, defect or module, keeping its style. Unknown tokens become empty.
- Data comes only from stored records (cases, latest runs, findings, saved workflows).
- `/export excel|word` writes `reports/<project>-test-cases.xlsx|docx`; a QA run writes
  `<project>-test-run.xlsx` beside its HTML report. The old list-dump writers are removed.

## Consequences

- Teams get a hand-over quality document without editing code.
- A template edited so that a list row loses its tokens simply stops repeating that list.
