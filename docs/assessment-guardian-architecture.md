# Sentinel as an autonomous software guardian: architecture assessment

Status: assessment only, 17 Dec 2026. Nothing in the repository was changed.
Read from: branch `one-command-chat` (the newest code, about 15,000 lines in `src/`,
228 tests, ADR-001 to ADR-024), `docs/blueprint.md`, the open plans
(`plan-testing-fixes.md`, `plan-test-modes.md`) and project memory.

---

## 1. Short answer

The vision is right, and most of it fits the architecture you already have. The
part I disagree with is the shape: six named units under a "Core" will, in practice,
turn into six prompts, six packages and a hidden multi-agent system. That adds
complexity without making a single test more reliable.

What actually makes a guardian capable is not more units. It is four things Sentinel
does not have yet:

1. **Stable identities.** A screen, an element, a workflow, an API endpoint and a bug
   need durable IDs that survive across runs. Today most of them are free text
   ("Click e12", a finding title, a note). Nothing can "learn" or "track" without this.
2. **Facts with provenance and confidence.** Every piece of app knowledge must say
   where it came from (task, evidence IDs), when it was last confirmed, and how sure
   Sentinel is. Today knowledge is notes and tables that the model writes freely.
3. **Deterministic judges.** Failure classification, "is this the same bug", "did it
   come back", "is this test flaky", and "is this release risky" must be computed by
   rules from stored data, with the model only proposing. You already did this well
   for re-checks (`analysis/recheck.py`) and issue matching (ADR-010). Do more of it.
4. **A way to measure Sentinel itself.** A fixture app with seeded bugs and labelled
   failures, run on every change, so "smarter" is a number and not a feeling.

My recommendation: keep one Sentinel identity and one agent loop. Keep Scout, Hunter,
Tracker, Analyzer and Guardian as **product vocabulary and workflows**, not as
architectural layers. Drop Evolver as a unit entirely: learning should be a property
of the data model, not a component that rewrites Sentinel's own strategy.

---

## 2. Assessment of the vision

| Part of the vision | Verdict | Why |
|---|---|---|
| Discover and map apps | Sound, partly built | `/explore`, nav map, workflows exist. Needs stable element identity (locator map). |
| Find defects and anomalies | Sound, built | Agent loop + `record_finding` + page health (ADR-022). |
| Find vulnerabilities | Narrow it | Passive checks (headers, cookies, mixed content, exposed errors) are fine. Active attack testing by an LLM is risky and legally sensitive; integrate a real scanner later behind an explicit grant. |
| Learn architecture, behaviour, workflows | Sound if evidence-based | Needs a typed app model, not more notes. |
| Generate and adapt strategies | Sound, high risk of bloat | Needs a coverage model to stop duplicate and low-value tests. |
| Functional, regression, API, UI, mobile | Sound | Mostly built or planned. Mobile is the least proven (real-device testing was thin). |
| Performance testing | Change the framing | An LLM does not do load testing. Use k6 or Locust; Sentinel configures, runs and reads results. Page timing (already captured) is the realistic first step. |
| Investigate failures, root cause | Reframe as "fault localisation" | Black-box testing can say which step, request, component and first bad build. True code root cause needs repo and log access. Promise localisation, not root cause. |
| Separate app vs automation vs env vs network vs data failures | The most valuable item on the list | This is what QA teams actually lose time on. Build it early. |
| Learn from history | Sound with guardrails | Learning from its own false positives is the biggest trap (section 9). |
| Monitor changes, adapt | Sound | Needs cheap change signals and impact mapping, not continuous LLM crawling. |
| Recommend if a release is safe | Change the wording | Sentinel can say "no known blockers in the covered scope, coverage X%, confidence Y". It should never say "safe". |

The Marvel inspiration is fine as identity. Two cautions: adaptive "neutralise
threats" language should never map to Sentinel taking corrective action on the app
under test, and the identity should not drive the module layout.

---

## 3. What exists today versus the proposed units

