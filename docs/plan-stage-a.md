# Plan: Stage A, consolidate before new capabilities

Status: approved by Parth, 17 Dec 2026 (with the recommended answers to the open questions). Source: the guardian assessment
(`assessment-guardian-architecture.md`, section 13, Stage A), which Parth approved, plus
his request for on-device logs and continuing unfinished work after an update.

This plan absorbs slices 1 and 2 of `plan-testing-fixes.md` and follow-up F1 from
`plan-review-fixes.md`. Slices 3 and 4 of testing-fixes, the test modes plan, the
17-skill additions and workflow guides for manual testers come after Stage A.

Goal of Stage A: no new testing features. Make what exists safe, traceable and stable
enough that the app model, triage and smarter test generation (Stages B to F) can be
built on it.

---

## Order

| Slice | What | Why this position |
|---|---|---|
| A0 | Merge the PR stack into `main` | Everything else builds on one clean base |
| A1 | Logging + "continue unfinished work" | Makes every later slice easier to debug on your PC |
| A1b | Plain-language screen output | Technical detail moves to the logs from A1; the screen speaks plainly |
| A1c | Fewer /commands, more done automatically | Same reason: less to learn, less to type |
| A2 | Plumbing: database migrations, split `chat.py` and `qa.py` | No behaviour change; must come before slices that add tables |
| A3 | Block writes in look-only runs + F1 (Enter submits a form) | Safety before more autonomy |
| A4 | Locator map with self-heal, replay by locators | Stable element identity, needed by everything in Stages C to F |
| A5 | Finding and task statuses aligned with the blueprint | Needed before triage can output "Suspected" |

One slice at a time, review after each, as usual. Each slice is one PR on top of `main`.

---

## A0. Merge the PR stack

