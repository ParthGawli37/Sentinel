# ADR-018: Autonomous mode (hands-off QA)

- Status: Accepted (2026-12-16; Parth approved docs/plan-autonomous-mode.md with the
  recommended answers)
- Relates to: ADR-011 (QA workflow), ADR-014 (one yes per run), ADR-016 (workflows),
  ADR-017 (QA documents), CLAUDE.md rules 1, 6 and 8

## Context

Parth wants to hand Sentinel one or more features and leave it working while he does
other things: no prompts, restarts after trouble, and it stops only when done or stopped.

## Decision

- `/auto login, PIM, leave` in the chat, or `sentinel auto "login, PIM, leave" -p NAME`.
  For each feature in order: learn (explore it unless a saved workflow already covers
  it), design positive and negative cases, run them (failures re-checked without the
  model), save the Excel and Word files. Then one summary built from the stored job.
- One yes at the start covers the whole job. Afterwards every approval is denied, never
  asked (`HeadlessApprovalPort`). On test and local sites runs may click, type and enter
  test data; production targets stay look-only (Parth's answer 2).
- The job and every stage are saved in the `auto_jobs` table after each stage. A failing
  stage is tried 3 times with a growing wait (20 s, 40 s), then marked blocked; the job
  moves on to the next feature. Learning is optional, so a blocked learn stage does not
  stop the feature.
- It stops when every feature is done (Parth's answer 1: stop, do not loop by itself),
  when a person presses Ctrl+C, or when nothing can go on (a configuration error such as
  a missing model key). `/auto resume` or `sentinel auto --resume` continues; a try cut
  short by Ctrl+C is not counted. (End states PARTIAL/FAILED, resume of blocked stages and
  interrupted runs: see ADR-022.)
- `--every N` (asked for explicitly) reruns the job's cases every N minutes until stopped
  and records only what changed (new failures, fixed cases).

## Deviations from the plan

- No `/stop` command: the chat waits while a job runs, so Ctrl+C is the stop.
- `--every` runs inside the job instead of through `sentinel watch`, so the change report
  can compare with the previous round; one agent loop at a time is unchanged.

## Consequences

- A person can leave Sentinel testing several features; a crash or closed window loses
  at most the stage that was running.

## Update (17 Dec 2026): Esc stops, Ctrl+C quits

On Windows, Ctrl+C goes to every program in the console window, not just Sentinel. That
includes the browser driver and the `sentinel.cmd` launcher, which asks "Terminate batch
job (Y/N)?". So Parth's Ctrl+C on a run ended the whole chat, even after he answered N.
Now, during any run:

- **Esc** (Windows) stops the run after the current step. Only Sentinel sees it, so the
  browser and the chat stay open and `/auto resume` continues. Esc is ignored while an
  approval question is on screen.
- **Ctrl+C** still stops after the current step where it can, but on Windows it is the
  "quit now" key.
- A run that breaks with an unexpected error no longer closes the chat: the error is
  shown and the chat waits for the next command.
