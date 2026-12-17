# ADR-022: Honest job end states and page health

Status: accepted (17 Dec 2026; Parth approved slice 1 of `docs/plan-review-fixes.md`).

## Context

A review of PR #7 (`ab3fc33`) found results that looked better than they were:

- A learn run that ended `finish(passed=false)` counted as learned (`result.passed is not None`).
- `/auto` ended DONE even when features were blocked after every try.
- A run or design cut short by Ctrl+C was saved as done, so resume skipped it.
- Resume never retried blocked stages.
- Failed network requests were collected but did not count against the page.

## Decision

Autonomous jobs (amends ADR-018):

- A learn stage succeeds only if a workflow was saved for it or the run ended with
  `passed=true`. Otherwise the try fails and the note says why: `failed` (passed=false),
  `incomplete` (no finish, e.g. out of steps) or `interrupted` (stopped by a person).
- End states, decided from the stored stages: `STOPPED` (a person stopped it), `DONE`
  (no design/run/save stage blocked), `PARTIAL` (some features blocked), `FAILED` (every
  feature blocked, or nothing could go on). A blocked learn stage alone does not block a
  feature, because learning is optional; the summary still shows it.
- A run counts as done only if every case got a real result; a design only if the model
  finished. An interrupted design keeps the cases written so far and designs again on
  resume.
- Resume gives blocked stages a fresh set of tries. In the chat a PARTIAL job offers
  "Try the blocked features again".

Page health (browser tools):

- The browser also records requests that got no answer (`requestfailed`: connection,
  DNS, CORS, timeout). Requests the browser abandons itself (`net::ERR_ABORTED`) are
  ignored.
- Requests to analytics, ads, tag and monitoring hosts are noise, like favicons.
- A step fails its page-health check if a document, script or API call (XHR/fetch) got a
  5xx or no answer, as well as on console errors or a failed page load (as before).
- A 4xx on an API call is reported to the model but does not fail the step: negative tests
  expect 400/401/422, and a failed step blocks the agent from repeating the same call.
  Failed images, fonts and styles are reported only.

## Consequences

- Job summaries and `/auto` options match what actually happened.
- `auto_jobs.status` can now be `partial`; `latest(unfinished=True)` already treats every
  status other than `done` as resumable.
- The noise host list is a constant in the browser adapter; more hosts can be added as
  they show up in real runs.
