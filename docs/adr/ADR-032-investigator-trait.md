# ADR-032: The investigator trait (Sentinel checks on its own whether an app works)

- Status: Accepted (2026-12-18; Parth approved docs/plan-investigator-mode.md: "go and
  finish fast", with the recommended answers)
- Relates to: ADR-013 (guided chat), ADR-014 (one yes per run), ADR-022 (page health),
  ADR-024 (action-level risk), ADR-026 (plain wording), ADR-027 (APK drop), ADR-028
  (popups), CLAUDE.md rules 5, 6 and 8
- Changed by ADR-045 (23 Dec 2026): pasting a URL or an APK no longer starts the
  investigation; it is the first choice offered.
- Number: 029-031 stay reserved for Stage A3-A5 (plan-stage-a.md).

## Context

Parth: "Instead of waiting for orders, a QA personality like an investigator: just give
the URL or the app and it investigates whether it works. Not a mode, a personality
trait. Light on commands. It is an agent, not a chatbot. Not a coding agent, but it
must find defects in the code, the UI and the mechanism."

## Decision

- **Persona.** Both system prompts (agent and chat) now say Sentinel is an investigator
  by nature: in any run it records what it notices on the way, digs one step further
  after a failure, and suggests what is most suspicious next.
- **A URL or an APK starts an investigation at once** (`InvestigateService`): open it,
  read the navigation, visit every page or screen (up to 40, and 20 minutes), look for
  code defects (console errors, failed/5xx calls, crashes in logcat), UI defects and
  mechanism defects (links, tabs, sort, filters, paging, dialogs that do nothing), log in
  with a saved login if there is one, record findings, then re-check up to 5 of them
  by replay without the model (verified when reproduced, rule 5). Then a report.
- **Verdict from records only** (rule 6), in `judge()`: could not check (nothing
  opened), broken (does not open, 5xx on the start page, app crash, or a critical
  finding), works with problems (findings, or problem signals on the pages), works.
- **Look-only without a question.** `LookOnlyApprovals` answers the pipeline's approval
  requests during the investigation: yes only to clicks, taps, hovers, safe keys
  (Escape, Tab, arrows, paging), dropdown picks, windows and the saved login; no to
  typing, uploads, dragging and every stronger permission, and no to any element whose
  words would save, submit, confirm, send, log out, delete or pay. Live sites stay as
  ADR-001/rule 8 say: Execute is denied there before any question.
- **The kind of site moves to the end.** A new site or app is saved as a test site with
  `kind_confirmed = false`. Anything that does more than look (run, QA, explore, auto,
  case runs, suite runs, schedules) first asks "what kind of site is it?", then offers
  what the person asked as option 1. A known site keeps its kind.
- **No mode, no setting, no new command for the person.** "Is it working now?" in plain
  words checks again (intent `investigate`). `/investigate` exists only behind the
  numbered options.

## Deviations from the plan

- An investigation is one run, not an auto job: Esc stops it and "check it again" starts
  over, rather than `/auto resume`.
- Search boxes are not typed into (all typing is refused); search is checked only when
  it works without typing.
- Android taps now carry the element's words (`Tap "Save"`) so the look-only answers and
  the screen can name them.

## Consequences

- Pasting a URL or dropping an APK gives a verdict without any question first.
- The first look (`SCOUT_PROMPT`) stays only for chats built without the investigator.
