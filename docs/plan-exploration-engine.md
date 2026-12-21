# Plan: review fixes for PR #13/#14, then the exploration engine

Status: draft for Parth's review, 18 Dec 2026. Nothing in here is built. No code changes
until Parth approves a slice.

Inspected: branch `claude/project-thread-vnjal8` (PR #14, which sits on PR #13), head
`2e5ba04`. Inputs: Parth's review of PR #13/#14 and his exploration-engine vision
(18 Dec), `assessment-guardian-architecture.md`, `plan-stage-a.md`, the blueprint.

**Update 21 Dec:** PR #14 moved to `dc2a768` (ADR-033: role logins, one investigation
per role, access table, site guide). I re-checked: all eight findings are still present
there (`_SAFE_ACTIONS` still has `android_key` and `browser_dialogs`; `log_in` still
starts `signed_in = True`; limits are still `max_steps = pages_each * 3`; `judge()` still
gets no run status; re-checks still get no token). The R slice will be based on
`dc2a768`. One addition for R4/R5/R7: the budget must be enforced per role **and** in
total across roles, and a role that was cut short makes the whole result
"not finished", never "works".

PR #14 then moved to `8e91544`, which adds the locator map and self-heal (ADR-030,
Stage A4: `workspace/locators.py`, a locators table, replays by saved locator). So A4
is no longer a separate step before X1: `ElementKey` in `exploration/state.py` uses the
saved locators directly. Remaining Stage A prerequisites for X: A0 (merge), A2
(migrations) and A3 (network write-blocking).

---

## 1. Short answer

1. **CI is not failing on the code.** GitHub never started the jobs: the check-run
   annotation on both PRs says *"The job was not started because recent account
   payments have failed or your spending limit needs to be increased."* (job ran 7
   seconds, zero steps). That is a GitHub billing setting on Parth's account, not a
   test failure. I ran every gate locally on the PR #14 head: all pass (section 3).
2. **The eight review findings are all real.** I confirmed each one in the code
   (section 4). Two are P0 safety holes in look-only mode and must be fixed before
   PR #14 merges.
3. **The exploration engine fits, but not as seven new "engines".** About half of it
   already exists (interaction, evidence, page health, menu map, the investigator).
   The genuinely missing parts are deterministic: **state identity, an app map with
   transitions, a coverage ledger, budgets and an input generator.** These are the
   same things the approved guardian assessment already scheduled as Stage C (app
   model) and Stage E (coverage keys). So this is not a new direction; it is a sharper
   definition of C and E, aimed at exploration.
