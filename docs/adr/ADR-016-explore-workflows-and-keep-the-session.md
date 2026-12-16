# ADR-016: Explore workflows module by module, resume, and keep the login

- Status: Accepted (2026-12-16, from Parth's OrangeHRM runs)
- Relates to: ADR-009 (learned knowledge), ADR-012 (chat), ADR-015 (saved logins)

## Context

Exploring a real app (11 modules) never finished: every run stopped at 20 steps, began
with a fresh login, wasted steps re-reading pages, and kept nothing from a stopped run.

## Decision

- **`save_workflow` tool.** As soon as a module is explored the agent saves its workflow
  (page, daily use, steps, tabs, fields, buttons) in the project database (`workflows`
  table, one row per module). `reports/workflows.md` is rewritten after every save.
- **Resume.** Documented workflows are part of the knowledge given to every run, and the
  explore prompt starts from the first module without one.
- **`/explore [AREA]`** (and an `explore` chat intent) runs rounds of 40 steps on its own
  while each round adds workflows (at most 6 rounds), then lists every workflow and
  offers to write positive and negative cases per module. `/workflows` shows them.
- **Session kept.** The browser's cookies for the project's own sites are saved in the
  OS keyring (`cookies:<project>`, at most 2400 bytes) when a run ends and put back when
  the next starts. `/logout` removes them with the saved login.
- **Fewer wasted steps.** Page reads wait (up to about 2.5 s) for pages drawn by script,
  so element IDs are there; the agent is told not to re-read after an action.
- **Chat step limits.** Chat tasks get 40 steps and QA design 60. The CLI keeps 20.
- **QA mindset.** The agent and the chat speak as a senior QA engineer with 10 years of
  experience: workflows first, then happy path, negative cases, edge cases and risk.

## Consequences

A stopped exploration loses nothing. Session cookies are secrets and stay in the
keyring, never in files, prompts or reports.
