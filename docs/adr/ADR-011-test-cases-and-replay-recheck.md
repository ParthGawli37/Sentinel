# ADR-011: Stored test cases and a deterministic replay re-check

- Status: Accepted
- Date: 2026-12-15
- Source: `docs/plan-chat-and-qa-workflow.md` Part B (approved by Parth)

**Decision.** The QA workflow keeps test cases as records (`test_cases`) and the result of each case run as records (`case_runs`, grouped in a QA run `qa_...`). Every stage runs as an ordinary task in the single agent loop:

1. **Assess + Design** (`sentinel qa design`): the agent explores the area and saves draft cases with a `save_test_case` tool that only that task gets.
2. A person approves cases (`sentinel cases approve`). `sentinel qa full` asks through `ApprovalPort`; `--auto` skips it; headless runs stop after Design.
3. **Execute** (`sentinel qa run`): each approved case is one task; the agent reports passed / failed / blocked with a `case_result` tool. If it never calls it, the task's own pass/fail is used; a crashed task is `error`.
4. **Investigate**: each failure is **replayed without the model**. The recorded actions on the system under test (`browser_*`, `http_get`, `android_*`) are sent again with the same arguments through `ToolPipeline.invoke`, so policy, evidence and audit apply as usual. The result is compared with the original run:
   - *reproduced*: every 4xx/5xx, console error, failed request and dialog seen before appears again, or the text the tester quoted appears again. The run's unverified findings become **Verified**, with a note naming the replay task (rule 5: a deterministic re-check).
   - *not reproduced*: the replay completed and the problem did not show (likely flaky).
   - *could not replay*: the page no longer matches the recording (element gone, page changed, denied).
5. **Report**: `reports/<qa run>/index.html` plus `cases.xlsx`, built only from these records (rule 6). The pass rate is passed / (passed + failed); blocked and error cases are shown but not counted.

`sentinel qa recheck fd_x` replays any finding's run up to the step that recorded it.

**Why.** Approved cases make runs repeatable and reviewable, and they suit the nightly `watch` schedule. Replaying without the model is the only re-check that is deterministic, so it is the only automatic way to mark a finding Verified.

**Consequences.**

- Replay repeats actions, not judgement. A bug that needs the model to notice something new will be "not reproduced" or "could not replay"; a person can still verify it.
- Signals are normalised (ports and IDs removed) so a different port or evidence ID does not break the match.
- Cases are test data only: the `data` field must never hold real accounts (rule 9).