| Proposed unit | Exists today | Where | Maturity |
|---|---|---|---|
| **Scout** (explore, map) | Explore by menu order, workflow notes, pages seen, navigation map, resumable rounds | `/explore`, `workspace/knowledge.py` (pages, notes, workflows, nav_items), `tools/qa.py` (save_workflow, save_navigation) | Level 2, partly. Map is text, elements have no saved locators. |
| **Hunter** (generate, execute) | Design cases from workflows, run them, import team cases, senior-QA review with a deterministic lint, suites, run order | `services/qa.py`, `history/cases.py`, `analysis/case_review.py`, `history/suites.py`, `history/case_import.py` | Level 1 to 2. No coverage model, no dedupe, no test lifecycle beyond draft/approved. |
| **Tracker** (reproduce, match history) | Deterministic replay through the same pipeline; re-check verdict by signals and quoted text; cross-run issue matching (new/open/not seen) | `orchestrator/replay.py`, `analysis/recheck.py`, `reporting/summary.py` (ADR-010) | Good design, fragile input: replay uses recorded element numbers, issue matching uses title similarity. |
| **Analyzer** (investigate, classify) | Page health rules (5xx/no answer on vital requests fail; 4xx reported), loop detection | `tools/browser.py` page health, `orchestrator/agent.py` | Level 1. No failure taxonomy, no classifier, no differential re-run. Blueprint 6.5 planned it; not built. |
| **Guardian** (regression, release) | Schedules, `sentinel watch`, auto mode repeating approved cases every N minutes and reporting changes, project summary | `services/schedules.py`, `services/auto.py`, `reporting/summary.py` | Level 1 to 2. No release assessment, no change detection, no impact selection. |
| **Evolver** (learn, refine) | `remember` notes, workflows, model self-ranking (models exam) | `workspace/knowledge.py`, `llm/exam.py`, `llm/stats.py` | Weak for the app: notes are free text with a source label, no evidence IDs, no confidence, no expiry. Only the last 15 notes reach the prompt. |
| **Sentinel Core** (plan, coordinate, verify) | One agent loop (plan then act), the tool pipeline (validate, policy, adapter, evidence, audit), auto mode job queue with stages, retries, resume, honest states | `orchestrator/agent.py`, `tools/pipeline.py`, `services/auto.py`, `history/auto.py` | The strongest part. `AutoService` is already a small mission runner. |

### Foundations that are strong and should be kept as they are

- **The tool pipeline** (rule 4). Every action is validated, policy-checked, evidenced
  and audited in one place. This is exactly what supervised autonomy needs.
- **Ports and interface independence** (ADR-001). An unattended mission runner can use
  headless ports with no CLI changes.
- **Action-level risk** (ADR-024) and environment classes. The right base for
  authorisation envelopes.
- **Deterministic re-check** and **ADR-010 issue matching**. Correct philosophy:
  numbers and verdicts come from data, not the model.
- **Honest job states and resume** (ADR-022). The right pattern to generalise.
- **Model routing, backups, self-ranking** (ADR-021). Needed for long unattended runs.

### Foundation gaps that matter before any "guardian" work

These are places where the code and the blueprint disagree today. CLAUDE.md says to
stop and ask when that happens, so I am listing them for your decision:

