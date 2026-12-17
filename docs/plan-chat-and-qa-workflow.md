# Plan: chat interface and QA workflow

Status: **approved and built** (15 Dec 2026). Parth chose the terminal chat and the approval gate after Design. Decisions: ADR-011 (test cases and replay re-check), ADR-012 (terminal chat). See "As built" at the end for differences from this plan.

## Why

Today each task is one command (`sentinel run "..."`). Parth wants two things:

- to talk to Sentinel the way you talk to a colleague, without retyping commands;
- a real QA workflow: understand the app, write test cases, run them, check failures again, then report.

Both are already in the blueprint: FR-01 ("interactive and one-shot" CLI) and use cases 1 to 4 and 6 in section 1.2 (assess, design, execute, investigate, report). Neither one breaks ADR-001. The chat runs **in the terminal**, so v1.0 stays CLI-only, and the workflow runs in the **single agent loop** (rule 1). It is not a multi-agent setup.

## Part A: `sentinel chat` (terminal chat)

```text
> sentinel chat -p demo-site
Sentinel  demo-site · planner nemotron-3-ultra · actor nemotron-3.5-super
you › test the login page
sentinel › Plan: 1. open login 2. wrong password 3. empty fields 4. correct login. Run it? [y/n/edit]
you › y
  ✔ step 1 opened login.html            ev_...
  ✖ step 2 "Login failed: undefined"   ev_...  → finding fd_...
sentinel › Done: 1 finding (medium). Report: ...  Want me to re-check it or add it to the nightly run?
you › recheck it
```

- **Plain-language turns.** Each message is either a question, which gets an answer from stored records (findings, runs, knowledge), or a task, which gets a plan to confirm and then a run.
- **Context carries over.** "recheck it", "do the same on products", "why did step 2 fail?" all refer to the last run. The conversation is stored per project, so it survives a restart.
- **Inline approvals and progress.** These reuse the existing ports (`ApprovalPort`, `ProgressSink`), so the chat layer contains no business logic (rule 2).
- **Slash commands** for quick actions without the model: `/status`, `/findings`, `/verify fd_x`, `/report`, `/summary`, `/schedule`, `/models`, `/help`, `/exit`.
- Ctrl+C stops the current run, not the chat.

Built as: `ChatService` (core, testable headless) + a thin Rich prompt loop in `interfaces/cli`. Tests drive `ChatService` with `FakeLLM`.

## Part B: the QA workflow

`sentinel qa -p demo-site "login and search"` (or say "do a full QA pass on login" in chat). It runs five stages and saves the result of each one, so you can stop after any stage and review:

| Stage | What Sentinel does | What you get |
| --- | --- | --- |
| 1. Assess | Explores the area, using what it already knows about the app (ADR-009), and maps pages, fields and flows | An app map saved to knowledge |
| 2. Design | Writes test cases: ID, title, priority, steps, expected result, test data | A **test-case table** you can review, edit or approve (`sentinel cases list/show/edit/approve`), and export to Excel |
| 3. Execute | Runs each approved case and records passed / failed / blocked per case, with evidence | Per-case results |
| 4. Investigate | Replays each failed case **without the model**: it repeats the recorded clicks and typing, then checks the same error again | A reproducible failure becomes **verified by re-check** (rule 5); a failure that doesn't repeat is marked flaky |
| 5. Report | Builds the task report plus a test-execution section (pass rate, cases by status and priority) and the project summary | HTML, PDF, and an Excel export of cases and results |

- Approval gate after stage 2 by default: Sentinel waits for you to approve the cases (`--auto` skips the wait, for scheduled runs).
- Saved cases are reused. Next time, "run the login cases" re-runs them without designing again, which makes them good for the nightly `watch` schedule (regression).
- `sentinel recheck fd_x` gives the stage 4 replay on its own, for any finding.

New records (SQLite, per project): `test_cases`, `case_runs`, `chat_messages`. Matches blueprint 6.3 (`TestRun` / `TestCaseResult`) and report type "Test Case Specification".

## Order and size

1. Workflow core: test-case records, design stage, execute per case, deterministic replay re-check (about 1 day)
2. Reports: test-case table and pass-rate charts in the task report, plus Excel export (half a day)
3. `sentinel chat` on top of the existing services (half to 1 day)
4. README, ADR-011 (test cases and replay re-check), ADR-012 (chat sessions), all gates, cmd test commands

## Not included

- Web or desktop GUI chat. That needs a change to ADR-001 and is planned after v1.0.
- Voice.
- Generating framework code (Selenium/Playwright scripts). That is blueprint Phase 3.
- TickBoxes as a target (still needs supervisor approval, decision 8).

## Open questions for Parth

1. Terminal chat now (recommended), or do you want to change ADR-001 for a local web chat page?
2. Should cases wait for your approval after Design by default (recommended), or run straight through?

## As built (differences from the plan above)

- Commands are split by stage: `sentinel qa design AREA`, `sentinel qa run`, `sentinel qa full AREA [--auto]`, `sentinel qa report [RUN]`, `sentinel qa recheck FINDING`, and `sentinel cases list/show/approve/retire/edit/export`.
- The QA run has its own report page (`reports/<qa run>/index.html`) and `cases.xlsx`, linked to each case's task report. It is not merged into the task report or the project summary yet, and has no PDF yet.
- Assess and Design are one task: the agent explores and saves `remember` notes, then writes cases.
- The re-check gives three results: reproduced (finding verified), not reproduced (likely flaky), could not replay.
- Chat proposals are shown as one line to confirm (y/n), not a plan you can edit; the plan is shown when the task starts. There is no `/schedule` command; `/cases`, `/approve`, `/run`, `/qa` and `/recheck` were added.
- The chat uses the planner model.
