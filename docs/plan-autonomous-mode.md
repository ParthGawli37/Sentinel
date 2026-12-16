# Plan: autonomous mode (hands-off QA)

Status: approved 16 Dec 2026 (stop when done; test data allowed on test and local sites only). Built: ADR-018. Source: Parth, 16 Dec 2026: "give it a task
and it will not stop until we stop it or there is no option; restart if needed; test one
or more features without much user interaction".

## What you get

One command, then leave it running:

```
/auto login, PIM, leave
```

(or `sentinel auto "login, PIM, leave" -p orangehrmlive` from cmd)

For each feature, in order, without asking:

1. **Learn**: explore it if there are no workflow notes yet (`/explore`).
2. **Design**: write positive and negative test cases (TS/TC).
3. **Run**: execute every case.
4. **Re-check**: replay each failure without the model (bug, flaky, or page changed).
5. **Save**: report, Excel and Word, then move to the next feature.

At the end: one summary (passed, failed, findings, files).

## Keeps going on its own

- **One yes at the start.** It covers the whole job on test and local sites. Live
  (production) sites stay look-only.
- **Progress is saved after every stage** in a job queue in the project database.
- **When a run stops** (step limit, model error, browser crash, network blip), it
  restarts that stage automatically: up to 3 tries per stage, with a short wait between
  tries. Then it marks the stage "blocked" and moves on to the next feature.
- **It stops only when** every feature is done, you press Ctrl+C or type `/stop`, or
  nothing can go on (no model key, site down for 10 minutes). It says why.
- **Resume:** `/auto resume` (or `sentinel auto --resume`) continues after a restart
  or a closed window.
- **Repeat (CI-style loop):** `/auto login, PIM --every 60` reruns the approved cases
  every 60 minutes until you stop it. It reports only what changed (new failures, fixed
  ones). This uses the existing `sentinel watch` scheduler.

## Not in this slice

- Running from a real CI server (GitHub Actions) against a deployed site. That needs a
  headless runner with secrets, and comes after the demo.
- Several features in parallel (the rule is one agent loop at a time).

## Questions for Parth

1. When all features are done: stop (recommended), or start again on its own
   until you stop it?
2. On test sites, may it create and change data (for example add an employee) without
   asking? Recommended: yes on test and local sites, never on live sites.

## Build steps (about one session)

1. Job queue table plus `AutoService` (stages, retries, resume, stop), with headless tests.
2. `/auto`, `/stop`, `/auto resume` in the chat, and `sentinel auto` in the CLI.
3. Final summary and the `--every` repeat through the scheduler.
4. ADR-017, README, all gates, push to PR #7.
