# ADR-020: Test suites, locked and run in a fixed order

Status: accepted (16 Dec 2026). Plan: `docs/plan-test-suites.md` (steps 1 and 2; API and
Android follow after review).

## Context

Parth: "after finalizing one full suite it should be capable of executing the full suite
or unit ... instead of randomly exploring or testing make it follow an order". Cases
change while they are designed, imported and fixed; a release needs a set that does not.

## Decision

- `/suite save NAME` (CLI `sentinel suite save NAME -p PROJECT`) copies the approved cases
  into a suite (table `suites`, the cases as JSON). Later edits, re-designs and imports do
  not change it; a new version is a new suite. Names are unique (case ignored).
- Order is fixed when the suite is saved: module in the navigation map's order (ADR-016),
  modules not in the map after them as first seen, then scenario as first seen, then case
  number. Imported files keep their own order this way.
- `/suite run NAME [MODULES or CASE IDS]` runs all of it, some modules (`Cart, Orders`) or
  some cases (`TC-07 TC-09`), always in suite order, with one yes. Every run is recorded
  in `suite_runs` (batch, suite, scope), so `/suite` shows each suite's last result.
- `/suite show NAME` lists the run order by module; `/suite export NAME excel|word` fills
  the ADR-017 templates with the suite's cases and the results of its own runs.
- Running reuses the QA run (re-check of failures, report, Excel); `QAService.run` and
  `run_suite` share one `_execute`.

## Consequences

A suite run is repeatable and comparable across days. A suite never changes, so fixing a
case means saving a new suite version. Case types (web, api, android) are added in the
next steps of the plan.
