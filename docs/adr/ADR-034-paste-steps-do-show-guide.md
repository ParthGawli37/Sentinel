# ADR-034: Paste what to test, then do it for me, show me or guide me

- Status: Accepted (2026-12-21; Parth said yes to P2 and P3 of
  docs/plan-investigator-mode.md part 3)
- Relates to: ADR-014 (one yes per run), ADR-030 (locator map), ADR-033 (role logins,
  site guide), rules 4, 5 and 8

## Context

Parth: paste a WhatsApp message on what to test, and Sentinel should either do it
itself or guide the person through the manual workflow, using locators.

## Decision

- **A pasted message becomes a test.** The chat model returns a `steps` intent (title,
  role, area, steps, expected) for a message, a list of steps or "test that…". Sentinel
  saves it as a draft test case (scenario "From a message", `role` on the case) and
  shows it with four options: **Do it for me** (`/do TC`), **Show me** (`/show TC`),
  **Guide me** (`/guideme TC`) and **Change the steps** (`/steps TC`). Changes in plain
  words ("also download the bill") rewrite the same case (the prompt shows the latest
  one). A role with no saved login puts "Save a ROLE login first" at the top.
- **Do it for me** asks one yes, approves the case and runs it like any case run, as
  its role: pass, fail or blocked with evidence, the failure re-checked, the QA report
  and Excel written. It stays a test case to run again or put in a suite.
- **Show me** is the same with the browser on screen for that run (the setting is put
  back afterwards).
- **Guide me**: the browser opens on screen and the run is "paced". Sentinel logs in as
  the role, then calls `wait_for_person` with each next step in plain words ("Click
  'Bills' in the left menu"); the screen shows it as "Your turn: …". The tool waits
  (up to 3 minutes, Esc stops) until the page changes, then the model checks the page:
  next step, or how to get back. Approvals in this run allow only opening, reading and
  the saved login, so Sentinel never clicks or types for the person. The result is
  recorded like a case run (evidence from the page reads), with the report.
- Cases keep a `role` column; every case run signs in as it.

## Consequences

- No new command to learn: paste, then pick a number. `/do`, `/show`, `/guideme` and
  `/steps` exist for the options and for plain words.
- Guide me detects changes by page address, title and element labels: typing alone
  does not count as a change, so a step is "type X, then click Next".
- Not yet: Android "guide me" (the tool is browser-only), and asking the person to
  confirm the result at the end (they can /verify or /reject the finding).