Today `main` is at day 2. `one-command-chat` (PR #7) already contains #3, #4, #5 and #6:
56 commits, about 140 files.

1. I run every gate on the tip of `one-command-chat` and post the results.
2. You merge in order: #5, then #6, then #7. GitHub moves each next PR onto `main`
   by itself. #3 and #4 then show as merged because their commits are in `main`.
   (I can't merge: you do the merging, as before.)
3. Your launcher keeps working: after this it should pull `main`. I change the
   launcher's branch in the same step, and tell you the one command to switch your
   checkout once.

Exit: `main` has everything, all gates pass on `main`, your `sentinel` starts from `main`.

---

## A1. Logging and continuing unfinished work

**Logs (on your PC only):**
- `Sentinel\logs\sentinel.log`: Python's standard logger, the usual line format
  (`2026-12-17 17:45:02 INFO  sentinel.services.auto  Feature "Approvals": design done`).
  A new file each day, the last 14 kept, 10 MB cap per file.
- Logged: start-up, version (git commit) and update result, settings check, model calls
  (model, time, tokens), backup switches, approvals asked and answered, each run's
  start and end, every error with its full traceback.
- `projects\<name>\logs\<task>.log`: a readable log per run next to the existing
  `.jsonl` (steps, decisions, evidence IDs, result).
- Secrets: the same redactor as evidence. A test plants a fake key and password and
  checks they never reach any log file.
- Screenshots never go in logs; log lines name evidence IDs.
- `/logs` shows the last 40 lines in chat; `/logs open` opens the folder.
  Plain words work too ("show me the log").
- `--debug` (or `/debug on`) writes DEBUG lines too, for when something goes wrong.

**Continue unfinished work:**
- At start-up, after the update check, Sentinel looks for: auto jobs not DONE, suite
  runs not finished, tasks a crash left running (marked INTERRUPTED).
- It shows them with numbered options (your preference):
  `Unfinished: auto job "Approvals, Invoices" (1 of 2 features done).`
  `1 Continue  2 Show what was done  3 Leave it`
- Continue uses the existing resume (`/auto resume`, suite resume). An interrupted
  single run restarts from its beginning (resume inside a run is not in Stage A; see
  open question 3).
- The log records which version did what, so after an update you can see where a
  run's behaviour changed.

Exit tests: log file created and rotated (fake clock); canary secrets absent from all
logs; crash mid-auto-job then restart shows the prompt and Continue finishes the job
(headless test); `/logs` headless test.

ADR-025: logging and start-up recovery.

---

## A1b. Plain-language screen output

Parth: "half of what is generated is not understandable". Today the screen shows the
machinery: tool names and raw arguments (`> browser_click {'element': 'e26'}`),
element numbers, lists of evidence IDs (`ev_0007376d4492, ev_8e323bf7b664`), permission
names in approvals, and model text in whatever style the model chooses.

Rule: **every line starts with a plain sentence saying what Sentinel is doing or found.
The URL and the element's locator stay on screen, on a dimmer line under it (Parth, 17
Dec: keep URLs and locators, but explain in plain language).** Tool names, raw JSON
arguments, element numbers (`e26`) and evidence ID lists move to the log (A1) and the
report.

| Today | After |
|---|---|
| `> browser_click {'element': 'e26'}` / `ok Done: clicked e26: a 'shield_person Roles & Permissions' -> /app/admin/roles-permissions` / `ev_0007…, ev_8e32…` | `Opening "Roles & Permissions" from the menu ... done` / dim: `/app/admin/roles-permissions · link "Roles & Permissions" (#nav-roles)` |
| `failed Denied: Delete on https://… (staging) is not allowed. This action deletes data; a person must allow it.` | `Skipped "Delete invoice": it would delete data, and this run may not delete.` |
| `Approval needed: browser_click -> https://… needs Delete (Delete on a staging target: this click deletes)` / `Allow? yes once, no, all like this` | `Sentinel wants to click "Delete invoice" on your staging site. This deletes data.` / `1 Yes, once  2 No  3 Yes, for this site until I close Sentinel` |
| Finding with evidence IDs | `Problem found: Saving a leave request shows "Server error" (Leave > Apply). Proof saved: 2 screenshots.` |
| Python error text | `Something went wrong while opening the page. Details are in the log (/logs).` |

How:
1. **One wording table** for every tool and event (an extension of `_PLAIN` in the
   agent): what to say when it starts, succeeds, is skipped, fails. Element names come
   from the label Sentinel already reads, never `e26`.
2. **URLs and locators stay**, on a dim line under the plain sentence (page address,
   then the element's best locator: test-id, id, or role + label, from A4). Evidence
   ID lists leave the screen; they stay in logs and reports, and `/details` (or
   `/debug on`, from A1) shows the full technical view.
3. **Model text gets style rules** in the prompts (short sentences, no tool names, no
   IDs or JSON, say what was done, what was found, what comes next), **plus a check in
   code** that removes tool names, JSON, raw IDs and over-long replies before they are
   shown, because models do not always follow style rules.
4. **Approvals use numbered choices** (your preference) and say the effect in words
   ("this deletes data"), not permission names, and show the page address and the
   element's locator under it.
5. **The same words everywhere**: run, test case, problem found, proof, skipped,
   blocked. A short list in the docs so chat, reports and Excel match.

Exit tests: recorded runs rendered with the new wording contain no tool names, element
numbers, evidence IDs or JSON on screen (headless test over the progress events);
every step line has a plain sentence first and keeps its URL and locator; model
replies with JSON or tool names are cleaned; approvals show numbered choices.
Your check: run one `/auto` and tell me any line that is still unclear.

ADR-026: plain-language screen output.

---

## A1c. Fewer /commands, more done automatically

Parth: "reduce some /commands and make some of the requirements handled without telling
them". Today there are about 32 commands. Target: 10, plus /help and /exit. Plain
sentences keep working for everything, as now.

**Kept (10):**

| Command | Does | Replaces |
|---|---|---|
| `/login [ROLE]` | Save a test login (password hidden) | `/logout` becomes an option inside it |
| `/open [NAME or URL]` | Switch app; no name lists your apps | `/projects`, `/demo` (listed as "practice site") |
| `/explore [AREA]` | Learn the app's menu and workflows; shows what was written down at the end | `/workflows` |
| `/qa AREA` | Write scenarios and test cases for you to review | (unchanged) |
| `/test A, B [--every MIN]` | Hands-off: learn if needed, design, run, re-check failures, save reports and Excel/Word | `/auto`, `/run`, `/runall`, `/runcases`, `/approve`, `/schedule`, `/auto resume` |
| `/import FILE` | Your own cases (or drag the file in); reviewed, then run in order, results in a copy | `/runfile` |
| `/suite save/run/show NAME` | Locked case sets in run order | `/suite export` (automatic, see below) |
| `/findings` | Problems found, with numbered actions: re-check, mark verified, reject | `/recheck`, `/verify`, `/reject` |
| `/status` | Recent runs, unfinished work, where the files are, report links | `/report`, `/summary`, `/cases` |
| `/settings` | Browser show/hide, models, logs | `/browser`, `/models`, `/logs`, `/suggest` |

**Handled without being asked:**

- **Reports, summary, Excel and Word** are written after every run, always. No `/report`,
  `/summary` or `/export`. `/status` says where they are.
- **Every new problem found is re-checked** by replay without the model straight away,
  so it lands as Verified or Observed without `/recheck`.
- **Unknown area?** `/qa` and `/test` explore it first by themselves.
- **Unfinished work** is offered at start-up (A1), so no `/auto resume`.
- **Login form on screen and no saved login?** Sentinel asks once to save one
  (password typed hidden, as `/login` does), instead of failing the run.
- **What to test next** is already offered as numbered options after every run, so
  `/suggest` goes.
- **Drafted cases** are approved with the run's one yes (ADR-014), so no `/approve`.

Old commands keep working for a while as hidden shortcuts that say which new command
replaced them, so nothing you are used to breaks on the day of the update.

Exit tests: headless test per kept command; each old command maps to its new one;
after a run, report, summary and Excel exist without any command; a new finding is
re-checked automatically.

ADR-028: command set and automatic steps (updates ADR-012, ADR-013, ADR-018).

---

## A2. Plumbing (no behaviour change)

**Database migrations.** Today new columns are added by a hand-written list. The app
model in Stage C adds several tables, so this needs a proper mechanism. Each project
database gets a schema version, and numbered migration steps run once on open, with a
backup copy of `project.db` taken before any migration. See open question 1 for which
tool.

**Split the two large services.** `services/chat.py` (about 2,000 lines) and
`services/qa.py` (about 830) become smaller services by job, for example: chat turn
handling, setup and projects, explore, logins, export; and for QA: design, run, import
and review, suites, reports. The CLI keeps calling the same entry points. Pure moves,
no logic changes; all existing tests must pass unchanged.

Exit: all gates pass with zero test changes (other than import paths); an old
project database from today's version opens and migrates; the backup file exists.

---

## A3. Block writes in look-only runs, and F1

From testing-fixes slice 1 and review follow-up F1.

- In look-only runs (production targets, `/explore`, exploratory runs), the browser
  stops every POST, PUT, PATCH and DELETE to the site's own hosts before it leaves
  the browser, and records it: "this click tried to save: POST /api/invoices".
- A per-project allow-list for requests that only switch context (for example a
  society switch or a search that uses POST). Shown in the project screen.
- Blocked requests appear in the observation (so the model knows) and in the report.
- F1: pressing Enter in a form is judged by that form's submit button, action and
  names, with the same word lists as clicks. Acceptance criteria as written in
  `plan-review-fixes.md` F1.
- F2 (an HTTP write tool) stays tracked for the API-testing step; no write tool is
  added in Stage A. Network blocking already covers writes the page itself makes.

Exit tests (real browser, fixture app): a delete button in a look-only run is
stopped at the network and recorded; a POST search on the allow-list works; Enter in a
delete form is denied unattended; Enter in a search form works.

ADR-029: network-level look-only mode.

---

## A4. Locator map with self-heal

Status: built 21 Dec 2026 as ADR-030 (pulled forward in the investigator thread).

From testing-fixes slice 2.

- For every element Sentinel reads, it saves a locator record: page, element name,
  primary locator (data-testid, id, name), fallbacks (role + label, text, CSS path,
  XPath) and a strength (strong, medium, weak).
- Replay, re-checks and suite runs find elements by saved locators, not by the step's
  element number. If the primary fails, fallbacks are tried in order; a fallback that
  works is recorded as "healed" with the old and new locator, and shown in the report.
  Never silent.
- `/locators` lists weak ones; the workbook gets a Locators sheet the team can give to
  developers to ask for test IDs.
- Android: the same from `uiautomator dump` (resource-id, content-desc, text).
- The model still chooses elements by number in new runs; locators are saved from its
  choices.

Exit tests (fixture app): rename an element's id between two runs; the replay heals
by label and reports it; remove the element; the replay says "could not replay", not
"passed".

ADR-030: locator map and self-heal.

---

## A5. Statuses aligned with the blueprint

**Findings** get the blueprint's five statuses (section 9.2):

| Status | Meaning | In headline counts |
|---|---|---|
| Verified | Reproduced by deterministic re-check, or confirmed by a person | Yes |
| Observed | Seen once, with evidence (screenshot or failing request) | Yes, labelled |
| Suspected | Inferred, partial evidence | No, listed separately |
| Unverified | An action's result could not be confirmed | No |
| Rejected | Refuted by re-check or a person; kept for the record | No |

Existing findings migrate: Unverified with evidence becomes Observed; without evidence
becomes Suspected. Reports, summary and Excel/Word show the new statuses.
The rule stays: the model can never set Verified.

**Tasks:** add `awaiting approval` and `verifying`, which have real moments in today's
code (waiting on a yes, running a re-check). The blueprint's other states (paused,
reporting, cancelling) are not used by anything yet; I'd mark them "later" in the
blueprint rather than add unused states.

Exit tests: a migrated database shows the right statuses; headline counts leave out
Suspected; a re-check that reproduces moves Observed to Verified.

ADR-031: finding statuses (updates the findings part of ADR-011 and ADR-022).

---

## Gates (every slice)

ruff check and format, pyright strict, import-linter, pytest with core coverage of at
least 80%, a headless test for every new command, no live model calls in tests.
Plans and ADRs go into `docs/` in each slice's PR.

## Not in Stage A

App model, finding fingerprints, triage, coverage keys, change detection, missions,
release report, test modes, multi-role logins, control coverage, data checks,
workflow guides for manual testers. All come after, each with its own plan.

## Open questions

1. **Migrations tool.** The blueprint names SQLAlchemy + Alembic, but the code uses
   plain `sqlite3`. Alembic would bring in SQLAlchemy just for migrations. My
   recommendation: a small built-in migration runner (numbered steps + SQLite's
   `user_version`), no new dependency, and update the blueprint to match. Or: adopt
   SQLAlchemy + Alembic as the blueprint says (bigger change, touches every store).
2. **Order.** A0 to A5 as above? The main alternative is locators (A4) before
   write-blocking (A3) if replays breaking bothers you more than safety right now.
3. **Resume inside a run.** Today an interrupted run restarts from the beginning; auto
   jobs and suites already resume by stage. I'd keep it that way (runs are short) and
   not add mid-run resume. OK?
