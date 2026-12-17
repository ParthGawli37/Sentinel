# Plan: test modes (smoke, sanity, regression, functional, negative/edge, exploratory)

Status: draft, 17 Dec 2026. Waiting for Parth's OK. Source: Parth: "also we need add
multiple mode of tests". Reading chosen: QA test types (decision card in the thread).

## Today

Sentinel writes one kind of test: a mix of positive and negative cases per module
(`/qa`, `/auto`). Reports split cases into Positive / Negative by matching words.
Suites (ADR-020) can be named "Smoke", but the name changes nothing.

## What you get

Pick a mode; Sentinel designs, runs and reports that kind of test.

| Mode | What it does | Cases | Who picks the cases |
|---|---|---|---|
| `smoke` | Does the app start and do the main pages and the one key flow per module work? | 1 per module, happy path only | Model, high priority first |
| `sanity` | Quick check of one area after a fix or change | 3-6 for the named area | Model |
| `functional` | Full check of a module: positive, negative, edge (today's default) | up to the case limit | Model |
| `negative` | Wrong, missing, too long, special-character input, no permission | edge and negative only | Model |
| `regression` | Re-run what already passed before, to catch what broke | saved cases, no new ones | **No model for picking**: approved cases or a suite, in fixed order |
| `exploratory` | Free look around a module for bugs, no written cases; time-boxed | none, findings only | Model, read-mostly |

Commands (plain words work too, e.g. "run a smoke test on PIM"):

```
/qa smoke [AREA]            /qa sanity Leave            /qa negative "Add employee"
/qa regression [SUITE]      /qa explore PIM --minutes 10
/auto A, B --mode smoke     sentinel qa run --mode regression -p NAME
```

`/qa AREA` without a mode stays `functional`, so nothing you use today changes.

## Changes (small, no refactor)

1. **Case type field**: `TestCase.kind` (smoke / sanity / functional / negative /
   edge) saved with each case; one SQLite column (Alembic migration). Old cases =
   `functional`. Shown in `/cases`, filterable: `/cases smoke`.
2. **One prompt rule per mode** in `services/qa.py` (DESIGN_PROMPT gets a mode block:
   counts and focus from the table). No new agents, same agent loop.
3. **Regression** = run saved cases (approved or a suite) in order, with the existing
   replay re-check; no design step, no model to choose cases.
4. **Exploratory** = one time-boxed run per module; only findings, with evidence.
5. **Reports**: Excel and Word get a "Type" column (replacing the word-guess
   Positive/Negative) and a count per type; the run title says the mode.
6. **Suites**: `/suite save "Smoke" --mode smoke` keeps only cases of that type.
7. ADR-025 (test modes); docs and skills list updated.

## Safety

Modes do not change permissions. Production stays look-only; test data only on
test/local targets (ADR-014, ADR-018). Exploratory is read-mostly and still asks
before anything that deletes, pays or sends (ADR-024).

## Tests

Headless tests per mode (FakeLLM): right counts and kinds saved, regression runs
without the model choosing, explore saves findings only, report columns. All gates
as usual.

## Open questions

- Any other modes your team uses (e.g. UAT, cross-browser, accessibility)?
- Should `/auto` default to `smoke` first, then `functional`? (Suggested: yes.)
