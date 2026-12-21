# ADR-033: One login per role, and the site guide (what, why, how, whom)

- Status: Accepted (2026-12-21; Parth picked "role logins + learn + ask first" for
  docs/plan-investigator-mode.md part 2)
- Relates to: ADR-015 (saved site logins), ADR-016 (workflows), ADR-032 (investigator),
  plan-test-modes.md (role logins designed there; built here once), rules 5, 6 and 8

## Context

Parth: Sentinel should be "an investigator + a guide for the site", learning the what,
why, how and whom of the site to help a user or manual tester through its workflows.
"Some sites have multiple roles with different levels of access: support multiple
login IDs of different roles."

## Decision

- **Role logins.** `/login ROLE` saves a login for that role in the keyring as
  `login:<project>:<role-key>` (password hidden as before; `/login` alone keeps the
  site's one login). It also asks which option to pick in the site's role list at
  sign-in (default: the role's name). Role names, which are not secrets, are listed in
  the profile (`roles`). Each role keeps its own browser session (`cookies:<project>:
  <role-key>`), so two roles never share a sign-in. Every saved password is masked.
- **A run can sign in as a role.** `TaskService.run(role=...)` gives the tools that
  role's login and session. The task's instruction starts with `[as ROLE]`, so a
  re-check replays as the same role. `browser_login` takes an optional `role_element`
  and picks the saved role in a plain dropdown. For a custom list it tells the model
  which option to click.
- **The investigator checks the site as each role** when role logins exist, each pass
  with a share of the 40 pages / 20 minutes (at least 10 pages and 5 minutes each).
  The overall verdict is the worst pass. The **access table** (page by role: opens,
  error, not seen) is built from the stored step records. The model is asked to record
  pages a role should not reach and differences from a roles and permissions page.
- **What, why, how, whom.** While investigating, `save_workflow` records the module
  (what), its purpose (why), steps, fields and buttons (how), the roles (whom: they add
  up across roles) and the rules it saw (new `roles` and `rules` columns, added on open).
- **Site guide.** `GuideService` writes `reports/guide/site-guide.html` after each web
  investigation. It holds the access table, plus one section per module with what, why,
  how, whom (saved roles plus roles that opened its page) and the last screenshot taken
  before the module was saved. It comes from records only.
- **Answers from the guide.** The chat's context carries the guide in short lines.
  "How do I…", "who can…" and "why is this page here" are answered from it, or the
  answer says it is not known and offers a new check. `/guide` (and "show me the site
  guide") rebuilds and shows the file.

## Deviations from the plan

- One screenshot per module, not one per step.
- "Why" is Sentinel's reading of the page. The guide says so. There is no "confirmed by
  a person" mark yet.
- Role logins for the Android app are not wired yet: the app is checked with its one
  login.
- "Show me" and "guide me" (G3, G4) and the "what to test" list per workflow come next.

## Consequences

- A site with several roles gets a who-can-open-what table and role findings from one
  paste, once the role logins are saved.

## Update 21 Dec 2026: logins and roles in plain words, options that change

Parth: fewer /commands to remember, more natural language, and "the options are always
the same".

- **Old login kept as a role.** `/login ROLE` offers to reuse the login saved with plain
  `/login` (password and browser session move over, nothing typed again).
- **Logins in plain words**, without the model: "save a login for Society Manager",
  "add the tenant login", "remove the owner login" open the hidden prompt for that
  role; "use the same login for Admin as Super Admin" copies a saved login.
- **A login written in one line** ("society manager /login uid - x@y.com pwd - 1234…",
  "owner user name - 99…, password - …") is caught first thing in the turn: saved to
  the keyring, never sent to the model, never kept in the chat history (a placeholder
  is), redrawn on screen with the password as *, and taken out of the up-arrow history.
  It needs a user marker (uid, user name, id, email, mobile) or an email, then the
  password marker; questions and test sentences ("check a wrong password abc123
  shows an error") are not taken. /login stays the recommended way.
- **Loose role names**: "tenant" means "Resident Tenant" when only one role fits;
  never a guess between two. "check it as tenant" checks that role only
  (`/investigate ROLE`); "log in as Admin and …" runs the task as that role.
- **Options change**: the model's suggestions and empty option lists are varied from
  turn to turn. The best option stays; options shown in the last turns are swapped for
  next steps from the records (roles not checked, findings not re-checked, modules
  without test cases, the menu not explored). A command's own next steps (import,
  suites) stay as they are. The welcome screen is built the same way.
- /commands written inside a sentence are understood as part of the request.
