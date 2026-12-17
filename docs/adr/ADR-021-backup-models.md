# ADR-021: Backup models on the same key, primary tried again each message

Status: accepted (16 Dec 2026, bug report from Parth).

## Context

The planner on NIM timed out and the chat gave up ("every model route failed"), because
its chain had one model. Parth: add NIM backups; when the primary does not answer, use a
backup for now, and on the next input try the primary again.

## Decision

- A role's chain is its own models, then backups: the new `backup` role
  (`sentinel models use backup nim:ID ...`), then the other roles' models. Backups on
  the primary's provider come first, so one NIM key keeps working when one NIM model is
  down. No model IDs are written in code (ADR-005).
- A route with routes after it times out after 25 s with no retry; the last route waits
  60 s and retries once. A dead primary costs at most 25 s per message.
- The router puts a failed route last for 2 minutes, so a long task does not wait for a
  dead primary on every step. Each chat message builds a new router, so the next message
  tries the primary first again.
- The terminal shows "X did not answer, trying Y" and once "Answered by backup Y. X is
  tried first again on your next message." `sentinel models show` prints the full order
  each role tries; the start screen shows the backups.

## Update (2026-12-16, unnoticeable switching, quality first)

Parth: switching must go unnoticed and the agent must work non-stop; switch based on
each model's usual speed; keep a ranked list of models by skill; do not trade quality
for speed.

- **Streaming + hedging.** Models answer as a stream. If the first route has not
  started answering within its usual time (p90 of its measured time to first token x
  1.5, between 2 and 20 s; 6 s until 5 timings exist), the next route is asked too and
  the first good answer wins. A model that has started answering is never cut off.
- **Quality first.** Models get a skill tier (`sentinel models tier provider:model N`,
  1 = best, saved in settings.json). Backups as good as the main model are tried first
  (faster first); weaker ones only after them. If a weaker backup finishes while a
  better model is already answering, Sentinel waits for the better answer and keeps
  the weaker one only in reserve.
- **Circuit breaker + probe.** A model that failed or stayed silent is skipped at once
  for 2 minutes, for every router of the process. Meanwhile a tiny request checks it
  every 20 s in the background; when it answers within the usual time, it is first again.
  This replaces "the next message tries the primary again".
- **Measured speed.** Time to first token and failures are kept per model in
  `model-stats.json` (last 40). `sentinel models rank` shows tier, roles, usual and
  slow start time, calls and failure rate.
- **Quiet.** Switching prints nothing; when a backup answered, one dim line names it.
- `sentinel models use ROLE A B C` sets several models at once; `--add` appends.
- A dead model cannot be detected in milliseconds; the wait is now its usual start
  time (a few seconds) the first time, and zero while it is skipped.

## Update: Sentinel ranks models itself (16 Dec 2026)

Parth: tiers set by hand are hardcoded; the harness must determine the ranking.

- **Skills test.** `sentinel models test [ROUTES]` asks each model 7 short questions
  taken from real QA work: open a module from the menu, pick an item in an open
  dropdown, type into the right box, do not make up an address, judge a result, write
  a plan, answer in the chat format. Answers are checked by rules (no model grades
  another). Score 0-100, saved in `model-stats.json`. A model that could not be
  reached keeps no score.
- **Real runs count too.** Each answer that offered tools is marked usable (a valid
  call of a known tool) or not. After 10 such answers, the score becomes
  0.7 x test + 0.3 x real-run usable rate.
- **Tier from score.** 85+ = tier 1, 70+ = tier 2, 50+ = tier 3, lower = tier 4.
  Untested models stay unranked and sit between better and weaker backups.
- **Automatic.** At start (interactive only), untested models with a key take the
  test in a background thread; nothing waits for it.
- **Override only.** `sentinel models tier ROUTE N` still exists as an override;
  `N = 0` returns to the measured tier. `models rank` shows which tiers are yours.