| Gap | Blueprint says | Code has | Why it matters for the vision |
|---|---|---|---|
| Verification statuses | Verified, Observed, Suspected, Unverified, Rejected (9.2) | Unverified, Verified, Rejected | A classifier's output must land as Suspected. Without it, model guesses and seen-once bugs look the same. |
| Task states | Adds AWAITING_APPROVAL, VERIFYING, REPORTING, PAUSED, CANCELLING | Queued, planning, executing, done, failed, cancelled, interrupted | Level 3 needs pause and verify as real states. |
| Checkpoint and resume inside a task | State checkpointed after every step (3.2) | Steps are stored, but the conversation is not; a task cannot resume mid-loop. Only auto jobs resume, by stage. | Long missions will be interrupted. |
| Emergency stop watchdog, process registry | Required before Phase 5 (2.4) | Esc in chat, no watchdog, no process registry | Required before unattended runs. |
| Migrations | SQLAlchemy + Alembic | Hand-written `ADDED_COLUMNS` | An app model with many tables will outgrow this quickly. |
| Normalised `TestRun` and framework parsing | Phase 3 | Not built | The Analyzer is most valuable on the team's existing CI runs, not only on Sentinel's own runs. |
| Code health | Thin services | `services/chat.py` is about 2,000 lines, `services/qa.py` about 830 | Adding units on top of this will make it worse. Split before extending. |
| Branch state | Phases merge to main | `main` is at day 2; five stacked PRs (#3 to #7) are open | Large architecture work on an unmerged stack is risky. Merge first. |

---

## 4. Units: module, service, workflow or agent?

My rule: **a separate agent is justified only when a capability needs a different
permission envelope, a different runtime, or must run at the same time as the main
loop.** None of the six meet that bar today.

| Unit | Recommended form | LLM involved? | Reason |
|---|---|---|---|
| Scout | **Workflow** (explore mission) running on the existing agent loop, writing to an **App Model** store | Yes, for navigation and reading screens | It is an agent task with a specific instruction and tool set, which is what the loop already does. |
| Hunter | **Service** (`QAService`, split) + **workflow** (design and run). Generation is an LLM step; execution should mostly be deterministic replay | Generation yes, execution ideally no | Running approved tests through the model every time is slow, costly and non-reproducible. |
| Tracker | **Domain module**, deterministic: fingerprints, issue store, replay, re-check | No | Matching and reproduction must be reproducible from data (rule 6). |
| Analyzer | **Domain module** (rules + differential re-run) with an optional **LLM step** that writes a hypothesis | Optional, output is Suspected | Classification that depends on a model call cannot be trusted or measured. |
| Guardian | **Report builder + rule engine** over stored records | Narrative only | A release assessment is arithmetic over verified data plus coverage. |
| Evolver | **Not a unit.** Learning = provenance, confidence and decay in the app model, plus scheduled maintenance jobs (expire stale facts, retire dead tests, recompute priorities) | No | A component that autonomously changes Sentinel's strategy is the hardest thing to debug and the easiest way to amplify its own mistakes. |
| Sentinel Core | **Mission runner** (generalised `AutoService`) + the existing agent loop | Planner proposes, rules decide | See section 5. |

Later candidates for a genuinely separate agent or process, only when needed:

- **Security testing**, if it ever goes beyond passive checks: different permissions,
  different legal risk, should be isolated.
- **Performance testing**: a separate process (k6 or Locust), not an LLM agent.
- **Android and web in parallel** (from `plan-test-modes.md`): this is parallel
  sessions under one loop or one mission, not a second agent.

For naming: keep "Scout", "Hunter" and so on in the chat's skill groups, reports and
docs if you like them. Name packages by function (`appmodel`, `triage`, `coverage`,
`missions`, `release`) and keep a mapping table in the docs. That keeps the identity
without letting the metaphor dictate the code.

---

## 5. How Sentinel Core should coordinate

Today: a user (or auto mode) gives a task, the agent plans and runs it. `AutoService`
already chains learn, design, run, save per feature, with retries and resume.

Target: one more level above tasks, a **Mission**.

```
Mission  (goal, scope, authorisation envelope, budget, trigger)
  └─ Stages  (typed: explore, design, run-suite, triage, recheck, assess, report)
       └─ Tasks  (one agent loop or one deterministic job each)
            └─ Steps  (tool calls through the pipeline, as today)
```

How it works:

1. **Stage kinds are a fixed menu**, each a known workflow with known tools and limits.
   The planner model chooses and orders stages from this menu and fills their
   parameters. It cannot invent a new kind of stage. This keeps autonomy inside
   things you have tested.
2. **The next stage is chosen by rules first, model second.** Rules handle the obvious
   (a failure was seen, so run triage; a fix is claimed, so run re-check; the app
   changed, so run impacted regression). The model is asked only when rules allow
   several options, and it must pick from them.
3. **Everything is persisted** in the job and stage tables (generalise `history/auto.py`)
   so a mission resumes after a crash, exactly as auto jobs do now.
4. **Budgets** per mission: model tokens, wall time, number of actions, number of new
   test cases. When a budget runs out, the mission ends PARTIAL with a clear report.
5. **Authorisation envelope** per mission: which environments, which permissions,
   until when. Stored as data, shown at the start, expires. Production stays look-only.
6. **Unattended approvals deny by default** and go to a **proposal queue**: "Sentinel
   wants to add 6 cases for Approvals", "Sentinel wants to try the Delete path on
   staging". You approve in a batch when you return (fits ADR-014's one-yes style).
7. **Verification is a stage, not a claim.** A mission cannot report a bug as Verified
   or a fix as confirmed unless a deterministic re-check stage produced that status.

This is an extension of what exists, not a rewrite. The agent loop, pipeline, policy
and evidence store stay untouched.

---

## 6. Application knowledge and long-term learning

### 6.1 Replace notes with a typed App Model

Entities, each with a stable ID:

| Entity | Example | Key fields |
|---|---|---|
| Screen | "Invoices list" | URL pattern, title, role(s) that can see it, structure fingerprint |
| Element | "Approve button on Invoice detail" | locators (primary + fallbacks + strength, from `plan-testing-fixes` slice 2), label, kind |
| Workflow | "Approve an invoice" | ordered steps referencing screens and elements, roles, business purpose |
| API endpoint | `POST /api/invoices/{id}/approve` | method, path template, statuses seen, response shape fingerprint |
| Role | "Society Manager" | screens and actions allowed (expected vs observed) |
| Data entity | "Invoice" | which screens and APIs show or change it |
| Issue | "Approve returns 500 when amount is 0" | fingerprint, linked workflow, element, endpoint |

Edges: workflow uses screen and element; element triggers endpoint; endpoint touches
data entity; issue affects workflow. This is enough to answer "what is related to the
approval workflow" with a query, which is what your adaptive example needs.

Storage: SQLite tables, not a graph database and not a vector store. At one app's size
(hundreds of screens, thousands of elements) plain tables and SQLite full-text search
are fast and inspectable.

### 6.2 Every fact carries provenance and confidence

Each row has: source (observed, imported, human, inferred), task and evidence IDs,
first seen, last confirmed, times confirmed, times contradicted, status.

Rules:

- **Observed** facts come only from tool observations (pipeline output), never from
  model prose.
- **Inferred** facts (the model's interpretation, such as "this is the approval
  workflow") stay marked inferred until a human confirms them or they are confirmed by
  observation several times.
- **Human-confirmed** facts are pinned and never overwritten by a run; a contradiction
  creates a question for you instead.
- **Decay**: a fact not confirmed in N runs or since the last detected app change is
  marked stale and is re-checked, not trusted.
- **Contradiction** (a known element no longer found, a role now sees a screen it
  should not) is itself a signal: either an app change or a finding.

### 6.3 What the model sees

Today `prompt_context` puts up to 60 navigation lines, 25 pages and 15 notes into every
prompt, whatever the task. That will not scale and it dilutes attention. Target:
retrieve only the slice relevant to the task (the workflow, its screens, elements and
known issues, plus a short app summary). This is a query on the app model, not RAG.

### 6.4 What "learning" means, precisely

Learning = the app model, the issue history and the test statistics getting more
accurate over time, and priorities being recomputed from them. It does not mean
training models (ADR-009 stands) and it does not mean Sentinel rewriting its own
prompts, policies or test oracles.

---

## 7. Adaptive test generation without junk tests

The problem with LLM test generation is not producing tests; it is producing too many
similar, weakly asserted, flaky ones that erode trust. Controls:

1. **Coverage keys.** Every test case maps to explicit keys: workflow, step or element,
   condition (happy path, empty, too long, wrong format, duplicate, no permission,
   boundary), role. Generation is asked only for keys not yet covered. Two cases with
   the same keys are duplicates by definition. This replaces "please don't repeat
   yourself" in a prompt with a database check.
2. **Normalised step signatures** catch near-duplicates the keys miss (same elements,
   same order, same data class).
3. **Deterministic oracles.** A generated case must state checks Sentinel can evaluate
   without the model: a text that must appear, a request that must return 2xx, a
   value that must equal another page's value, a page health rule. Cases whose only
   expectation is "should work correctly" are rejected by the lint (extend
   `case_review.lint_cases`).
4. **A lifecycle:**
   `proposed → candidate (passes deterministic replay 2 to 3 times on an unchanged
   build) → approved (human, in a batch) → active → quarantined (flaky) → retired`.
   Nothing generated enters regression without your approval in the first versions.
5. **Flakiness measured**, not guessed: same case, same build, different results means
   flaky. Flaky cases are quarantined and reported, never silently retried to green.
6. **Value tracking.** For each case: unique coverage keys, defects it found, runtime,
   flake rate. Cases with no unique coverage and no defects in N runs are proposed for
   retirement. A suite should get better, not only bigger.
7. **Budgets.** A cap on new cases per mission and per feature (auto mode already has
   12 per feature; keep a cap like that everywhere).

### Your approval-workflow example, made concrete

| Your step | How it should work |
|---|---|
| 1. Record the workflow | The issue is linked to a workflow ID in the app model (not a text match). |
| 2. Understand dependencies | Query the edges: screens, elements, endpoints, data entities, roles of that workflow. |
| 3. Related components and APIs | Same query, one hop further (other workflows using the same endpoints or entities). |
| 4. Expand regression coverage | Raise the priority of existing cases on those keys first. Only then look for uncovered keys. |
| 5. Generate scenarios | Propose cases only for uncovered keys near the failure, capped, as proposals. |
| 6. Prioritise | A risk score computed from data (section 8.3), not a model opinion. |
| 7. Verify recurrence | Re-check the fingerprinted issue each run; after K clean runs on new builds, the hotspot cools down. |

Guardrails: count **distinct fingerprinted issues that are Verified or Observed**, not
raw failures. Ten failures from one bug, or from one broken locator, or from a staging
outage, must not create a hotspot. Suspected and environment failures do not count.
Hotspots decay over time so the suite does not drift permanently towards one area.

---

## 8. Failure classification and investigation

### 8.1 Categories

| Category | Typical evidence |
|---|---|
| Product defect | Wrong value or text, 4xx/5xx from the app's API on a valid request, validation missing, behaviour differs from a confirmed workflow |
| Automation defect | Element not found, locator healed or failed, timing (element appeared later), wrong page before the action |
| **Agent defect** (new, important) | Model chose a wrong element, looped, invented a step, misread a page. Your system has this category; most tools do not. |
| Environment | 502/503/504, gateway pages, maintenance pages, server unreachable, certificate errors |
| Network | DNS failure, connection reset, timeouts across unrelated requests |
| Test data | Precondition missing, 409 duplicate, record not found, data from another run |
| Access | Redirect to login, 401/403 for a role that should have access (could also be a product defect: check against the role matrix) |
| Unknown | Not enough evidence; stays Suspected |

### 8.2 Pipeline

1. **Collect deterministic signals** at the failing step: page health, HTTP statuses,
   console errors, failed requests, locator outcome, page identity, login state,
   timings. Most of this is already captured in observations.
2. **Rules classify** where the signals are unambiguous (a 503 on every request is
   environment; a missing element whose locator also fails on a fresh load is
   automation or app change).
3. **Differential re-runs** settle the rest, cheapest first: retry the same step;
   deterministic replay of the whole case; fresh browser session; compare with the
   last green run of the same case (what changed: build, data, element, endpoint
   response); run a known-good "canary" case to test the environment.
4. **The model writes a hypothesis** only for what is still ambiguous, citing evidence
   IDs, and its result is stored as Suspected with a confidence.
5. **Promotion** to a confirmed category only by deterministic re-check or by you.
6. **Measured** against a labelled set (blueprint Phase 3: 20 seeded failures, 80%
   agreement). Track the confusion matrix over time; it is the Analyzer's health.

### 8.3 Fault localisation instead of "root cause"

What Sentinel can honestly report from the outside: the first failing step, the
request that failed and its response, the screen and element, the role, the first
build where it failed (if builds are tracked), and related issues. With repository
and log access later: map endpoints to code with tree-sitter and diff between builds.
Call this "probable location", not "root cause", in reports.

---

## 9. Monitoring application changes

Signals, cheapest and most reliable first:

1. **Build identity.** A version string in the page, a `/version` or health endpoint,
   the APK's versionCode, or a CI webhook. Set per project in the profile. One cheap
   request per check, no model.
2. **Structural fingerprints** from a read-only, model-free sweep of known screens: the
   navigation map, each screen's element set (by saved locators), API endpoints seen
   with status and response shape. Compare with the app model; differences are
   "changed screens" and "new or removed endpoints".
3. **Repository and CI** (later, when a project gives access): changed files mapped to
   endpoints and screens.
4. **Visual diffs**: avoid for now. Very noisy (dates, counters, ads) and expensive to
   triage.

Change then drives **impact selection**: changed screen or endpoint, to workflows using
it (app model edges), to the active cases covering those workflows, run first. That is
test impact analysis, and it is the real meaning of "adapt the strategy to changes".

Continuous LLM exploration "just in case" is the wrong default: expensive, noisy, and
on production it raises the risk of unintended writes. Explore when the structure
changed or on a slow schedule on staging.

---

## 10. What Level 3 actually needs

| Need | Current | Change |
|---|---|---|
| Durable missions | Auto jobs with stages | Generalise into the Mission runner (section 5) |
| Triggers | Time schedules | Add build change and structure change triggers |
| Budgets | Step limits per task | Token, time, action and new-case budgets per mission |
| Authorisation envelope | Grants per run, env classes | Per-mission, expiring, shown up front; production look-only enforced at network level (`plan-testing-fixes` slice 1) |
| Unattended approvals | One yes per run | Deny by default + proposal queue |
| Emergency stop | Esc in chat | Watchdog process + process registry (blueprint 2.4) |
| Resume inside a task | Not possible | Persist loop state per step, or keep tasks short enough that stage-level resume is enough (simpler; I'd do this) |
| Test data lifecycle | Test data allowed on test/local | Tag data Sentinel creates, clean up after, never reuse another run's records blindly |
| Reproducibility | Model may switch mid-run (ADR-021) | Record model per task; pin the model within a mission when results are compared across runs |
| Self-monitoring | Model stats, token use | Agent reliability metrics: loop rate, invalid-action rate, Suspected-to-Rejected rate, flake rate |
| Evaluation harness | Fixture app, unit tests | Seeded-bug benchmark run on every change to the agent, prompts or models |
| Release assessment | None | Rule-based report: blockers, open Verified issues by severity, coverage of critical workflows, regressions since last release, confidence. Outcomes: "blockers found", "no known blockers in covered scope", "not enough coverage to say". |

---

## 11. Recommended target architecture

```
Interfaces (CLI, chat)                         unchanged, thin
        │
Services                                       split chat.py and qa.py first
  Missions │ Explore │ QA (design, run, suites) │ Triage │ Release │ Knowledge │ Reports
        │
Mission runner  ──── rules pick next stage, planner picks among allowed options
        │            budgets, envelope, proposal queue, persisted stages
        │
Agent loop (one)  ── unchanged: plan, act, observe through tools.invoke()
        │
Tool pipeline     ── unchanged: validate, policy, adapter, evidence, audit
        │
Deterministic domain modules (no LLM):
  appmodel   typed entities, provenance, confidence, decay, fingerprints of structure
  locators   locator map + self-heal records (plan-testing-fixes slice 2)
  issues     finding fingerprints, issue lifecycle, recurrence (replaces title matching)
  triage     signals → rules → differential re-run plan → Suspected/confirmed
  coverage   coverage keys, dedupe, case lifecycle, flake and value stats, risk score
  change     build identity, structure diff, impact selection
  release    assessment rules over verified records
        │
Storage: SQLite + Alembic, one DB per project (as today)
Eval: seeded-bug fixture app + labelled failures, run in CI
```

The LLM appears in exactly three places: the agent loop (exploring, executing new
cases), test design, and hypothesis writing in triage. Everything that decides a
status, a count, a priority or a verdict is deterministic.

---

## 12. Component-by-component gap analysis

| Component | Have | Missing | Effort | Extend or new |
|---|---|---|---|---|
| Agent loop | Plan, act, loop guard, honest end states | Persisted loop state (optional), model recorded per task | S | Extend |
| Tool pipeline, policy, risk | Complete for actions | Network-level write blocking for look-only | M | Extend (planned slice 1) |
| Locators | Element descriptions per page | Locator map, fallbacks, strength, heal records | M | New (planned slice 2) |
| App model | pages, notes, workflows, nav_items tables | Typed entities, edges, provenance, confidence, decay, API endpoints, roles | L | Evolve `workspace/knowledge.py`; migrate existing tables |
| Findings and issues | Findings, 3 statuses, title matching | Observed/Suspected, fingerprints, issue lifecycle, link to app model | M | Extend |
| Replay and re-check | Deterministic replay and verdict | Replay by locator, not step element number | S after locators | Extend |
| Triage | Page health, loop detection | Taxonomy, rules, differential re-run, labelled eval set | L | New module |
| Test cases | Design, import, review lint, suites, run order | Coverage keys, dedupe, lifecycle states, flake and value stats, oracle lint | M to L | Extend |
| Framework results | None | Normalised TestRun, JUnit/TestNG/Playwright/Newman parsers | L | New (blueprint Phase 3) |
| Change detection | None | Build identity, structure sweep, diff, impact selection | M | New |
| Missions | Auto jobs (stages, retries, resume) | Typed stage menu, rules for next stage, budgets, envelope, proposal queue, triggers | M | Generalise `services/auto.py` |
| Release assessment | Project summary | Rule set, coverage of critical workflows, confidence | M | New report on existing data |
| Runtime safety | Cancellation, Esc | Watchdog, process registry, recover command | M | Extend (blueprint 2.4) |
| Storage | Hand-rolled schema | Alembic migrations | S to M | Replace (as blueprint planned) |
| Evaluation | Unit tests, FakeLLM, fixture app | Seeded-bug benchmark, metrics tracked over time | M | New |
| Security checks | Action-risk policy (protects the app) | Passive security observations; later a scanner integration | M | New, later |
| Performance | Page timings | k6/Locust integration | M | New, later |

S = days, M = 1 to 2 weeks, L = 2 to 4 weeks for one developer with Claude.

---

## 13. Phased roadmap

This maps onto your three levels and keeps the blueprint's phases. Each stage ends at a
review gate, as you work now. Nothing here starts without your approval.

**Stage A: finish Level 1 properly (consolidate)**
- Merge the PR stack to `main`.
- `plan-testing-fixes` slices 1 and 2: network write-blocking, locator map with
  self-heal. These are prerequisites for everything below.
- Align with the blueprint: Observed and Suspected statuses, missing task states.
- Split `services/chat.py` and `services/qa.py` by job.
- Alembic.
- Exit test: replays survive small UI changes; look-only runs cannot write.

**Stage B: measure (the step most projects skip)**
- Seeded-bug benchmark on the fixture app (functional bugs, a flaky element, a
  staging-style 503, a data precondition failure, a permission bug).
- Metrics per run: bugs found, false findings, loop rate, cost, time.
- Exit test: one command prints the scorecard; it runs in CI with recorded responses.

**Stage C: Level 2 foundations (know the app, know the bugs)**
- App model v1 with provenance, migrated from today's tables; scoped prompt context.
- Finding fingerprints and issue lifecycle (replaces title similarity, as ADR-010
  already anticipated).
- Exit test: the same bug across 5 runs is one issue; knowledge shown per task is only
  the relevant slice.

**Stage D: Level 2 investigation**
- Triage module: taxonomy, rules, differential re-run, Suspected output.
- Normalised TestRun and parsers so it also works on the team's CI results.
- Exit test: 80% agreement on the labelled failure set (blueprint Phase 3 criterion).

**Stage E: Level 2 adaptation**
- Coverage keys, dedupe, case lifecycle, flake and value stats, oracle lint.
- Risk score and hotspot rule (your approval-workflow example).
- Exit test: generating twice for the same workflow adds no duplicates; a seeded
  hotspot raises priority and cools down after clean runs.

**Stage F: Level 3, supervised**
- Change detection and impact selection.
- Mission runner (generalised auto mode), budgets, envelopes, proposal queue, triggers.
- Watchdog and process registry.
- Release assessment report.
- Exit test: a build change on the fixture app triggers impacted regression, triage
  and a release assessment overnight with no human input, and every status in the
  report traces to evidence.

**Later, each with its own approval:** passive security checks, then scanner
integration; k6/Locust performance runs; repository-aware fault localisation; other
specialised agents (your parked multi-agent idea) on top of the same base.

---

## 14. Biggest risks and mitigations

| Risk | Why it is real here | Mitigation |
|---|---|---|
| Metaphor-driven design | Six named units become six prompts and packages, then a hidden multi-agent system | Units as workflows and vocabulary; functional package names; rule 1 stays |
| Self-reinforcing mistakes | Sentinel learns from its own false findings, raises priority on them, generates tests around them | Only Verified/Observed fingerprinted issues feed learning; inferred facts stay inferred; decay |
| Suite bloat and flaky generated tests | LLMs generate plausible but redundant cases | Coverage keys, lifecycle, flake quarantine, value tracking, caps |
| Trust erosion from false positives | One noisy week and the team stops reading reports | Suspected kept out of headlines (blueprint 9.2); measure false-finding rate |
| Model variance | Backup switching (ADR-021) changes behaviour mid-run | Record model per task; pin within a mission for comparisons |
| Cost of autonomy | Continuous LLM exploration and execution | Deterministic replay for regression (zero tokens), LLM only for new work, budgets |
| Writes during unattended runs | Shared staging data polluted, or worse, production | Network-level blocking, envelopes, tagged test data and cleanup, deny by default |
| Prompt context growth | Whole app summary in every prompt today | Scoped retrieval from the app model |
| Brittle element identity | Replay by step element numbers | Locator map before any learning work |
| Overclaiming | "Root cause", "release is safe" | "Probable location", "no known blockers in covered scope" with coverage and confidence |
| Scope for one developer | The vision is several products | Stages with exit tests; security and performance deferred; benchmark keeps effort honest |
| Unmerged foundation | Five open stacked PRs; main at day 2 | Merge before Stage C |

---

## 15. What not to build

- **Six independent agents, a lead agent, or agent-to-agent messaging.** Not now. One
  loop with typed workflows does the same job with far less to debug. Revisit only
  when a capability needs its own permissions or runtime.
- **An "Evolver" that changes prompts, policies, oracles or strategy by itself.**
  Learning changes data and priorities; humans change rules.
- **Vector databases, embeddings, RAG pipelines, graph databases.** SQLite tables and
  full-text search are enough at this scale and stay inspectable.
- **Fine-tuning or reinforcement learning** (ADR-009 already says no).
- **LangGraph or another orchestration framework.** The hand-written state machine and
  auto job queue are the right size (ADR-002 spirit).
- **LLM-driven exploits or active attack testing.** Passive checks first, real scanners
  later, behind explicit grants.
- **"AI performance testing."** Use a load tool.
- **Visual AI diffing across all screens.** Noisy, costly; structure diffs first.
- **A binary "safe to release" verdict.**
- **Auto-promotion of generated tests into regression.** Human approval stays, in
  batches.
- **Running approved regression through the model every time.** Replay them
  deterministically; use the model only when replay cannot proceed.
- **A dashboard or web UI** before v1.0 (rule 10). Reports and the chat are enough.

---

## 16. Decisions for you

1. Accept "units as workflows and vocabulary, functional package names, no Evolver
   unit" instead of six architectural units?
2. Accept Stage A (merge the stack, finish testing-fixes slices 1 and 2, align with the
   blueprint, split chat and QA services, Alembic) as the next work, before any new
   capability?
3. Should Stage B (the benchmark) come before the app model, as I recommend, or after?
4. If you agree, the next step would be ADRs for: app model with provenance (extends
   ADR-009), mission runner (extends ADR-018), failure taxonomy, generated-test
   lifecycle, release assessment wording. I would write them only after your OK.
