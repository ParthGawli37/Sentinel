# ADR-030: Locator map and self-heal

- Status: Accepted (2026-12-21; Stage A4 of plan-stage-a.md, approved 17 Dec, pulled
  forward as P1 of docs/plan-investigator-mode.md part 3: Parth picked "Locator map
  first")
- Relates to: ADR-011 (replay re-check), ADR-020 (suites), ADR-026 (plain wording),
  ADR-032 (investigator: "self-heal its own test steps"), ADR-033 (site guide), rule 5

## Context

Replays and re-checks repeated a step by the element number the page read gave it
("e7"). When the page changed, the number pointed at a different element or at none.
Parth wants Sentinel to use locators, record them in a map to keep track, and repair
its own test steps without hiding that it did (never change the app's code).

## Decision

- **Every element Sentinel sees gets locators**, strongest first: test id
  (`data-testid`, `data-test`, `data-qa`, `data-cy`), id, name, role + label, own text,
  CSS path, XPath. On Android: resource-id (as test id), content-desc, text, class +
  label. Ids a framework makes up at run time (`ember123`, `:r4:`, `mui-17`, long hex)
  are dropped. Strength: strong (test id or id), medium (name, description, role +
  label), weak (only text or position).
- **The map** is a `locators` table in the project database: one row per page path
  (Android: `android://<package>`) and element name, with its locators, strength, how
  often a step used it, the last task, and the last heal. Page reads fill it; actions
  count a use.
- **Steps carry their locators.** Every action on an element adds one line to its
  observation: `Locators used: {"element": {...}}`. A replay reads that line back and
  passes it to the tool as a hidden argument (`at`, not shown to the model). The tool
  finds the element again by the strongest locator that picks exactly one element on
  the page now, never by guessing between two.
- **Healing is reported, never silent.** If the strongest locator no longer finds the
  element but a fallback does, the step runs on that element, the observation gets
  `Healed: id 'go-btn' no longer finds it; found by role + label 'button:Search'`, the
  map row records it, and the replay summary says how many steps healed and why. If
  no locator finds it, the step fails with "Could not find the element again" and the
  re-check is "could not replay", not "passed".
- **The guide shows the map.** Each module lists the elements used on its page with
  their best locator and strength; a section lists the weak ones to ask developers for
  test ids. `reports/guide/locators.xlsx` has a Locators sheet and a Weak locators
  sheet. "Start over" (forget) clears the map too; old steps keep their own locator
  lines, so they still replay.
- New runs still choose elements by number; locators are saved from those choices.

## Deviations from plan-stage-a.md A4

- No `/locators` command (Parth wants fewer commands): the guide and its workbook show
  the map. The QA run workbook does not get a sheet yet; the locator workbook is
  separate.
- Workflow steps are linked to locators by page (the module's page), not step by step.
- Two elements on one page with the same name share one map row (last read wins); the
  step's own locator line still tells them apart.

## Consequences

- Re-checks and suite runs survive renamed ids and moved elements, and say so.
- One extra line per action in step logs; one small table.
- Tests: unit (`tests/unit/test_locators.py`), browser (rename an id, the replay heals
  by role + label; remove the button, the replay stops), Android (a button whose class
  changes is found by its text).
