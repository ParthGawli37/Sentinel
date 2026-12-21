# ADR-025: Sentinel's own log and continuing unfinished work at start-up

Status: accepted (17 Dec 2026; Parth approved Stage A, slice A1 of `docs/plan-stage-a.md`).

## Context

Each run already wrote a machine log (`projects/<name>/logs/<task>.jsonl`), but Sentinel
itself wrote nothing a person could open: start-up, the self-update result, model calls
and backup switches, approvals and errors (with tracebacks) were lost when the window
closed. QA teams expect a `.log` file like their automation frameworks have.

After a self-update or a crash, an autonomous job could be continued with `/auto resume`,
but only if the person remembered to type it.

## Decision

1. **`<home>/logs/sentinel.log`** (on Windows `%LOCALAPPDATA%\Sentinel\logs`), written
   with Python's standard `logging`, line format
   `2026-12-17 17:45:02 INFO  sentinel.services.auto  message`.
   - One file per day: at the first line of a new day, or past 10 MB, the file becomes
     `sentinel-YYYY-MM-DD.log` (`-2`, `-3`... for more of one day). The newest 14 old
     files are kept, so the folder stays under about 150 MB in the worst case.
   - Logged: start-up (version and git commit, platform, data folder), the launcher's
     update result (`SENTINEL_UPDATE`), each run's start and end, model answers (model,
     seconds, tokens, backup), silent or failing models, approvals and denials, tool
     errors and unexpected errors with their traceback, autonomous job stages.
   - DEBUG lines (each tool call with its evidence IDs) only with `--debug` or
     `/debug on`.
   - Every line, tracebacks included, is masked by the redactor with all saved API keys
     and saved site passwords (CLAUDE.md rule 8). Screenshots never go in; lines name
     evidence IDs.
   - Core packages log through `logging.getLogger(__name__)`; nothing is written until
     the CLI calls `LogService.start` at start-up, so tests and library use stay quiet.
   - Another Sentinel window may hold the file; on Windows the daily rename then fails
     and the window keeps appending until the next try.
2. **A readable run log** `projects/<name>/logs/<task>.log` next to the `.jsonl`: one line
   per event in local time (steps with tool, result and evidence IDs). Both run logs are
   now masked by the same redactor.
3. **Start-up offer.** After the setup check, the chat lists each project's newest
   unfinished autonomous job: `1 Continue  2 Show what was done  3 Leave it`.
   - A job records the process that drives it (`pid`). A RUNNING job whose process is
     still alive belongs to another window and is not offered; one whose process is gone
     was cut off by a crash and is offered.
   - "Leave it" is stored on the job (`left`), so it is not offered again; `/auto resume`
     can still continue it.
4. **Commands.** `/logs` (last 40 lines), `/logs open` (the folder), `/debug on|off` in the
   chat; `sentinel logs` with no run ID shows `sentinel.log`, with a run ID that run's
   log as before.

## Consequences

- The blueprint's "structured JSON lines per task" (section 2.4) stays; the readable
  `.log` and `sentinel.log` are added beside it.
- Suite runs and single runs are not offered at start-up: suites have no resume yet, and
  a single run restarts from its beginning (plan open question 3). This can be added when
  suites gain resume.
- Logging adds no dependency (standard library only).
