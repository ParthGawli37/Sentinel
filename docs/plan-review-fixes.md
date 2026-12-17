# Review fixes: verified findings and proposed plan

Checked against `one-command-chat` (PR #7), commit `ab3fc33`, on 17 Dec 2026. That is still the latest commit; nothing has changed since the review. No code has been changed yet.

Status: slices 1 and 2 built and checked (ADR-022, ADR-023). Slice 3 (ADR-024) is built but **not complete**: follow-ups F1 and F2 below are still open. All of it is in PR #8.

## 1. The three code findings

| # | Finding | Still there? | What I found |
|---|---------|-------------|--------------|
| P1 | Failed learning counted as success | **Yes** | `services/auto.py:239` returns true when `result.passed` is `False`, so a learn run that ends `finish(passed=false)` is marked DONE and is never retried. Impact is limited because learning is optional (design still runs), but the job record is wrong. |
| P1 | Failed requests ignored in browser health | **Yes, partly** | `tools/browser.py:102` leaves out `failed_requests`. The adapter already drops favicon noise (`is_noise`), but not analytics/ads hosts. It also never listens for `requestfailed`, so connection, DNS and CORS failures are not collected at all. |
| P2 | Job says DONE with blocked stages | **Yes** | `services/auto.py:147` always sets DONE. The existing test `test_failed_stage_is_retried_then_blocked_and_the_job_moves_on` asserts DONE for a job with a blocked feature, so the test has the bug built in too. |

### Two related bugs the review missed

- **An interrupted run is saved as finished.** `_run` returns `True` when the job is cancelled (`auto.py:224`), so `_attempt` marks the run stage DONE even if only part of the cases ran. `/auto resume` then skips it. Same risk for a design stage cut off halfway.
- **Resuming does not retry blocked stages.** `_feature` skips BLOCKED stages, so after a PARTIAL job the "Continue where it stopped" option does nothing useful.

## 2. The other review points

- **Hedged model requests keep running: true.** `llm/router.py` drops the losing requests, and `pool.shutdown(cancel_futures=True)` only cancels requests that have not started yet. A request that is already streaming keeps running in its thread until the model finishes. Also, streamed answers never record token usage (`client.py`, streaming path), and the main path is streamed, so usage is currently 0 everywhere. No cost is tracked anywhere.
- **Skill exam is 7 questions: true** (`llm/exam.py`). It is only one of the two signals; ADR-021 also ranks by real-run usability.
- **Checkpoints: partly there.** The job is saved after every stage (ADR-018), but not inside a stage. A stop during a 12-case run redoes the whole run.
- **"Fixed limit of 12 cases per feature": a prompt limit, not a hard cap.** `CASES_PER_FEATURE = 12` is passed as "write 3 to 12 cases" to the model.
- **Failure classes: missing.** Findings have a verification status, but nothing says product vs automation vs agent vs environment.
- **Application memory: mostly there.** Pages, navigation map, API hosts and workflows are stored (ADR-009, ADR-016). Roles, test data and regression history per case are not.
- **Action-level permissions: a real gap.** Permission is set per tool, not per action. Every `browser_click` is EXECUTE, so clicking a menu link and clicking "Delete employee" or "Pay" are the same thing to the policy. In `/auto` on staging, EXECUTE is granted automatically, so only the prompt ("do not save or delete anything") stops a destructive click.

## 3. Affected code and tests

- `services/auto.py`, `history/auto.py` (new `PARTIAL` status, `latest(unfinished=True)` SQL), `services/chat.py:1473` (shows "Continue" when not DONE)
- `tools/browser.py`, `adapters/browser/playwright_adapter.py`
- Tests: `tests/headless/test_auto.py` (1 test to update, new ones to add), `tests/headless/test_chat.py`, `tests/browser/test_interactions.py`, `tests/browser/test_adapter.py`
- Note: the 16 browser tests skip in my sandbox (no browser for that Playwright version). I can point them at the installed Chromium to run them here.
- Baseline today: the auto, llm, policy and browser tests pass (browser ones skipped).

## 4. Proposed plan (small slices, one PR, stacked on PR #7)

**Slice 1: the three findings plus the two related bugs** (this is what I'd build first)

1. Learn outcome: success only if a new workflow was saved, or the run ended with `passed=True`. `passed=False` or no finish counts as a failed try. Store the outcome in the stage note (learned / failed / interrupted / incomplete).
2. Job end states: add `PARTIAL`. End state is `STOPPED` if a person stopped it, `FAILED` if nothing could go on, `PARTIAL` if any design/run/save stage is blocked, else `DONE`. A blocked learn stage alone stays DONE (learning is optional), but the summary says so.
3. Resume retries blocked stages once more (reset their tries), so "Continue" on a PARTIAL job does something.
4. A cancelled run or design is not marked done; resume repeats it.
5. Browser health: add a `requestfailed` listener; widen `is_noise` to common analytics/ads/tracking hosts; count as a problem any network failure or 5xx on the app's own document, script, XHR or fetch requests. 4xx on XHR/fetch is shown in the observation but does **not** mark the step failed, because negative tests expect 400/401/422 and a failed step blocks the agent from repeating it after 2 tries (`FAIL_BLOCK`).
6. Regression tests for each of the above; update the one test that asserts DONE; record a short ADR-022 for the new job states and health rules.

**Slice 2: model cost and cancellation**
Cancel the losing streams (check a stop flag in the stream loop and close the stream), ask streamed calls for usage (`stream_options.include_usage`), record tokens per route including abandoned ones, and show them in `/models`.

**Slice 3: action-level safety**
Classify clicks and key presses by the element's label (delete, remove, pay, send, submit order, confirm...) and raise them from EXECUTE to DELETE or MODIFY, which stay "ask" (and so "deny" when unattended). Test-data typing stays allowed on staging/local only, as now.

**Later, as separate slices:** checkpoints inside a run (per case), failure classes on findings, case limit set per feature from the workflow size, memory for roles/test data/regression history, then API and Android.

No new agents and no refactor: every change stays inside the existing services, the tool pipeline and the policy engine.

## 5. Open questions

1. OK to build slice 1 as a new branch stacked on PR #7?
2. OK with 4xx on API calls being reported but not failing the step (point 5)?

## 6. Tracked follow-ups (slice 3 is not complete until F1 and F2 are done)

Found during the merge checks on PR #8 (17 Dec 2026). Each has to meet its acceptance criteria before slice 3 counts as complete.

### F1: Pressing Enter to submit a form

Today `browser_press` is always Execute. Pressing Enter in a form submits that form, and the risk check never looks at what the form does.

Acceptance criteria:
1. `browser_press` with Enter (or a key that submits) is judged by the form the focused element belongs to: the form's submit button(s), `action` URL, id and class names, using the same word lists as clicks (`sentinel.policy.risk`).
2. Pressing Enter inside a form whose submit is risky needs the same permission as clicking that submit: asked on local and staging, denied when unattended, denied on production.
3. Enter outside a form, and other keys (Tab, Escape, arrows), stay Execute.
4. Real-browser tests: a delete form submitted with Enter is denied when unattended; a search form submitted with Enter still works; an allowed submit goes through, including its confirm.
5. The audit records the raised permission.

### F2: HTTP API writes

Today the only model-facing HTTP tool is `http_get` (Read). A GET or an opened page whose address deletes data (`/users/7/delete`, `?action=remove`) now needs Delete (done in PR #8). There is no tool for POST/PUT/PATCH/DELETE yet. It comes with the planned API-testing step.

Acceptance criteria (for whichever change adds an HTTP write tool):
1. The method sets the base permission: POST and PUT need Write, PATCH needs Modify, DELETE needs Delete. GET and HEAD stay Read.
2. Address and body words add to it, the same way as clicks: payments, transfers and notifications need Modify.
3. Production: every write method is denied, and DELETE is denied even with a grant (blueprint 10.2). Unclassified hosts: denied.
4. Unattended runs only do API writes on local and test targets, and only with a grant the person gave for that run.
5. Request bodies are redacted in evidence and audit (no secrets or tokens), and every call stores its evidence.
6. Headless tests for each method by environment, plus one for a GET to a deleting address.

### F3: Elements that say nothing (known limit, not a blocker)

A clickable element with no label, id, class, icon, link, data attribute or confirm dialog cannot be told apart from a harmless one. That is rare in real apps, but it happens with canvas apps and fully custom widgets. `test_known_limit_an_element_with_no_words_at_all` keeps this visible. A future option is to read the element's click handler or its nearest labelled container. Not planned unless a real app needs it.