4. **Recommended order:** R (fix the eight findings, in PR #14) → finish Stage A
   (A0 merge, A3 network write-blocking, A4 locators) → X1-X7 exploration slices
   (section 7). Write-capable strategies (boundary, combinatorial, adversarial with
   typing) only come after A3, and only on test environments with an explicit grant.

---

## 2. What Sentinel has today (vs the proposed components)

| Proposed component | What exists today | Where | Verdict |
|---|---|---|---|
| Investigation engine | `InvestigateService`: open → map → walk → verdict, look-only, verdict from records | `services/investigate.py` (PR #14) | **Exists.** Becomes the entry point that runs exploration. Fix R1-R8 first. |
| Interaction engine | Tool pipeline `tools.invoke()`: validate → policy → adapter → evidence + audit; browser and Android tools | `tools/pipeline.py`, `tools/browser.py`, `tools/android.py`, `adapters/` | **Exists. Do not build a second one.** Rule 4 requires every action to go through the pipeline. |
| Evidence collector | Evidence store (screenshots, observations), audit log, step history, per-run logs | `evidence/store.py`, `policy/audit.py`, `history/store.py`, `core/logs.py` | **Exists.** Extend with "repro steps from the state graph" only. |
| Defect detector | Page health (5xx, broken vital requests, console errors; ADR-022), crash detection in logcat, `signals()`, model-recorded findings, deterministic replay re-check | `adapters/browser/playwright_adapter.py`, `adapters/android/adb.py`, `analysis/recheck.py`, `reporting/findings.py` | **Partly exists.** Missing: deterministic oracles for "control did nothing", "dead link", "same action, different result". |
| Discovery engine | Menu map in order (`NavItem`, tick-off, resume), known pages with element lists, page elements with labels/hints, Android UI tree | `workspace/knowledge.py`, `PageState.elements`, `ScreenState.elements` | **Partly exists.** It is a list of menu items and pages, not a map of states and transitions. |
| State tracker | Step history only. No state identity, no transition graph, no loop detection | – | **Missing.** Core new piece. |
| Coverage analyzer | `KnowledgeStore.progress()` = menu items ticked / total | `workspace/knowledge.py` | **Missing** beyond menu items. |
| Scenario generator | Model designs scenarios and cases from workflows; senior-QA review with a deterministic lint; suites | `services/qa.py`, `analysis/case_review.py`, `history/cases.py` | **Partly exists** (model side). Missing: deterministic input partitions, boundaries and pairwise sets. |
| Limits / budgets | `max_steps`, `_Deadline` token (time + Esc) | `orchestrator/agent.py`, `services/investigate.py` | **Partly exists.** Page/screen limit is not enforced (R4). |
| Permission enforcement | Policy engine per environment, action-level risk words (ADR-024), risky confirms remembered (ADR-028), `LookOnlyApprovals` | `policy/`, `services/investigate.py` | **Exists, with two holes** (R1, R2) and one structural weakness: approvals decide by parsing the plain-English sentence (section 5.3). |

---

## 3. CI diagnosis and local gate results

**Cause of the red CI (both PRs, both OS):** GitHub Actions billing. Evidence: check-run
annotations for job 155137987438 (PR #14) and 155125235863 (PR #13) read *"The job was
not started because recent account payments have failed or your spending limit needs
to be increased. Please check the 'Billing & plans' section in your settings."* Each
job has no steps and lasted about 7 seconds. The logs could not be downloaded because
no log was ever written.

**What Parth needs to do:** GitHub → Settings → Billing and plans → fix the payment
method or raise the Actions spending limit (private repos use paid minutes; Windows
minutes count double). Then re-run the two workflows.

**Local gates on PR #14 head `2e5ba04` (Linux sandbox, 18 Dec):**

| Gate | Result |
|---|---|
| `ruff check .` | All checks passed |
| `ruff format --check .` | 189 files already formatted |
| `pyright` | 0 errors, 0 warnings |
| `lint-imports` | 2 contracts kept, 0 broken |
| `pytest` (with Chromium) | 320 passed, 1 skipped (Windows launcher test), exit 0 |
| Coverage | 90.6% total (gate is 80%) |

Not covered by this: the Windows run. That still needs real CI once billing is fixed.
I will not call PR #13/#14 stable until both CI jobs are green.

---

## 4. The eight findings: confirmed cause, fix, tests

All file paths under `src/sentinel/`. Tests named are new unless marked "extend".

### R1 (P0) Android keys bypass look-only

- **Confirmed:** `_SAFE_ACTIONS` includes `android_key`; only `browser_press` is checked
  against `_SAFE_KEYS`. `android_key` accepts `enter` and `delete`
  (`tools/android.py:37`). So Enter (submit) and Delete pass in look-only mode.
- **Fix:** allow-list of Android keys in look-only: `back`, `home`, `recent`, `tab`.
  Deny `enter`, `delete` and anything else. Decide on the key argument, not on the
  sentence (see 5.3).
- **Tests:** `tests/headless/test_investigate.py` (extend `test_look_only_answers`):
  every key in the Android key list, allowed set = exactly {back, home, recent, tab};
  `tests/android/test_android_task.py`: an investigation on the fake ADB where the
  model asks for `enter` gets a denial recorded in the audit and nothing sent to ADB.

### R2 (P0) Browser dialogs can be accepted in look-only mode

- **Confirmed:** `browser_dialogs` is in `_SAFE_ACTIONS`, so the model can set
  `dialog_action = "accept"`. `_on_dialog` (`adapters/browser/playwright_adapter.py:818`)
  only dismisses a confirm when the risk words match; "Are you sure?" or
  "Continue?" is accepted. Prompts are accepted with text.
- **Fix:** a look-only flag on the browser session, set by the investigation and by
  every look-only run, that the adapter enforces itself:
  - `confirm` and `prompt`: always dismissed, recorded as "dismissed (look-only)".
  - `alert`: acknowledged (it has only OK and changes nothing by itself).
  - `beforeunload`: dismissed (stay on the page).
  - `browser_dialogs` with `accept` is denied in look-only; `dismiss` is allowed.
  The adapter flag is the real guard; the approval rule is a second layer.
- **Tests:** `tests/browser/test_popups.py` (real Chromium, fixture page with a
  harmless-sounding `confirm("Continue?")` that deletes a row when accepted): in
  look-only, the row survives and the observation says "dismissed (look-only)";
  `browser_dialogs accept` is denied in look-only; outside look-only the existing
  behaviour is unchanged (existing popup tests must still pass).

### R3 (P1) Login can report success without submitting

- **Confirmed:** `log_in` in `tools/browser.py:256` starts `signed_in = True`; with no
  `submit_element` it never submits and returns ok. With a submit, success is
  "URL changed", which fails on SPAs that sign in without a URL change and passes on
  a redirect to an error page.
- **Fix:** success needs a positive postcondition, checked after submit:
  - submit is required (the model must name it, or Sentinel presses Enter in the
    password field when the form has exactly one submit button);
  - signed in = the password field is gone from the page **and** at least one of:
    URL changed away from the login path, a "log out / sign out / profile" control
    appeared, or a session cookie/storage key appeared that was not there before;
  - an error text next to the form ("invalid", "incorrect", "wrong") = not signed in;
  - otherwise "could not confirm the login" (not success, not a site defect).
  Saved logins (ADR-015) may optionally store a "signed-in marker" the person confirms
  once; when present it is the check.
- **Tests:** `tests/browser/test_interactions.py` with demo-site fixtures:
  (a) classic redirect login → ok; (b) SPA login, same URL, form replaced by a
  dashboard → ok; (c) wrong password, same URL, error text → not ok, no finding;
  (d) no submit element → not reported as signed in; (e) redirect to an error page
  with the form still present → not ok.

### R4 (P1) Page limit not enforced

- **Confirmed:** `max_steps=max_pages * 3` is the only limit. 40 pages may stop at
  120 steps having seen 12 pages, or visit far more than 40 in fewer steps.
- **Fix:** a deterministic `ExplorationBudget` (pages/screens, steps, minutes) that
  watches every tool result through the pipeline and cancels the run with reason
  "page limit" the moment the count of **distinct states** reaches the limit. The
  count uses the state identity from X1 (a minimal version ships in R, see 6.2).
  `max_steps` stays as a backstop only.
- **Tests:** `tests/headless/test_investigate.py`: FakeLLM visiting 12 distinct
  fixture URLs with `max_pages=5` stops after the 5th distinct page with
  `limit == "stopped at the 5-page limit"`; revisiting the same page 30 times does
  not use up the limit; query-string noise (`?utm=`, `#tab`) counts as one page.

### R5 (P1) Incomplete investigations can say WORKS

- **Confirmed:** `judge()` gets steps and findings only. A cancelled, interrupted,
  timed-out or step-limited run with no findings yet returns `Verdict.WORKS`.
- **Fix:** `judge()` takes the run's terminal status and the stop reason. Rule:
  `WORKS` only when the run finished by itself (`DONE`), within limits, and no area
  was left unvisited. Otherwise the best verdict is a new
  **`NOT_FINISHED` "no problems found in what was checked (not finished: <reason>)"**
  with the coverage numbers. Broken/problems still win when found (a crash is a crash
  even in a cut-short run).
- **Tests:** table test in `tests/headless/test_investigate.py`: for each of
  CANCELLED, INTERRUPTED, timed out, page limit, step limit, FAILED with zero findings
  → never WORKS; DONE with zero findings and nothing left → WORKS; cut-short with a
  crash → BROKEN. `describe()` never prints "It works." for a non-DONE run.

### R6 (P2) Android screens counted as successful actions

- **Confirmed:** `_pages(app=True)` counts every ok `android_*` step, so ten taps on
  the same screen count as ten screens.
- **Fix:** count distinct screen identities: package + activity (from
  `dumpsys activity`/`window`) + a structural hash of the UI tree (resource ids and
  classes of clickable elements, ignoring text that changes: clocks, counters,
  list contents). Same identity function as R4 (6.2).
- **Tests:** `tests/android/test_android_task.py` with fake ADB dumps: same screen
  with a changed clock text = 1; two activities = 2; same activity, different tab
  content structure = 2; the investigation reports the distinct count.

### R7 (P2) Re-checks can run past the deadline

- **Confirmed:** `recheck_finding()` and `TaskService.replay()` take no cancellation
  token; the loop checks `deadline.cancelled` only between re-checks, so one long
  replay overruns.
- **Fix:** add `cancel: CancellationToken | None` to `replay()` and
  `recheck_finding()`, checked before every replayed step; the investigation passes
  its deadline. A re-check stopped by the deadline leaves the finding unchanged
  (never Verified, never Rejected) and says "re-check not finished".
- **Tests:** `tests/headless/test_qa.py` (extend): a replay with a token that fires
  after step 2 of 6 stops at 2, status unchanged; `test_investigate.py`: total
  wall time with a stubbed clock never exceeds the budget plus one step.

### R8 (P2) Pasted URL replaced by the project's root URL

- **Confirmed:** `ChatService` (`services/chat.py:936`) matches the existing project by
  host, then `_check()` → `InvestigateService.run()` uses `web[0].url` from the
  profile. Pasting `https://site/app/reports` investigates `https://site/`.
- **Fix:** `run(..., start_url: str = "")`; chat passes the exact pasted URL; the
  prompt and the budget use it as the start state; the project is still matched by
  host. Report header shows the start URL.
- **Tests:** `tests/headless/test_chat.py` (extend): existing project with root
  `https://example.test/`, paste `https://example.test/a/b?x=1` → the first
  `browser_open` in the recorded steps is the pasted URL.

**All R slices:** R1, R2 are one commit each and go first. All of R goes into PR #14
(it is unmerged and these are its bugs), with ADR-032 updated. Exit: all gates green
locally **and** in GitHub CI on both OS once billing is fixed.

---

## 5. Architectural assessment

### 5.1 Does the proposed engine fit the modular monolith?

Yes, with three adjustments:

1. **One process, one agent loop (rule 1).** "Engines" must be modules and data
   structures used by the one loop, not separate agents or prompts. The proposed
   diagram reads fine as a module map; it must not become seven LLM roles.
2. **Rule 4 (everything through `tools.invoke()`).** The interaction engine already
   exists as the pipeline. A deterministic explorer that clicks elements by itself
   must also call `tools.invoke()`, exactly as `TaskService.replay()` already does
   (actions without the model, still through policy, evidence and audit). That path
   is the precedent; no new execution path.
3. **No duplicate world models.** Today knowledge lives in `KnownPage`, `NavItem`,
   workflows and notes. The app map must **absorb** these (migrate), not sit next to
   them. This is the "app model v1" the assessment scheduled for Stage C.

### 5.2 What is genuinely new

Only five things, all deterministic, in one new package `sentinel/exploration/`
(functional names, no metaphors):

| Module | Job | Notes |
|---|---|---|
| `state.py` | **State identity.** `StateKey` from an observation: web = normalised URL (drop fragments, tracking params, sort query keys; collapse numeric ids into `{id}`) + hash of the interactive structure (roles, names, test ids; not free text); Android = package + activity + hash of clickable resource ids and classes. Plus `ElementKey` (uses A4 locators when they exist). | Platform-specific functions, generic key type. |
| `appmap.py` | **App map:** states, elements per state, transitions `(state, element, action) → state`, with provenance (task, step, evidence id, first/last seen). Stored in `project.db` (needs A2 migrations). Replaces `KnownPage`; `NavItem` becomes the ordered "menu" view of it. | Assessment Stage C. |
| `coverage.py` | **Coverage ledger:** discovered vs exercised for states, elements, transitions, input partitions, workflows, roles. Computed only from recorded steps, never from model claims. Lists unexplored items and why (not reached, denied by policy, needs login/role, out of budget). | Assessment Stage E "coverage keys". |
| `budget.py` | **Limits:** distinct states, steps, minutes, tokens; one place, enforced by cancelling the token with a reason. | Used by R4/R5/R7. |
| `inputs.py` | **Input generation:** equivalence partitions and boundaries from field metadata (`type`, `required`, `min/max`, `minlength/maxlength`, `pattern`, `step`, options of selects); pairwise sets for forms with several fields (a small in-house all-pairs, about 60 lines; no new dependency). | Deterministic. The model may add "meaningful" values; it never decides what was covered. |

Plus two small extensions of existing modules (not new components):

- **Frontier / prioritisation** (`exploration/frontier.py`): ordered queue of
  unexercised elements and transitions, scored by risk area (auth, payments,
  permissions, data entry), novelty and depth. Weights are deterministic; the model
  may re-rank with a reason, which is recorded.
- **Deterministic oracles** in `analysis/` (next to `recheck.py`): control did
  nothing (state key, network and DOM unchanged after a click on an enabled control),
  dead link (4xx/5xx or error page after navigation), inconsistent behaviour (same
  transition gives different states across visits), plus existing health signals.
  Their output is a finding with status Observed (A5), never Verified.

### 5.3 Conflicts, duplication and complexity to avoid

| Issue | Where | Recommendation |
|---|---|---|
| Approvals decided by parsing English sentences | `LookOnlyApprovals.request()` reads `request.plain` with regexes ("Press Enter", `partition(" ")`). Wording changes (ADR-026) can silently change safety. | Add structured `arguments: dict` and `element` fields to `ApprovalRequest`; decide on data. Part of R1/R2. |
| Two safety layers that disagree | Adapter dismisses risky confirms; approvals allow `browser_dialogs accept` | Enforce look-only in the adapter (hard floor); approvals only narrow further. |
| Look-only depends on button words | `_CHANGES` regex on labels | Words stay as a first layer, but A3 network write-blocking is the real guarantee. Exploration beyond "look" waits for A3. |
| Three overlapping maps | `KnownPage`, `NavItem`, workflows, and now an app map | One app map; others become views or migrate. |
| Seven "engines" as packages | Proposed diagram | One package with five modules; interaction, evidence and investigation stay where they are. |
| Page counting by regex on observation text | `_PAGE` in `investigate.py` | Count from structured state keys emitted by the tools. |
| Coverage claimed by the model | `finish(passed=...)` and model summaries | Coverage and verdict only from the ledger and records (rule 6). |
| Unmerged base | Main is at day 2; PRs #3-#7, #11, #13, #14 open | Stage A0 (merge) before any X slice. Building X on a 9-PR stack multiplies risk. |

### 5.4 Browser and Android: shared without forcing

Shared (generic, in `exploration/`): `StateKey`, `ElementKey`, the app map, transitions,
coverage ledger, budget, frontier scoring, input partitions, oracles that only compare
keys (did the state change, same action same result).

Platform-specific (stays in `tools/browser.py`, `tools/android.py` and adapters):
how to observe (`PageState` vs `ScreenState`), how to compute the structural hash,
which elements are interactive, how to act (click vs tap, Esc vs back), what counts as
a crash or health signal (console/network vs logcat/ANR), which keys are safe.

The seam is **one small function per platform**: `observe(state) -> Observation`
(state key, element keys with kind: navigate / toggle / input / submit / destructive /
unknown, health signals). No `Platform` base class, no adapter hierarchy. If a third
platform (desktop, Phase 5) arrives, it adds one more `observe()` function.

### 5.5 Hybrid split (Parth's principle) mapped to modules

| Deterministic (code) | AI (model) |
|---|---|
| State keys, transition graph, loop detection (`state.py`, `appmap.py`) | Understanding what a screen is for; naming workflows |
| Coverage ledger and "what is left" (`coverage.py`) | Choosing which uncovered area matters most next (re-rank, with reason) |
| Budgets and stop reasons (`budget.py`) | Proposing scenarios and unusual sequences |
| Boundaries, partitions, pairwise (`inputs.py`) | Proposing domain-meaningful values (e.g. a valid society code) |
| Permission enforcement (policy, adapter look-only, A3 network block) | – (never) |
| Oracles and re-check (`analysis/`) | Investigating a failure and explaining it in plain words |
| Verdict and report numbers (`judge`, reporting) | Narrative around the numbers, which must match them |

### 5.6 Safety boundaries for the five strategies

| Strategy | Needs | Allowed where |
|---|---|---|
| A Systematic | Clicks on navigate/toggle elements | Everywhere look-only (production included), after R1/R2; on production only after A3 |
| E Risk-based | Prioritisation only | Everywhere (it orders work, it does not act) |
| C Boundary | Typing and submitting | Local and test environments with a Write grant; after A3; never production |
| B Combinatorial | Typing and submitting, many times | Same as C, plus a test-data cleanup rule |
| D Adversarial | Repeats, back/forward mid-flow, double submit, refresh during save | Same as C; destructive sequences need Delete grant per run |

Payments: risk-based priority only. Sentinel may reach a payment page and check it
loads; it never submits payment, even on test environments, unless a sandbox payment
grant exists (not planned now). Roles: role coverage needs multi-role logins (test
modes plan, not built); until then role coverage is reported as "1 role of N tested".

---

## 6. Dependencies

```
R1,R2 ──► R3 ──► R5
R6 ─┐
R4 ─┴► (minimal state key, later X1)      R7, R8 independent
R* ──► A0 merge stack ──► A2 migrations ──► A3 network write-block ──► A4 locators
                                │                    │                    │
                                ▼                    ▼                    ▼
                         X1 state + app map ──► X2 coverage + budget ──► X3 systematic explorer
                                                     │                    │
                                                     ▼                    ▼
                                               X4 oracles          X5 input generation (needs A3)
                                                                          │
                                                                          ▼
                                                                    X6 adversarial sequences
                                                                          │
                                                                          ▼
                                                                    X7 exploration report
```

### 6.2 One deliberate shortcut

R4 and R6 need a state identity now. I propose writing `exploration/state.py`
in R (pure functions, no storage), so R4/R6 use the real thing and X1 only adds
storage. This avoids a throw-away counter. Everything else in `exploration/` waits.

A1b/A1c/A5 from Stage A are not blockers for X1-X3 but A5 (Observed/Suspected
statuses) is needed by X4.

---

## 7. Implementation sequence and acceptance criteria

Each slice: plan → Parth approves → build → all gates → stop for review. One PR each.

| Slice | What | Acceptance criteria (automated) |
|---|---|---|
| **R** | Eight fixes in PR #14 (section 4), structured approval arguments, `exploration/state.py` | All tests in section 4 pass; existing tests unchanged; CI green on Windows and Ubuntu |
| **A0, A2, A3, A4** | As approved in `plan-stage-a.md` | As written there |
| **X1** App map | `appmap.py` tables (migration), states, elements, transitions with provenance; `KnownPage` migrated; `NavItem` as menu view; investigation and `/explore` write to it | Fixture app crawl twice → same state count, no duplicates; old project DB migrates; transitions point to evidence ids |
| **X2** Coverage + budget | `coverage.py`, `budget.py`; investigation uses both; verdict uses coverage | Coverage numbers equal a hand-counted fixture (e.g. 7 pages, 31 elements, 22 transitions); every unexplored item has a reason; budget stops are exact |
| **X3** Systematic explorer (strategy A + E ordering) | Frontier; deterministic click-through of safe elements via `tools.invoke()` without model calls; model called only to interpret new states and re-rank | On the fixture app: 100% of safe elements exercised within budget, 0 model calls for already-known states, every action in the audit log, loop detection stops back-and-forth cycles |
| **X4** Oracles | Dead control, dead link, inconsistent transition, existing health signals as Observed findings | Seeded fixture bugs (a button that does nothing, a link to 404, a flaky transition) each found once; zero findings on the clean fixture |
| **X5** Inputs (C + B) | Partitions, boundaries, pairwise from field metadata; runs only with Write grant on local/test | Generator unit tests (e.g. `maxlength=10` → 0, 1, 10, 11 chars; pairwise for 3×3×2 → ≤ 9 rows covering all pairs); fixture form with a seeded off-by-one bug is found; production target → refused before any typing |
| **X6** Adversarial sequences (D) | Double submit, back after submit, refresh mid-flow, repeat action; template list, model may propose more | Seeded double-submit bug found on fixture; destructive sequence without Delete grant refused |
| **X7** Exploration report | Section in the HTML/Excel report: discovered vs tested per metric, not tested and why, not accessible, stop reason, remaining uncertainty | Every number in the report equals a DB query (test compares); report never says "100%" or "fully verified"; cut-short run says so in the first line |

Benchmark (assessment Stage B): I recommend building the seeded-bug fixture app in X4
and reusing it as the benchmark, rather than a separate stage.

---

## 8. Testing strategy

- **Unit (pure, fast):** state keys (URL normalisation table, structural hash
  stability against text changes), pairwise and boundary generators, coverage
  arithmetic, budget, frontier scoring, `judge()` truth table, look-only approval
  truth table over every tool and argument.
- **Headless service tests (`tests/headless/`):** investigation and exploration with
  `FakeLLM`, stubbed clock and fake adapters; every new chat entry point gets one (gate).
- **Real browser (`tests/browser/`):** fixture pages in `demo_site/` extended with
  seeded bugs (SPA login, harmless-sounding confirm that deletes, dead button, 404
  link, off-by-one validation, double-submit bug). Runs in CI on Ubuntu.
- **Android (`tests/android/`):** fake ADB with recorded `uiautomator` dumps and
  `dumpsys` output for screen identity, key denial and crash detection. Real
  BlueStacks run is a manual check on Parth's PC, reported separately.
- **Safety property tests:** for every look-only run in the test suite, assert from
  the audit log that no denied action reached an adapter and no confirm/prompt was
  accepted; after A3, assert no POST/PUT/PATCH/DELETE left the browser.
- **Report consistency:** every number in a generated report is recomputed from the
  DB in the test (rule 6).
- **No live model calls** in the default run (existing gate). Coverage stays ≥ 80%.
- **CI:** both OS green is part of "done" for every slice.

---

## 9. Open questions for Parth

1. **CI billing:** can you fix the GitHub Actions payment/spending limit so CI runs
   again? Without it, the Windows gate can't be checked.
2. **R into PR #14:** OK to add the eight fixes to PR #14 (my recommendation), rather
   than a new PR on top?
3. **NOT_FINISHED wording:** "No problems found in what I checked, but I did not
   finish: <reason>." Good?
4. **Order after R:** finish Stage A (A0 merge, A2, A3, A4) before X1, as recommended,
   or start X1-X3 (look-only parts) right after A0 and do A3/A4 in parallel?
5. **Write-capable strategies** (boundary, combinatorial, adversarial): confirm they
   run only on local/test environments with an explicit Write grant, never on
   production, and never submit payments.
