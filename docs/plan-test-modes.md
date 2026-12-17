# Plan: test modes, multi-user logins, web + mobile together

Status: draft, 17 Dec 2026. Waiting for Parth's OK. Source: Parth: "also we need add
multiple mode of tests", then "all this but also multi users and multi login, different
account at same time, then web and mobile together". "All this" = the three options on
the card: test types, depth, test areas.

Architecture stays the same: one process, one agent loop (CLAUDE.md rule 1). Several
users are several **browser sessions** that the one agent switches between, not
several agents.

## Today

- One kind of test: positive and negative cases mixed (`/qa`, `/auto`).
- One saved login per project (`/login`, keyring `login:<project>`), one browser.
- A case is `web`, `api` or `android`, never two at once.

## Part A: test types

| Mode | What it does | Cases |
|---|---|---|
| `smoke` | Main pages and the one key flow per module work | 1 per module, happy path |
| `sanity` | Quick check of one area after a fix | 3-6 in that area |
| `functional` | Full module check (today's default) | positive, negative, edge |
| `negative` | Wrong, missing, too long, special-char input, no permission | negative + edge only |
| `regression` | Re-run saved cases or a suite to catch what broke | no new cases; fixed order, no model picks |
| `exploratory` | Time-boxed free look for bugs | none, findings only |

```
/qa smoke [AREA]     /qa sanity Leave     /qa negative "Add employee"
/qa regression [SUITE]     /qa explore PIM --minutes 10     /auto A, B --mode smoke
```

Each case is saved with its type (`TestCase.kind`, one new column; old cases =
`functional`). `/cases smoke` filters. Excel/Word get a Type column and counts per type.
`/suite save "Smoke" --mode smoke` keeps only that type. Plain `/qa AREA` = functional.

## Part B: depth

`--depth quick | standard | deep` on `/qa`, `/auto`, `/explore` (or "quick test of PIM").

| Depth | Cases per module | Pages read | Re-check |
|---|---|---|---|
| quick | up to 3 | main page only | failures only |
| standard (default) | up to 12 (today) | as today | failures |
| deep | up to 30 | every tab and sub-page | failures + one replay of passes |

Depth sets limits only; the mode decides what kind of cases.

## Part C: test areas (besides clicking screens)

- `api`: already planned as step 3 of `docs/plan-test-suites.md` (request/check tools,
  saved token, Postman/OpenAPI import). Built there, listed here so modes cover it.
- `a11y`: accessibility checks of each page: missing labels and alt text, colour
  contrast, keyboard focus order, headings. Uses axe-core (MPL-2.0, one JS file run in
  the page; blueprint section 12 check before adding).
- `speed`: page load and slow requests from the browser's own timing (no new tool):
  load time, largest request, requests over 3 s. Thresholds in the project profile.
- `security` (look-only): missing security headers, cookies without Secure/HttpOnly,
  mixed content, password fields on http. Never attacks or fuzzes.

`/qa a11y PIM`, `/qa speed`, `/qa security`. Findings cite evidence like any other.

## Part D: several users at the same time

**Named accounts.** `/login admin`, `/login employee`, `/login manager`: each saved in
the keyring as `login:<project>:<role>` (password typed with `*`, never in chat, as
today). `/login` with no name = `default` (today's login keeps working). `/logins`
lists roles with user name and "password saved (hidden)".

**One browser, one session per role.** Each role gets its own browser context (own
cookies, own tabs), all open at once, like separate incognito windows. With
`/browser show` you see one window per role, titled with the role.

**How the agent uses them.** Browser tools get an optional `as` argument:
`browser_login(as="manager")`, `browser_click(as="employee", ...)`. A case can say
which role does each step:

```
TC-14  Leave approval (roles: employee, manager)
 1. [employee] Leave > Apply: 2 days, reason "Test"
 2. [manager]  Leave > Pending: approve the request from step 1
 3. [employee] Leave > My leave: status shows "Approved"
```

Steps run in order, switching sessions. Evidence and reports show the role on every
step. Design mode writes multi-role cases when a workflow needs two people (approve,
chat, assign, share), and role-permission cases ("employee cannot open Admin").

**Apps where modules change by role** (Parth's app, 17 Dec: 12 roles, chosen from a
role dropdown: Accounts, Admin, Company Manager, Developer, Facility Manager,
GateKeeper, Managing Committee, Society Manager, Society Member, Society
Redevelopment, Super Admin, Tenant; some roles use only the mobile app):

- A saved login can carry the role to pick at sign-in: `/login "Society Manager"`
  asks for user name, password (hidden) and which role to choose in the dropdown.
  The role is a name, not a secret. One account with several roles = several saved
  logins with the same user name.
- Each role says where it lives: `web`, `mobile` or both (`/login GateKeeper --mobile`).
- `/explore` maps the menu **per role**: one navigation map and workflow list for each
  role, so Sentinel knows what Society Manager sees vs Tenant.
- **Access is set by the Super Admin, not fixed** (Parth, 17 Dec): each role's level
  of access per module (web and app) is chosen on the Super Admin's Roles &
  Permissions page. So the expected access is read from that page, not guessed:
  1. As Super Admin (look-only), read the permission grid: role × module × level
     (none / view / edit / full, web / app) and save it as the **expected** matrix,
     with the date read. Re-read at the start of each role run, since it can change.
  2. Log in as each role and record what it **actually** sees and can do.
  3. Compare: a module shown that the grid denies, or missing that the grid allows,
     or an edit button where the grid says view-only, is a finding with both
     screenshots (grid + role screen). This check is deterministic, so it can be
     Verified without a person.
  Changing the grid to test other levels is a write on the Super Admin account: only
  on test/local targets and only with a person's yes (ADR-014, ADR-024), and Sentinel
  puts the grid back as it was after the run.
- **Role access matrix**: after exploring, a sheet of module × role (sees / does not
  see / sees but read-only), added to the Excel workbook and `/roles` in chat.
- Design writes **role cases** from the matrix: "Tenant cannot open Accounts" (also by
  typing the page URL directly), "GateKeeper sees only Visitors on mobile". These are
  negative cases and need no test data.
- `regression --roles all` runs the same suite once per role that has the module and
  shows results per role. A change in the matrix since the last run is a finding.

**Not in scope:** many users firing at the same instant (load testing). That is a
different tool; can be planned later if needed.

## Part E: web and mobile together

A case can mix `web` and `android` steps, for example:

```
TC-21  Task created on web shows on the phone (roles: admin web, user android)
 1. [web, admin]     Tasks > New: title "Sentinel 21", assign to user
 2. [android, user]  Open app, pull to refresh: "Sentinel 21" is in the list
 3. [android, user]  Tick it done
 4. [web, admin]     Tasks: "Sentinel 21" shows Done
```

- Case type `mixed`; each step has its channel (`web` / `android`) and role. The
  agent gets both tool sets for that case only.
- Android logins use the same named accounts (`android_login(as="user")` types the
  saved login into the app's fields).
- Two phones at once: `--device emulator-5554,emulator-5556` with a role per device.
  One device by default.
- Wait-and-check: a short `wait_until` (poll the screen up to N seconds) because sync
  between web and app is not instant. A timeout fails the step with evidence.

## Safety (unchanged)

Modes, roles and devices do not change permissions. Production stays look-only; test
data only on test/local targets (ADR-014, ADR-018); delete/pay/send still need a
person (ADR-024). Each role's password stays in the keyring; only the role name and
user name appear in prompts, evidence and reports.

## Build order (one slice at a time, review after each)

1. **Part A + B**: modes and depth (smallest, no new dependency).
2. **Part D**: named logins, one session per role, `as` on tools, multi-role cases.
3. **Part E**: mixed web + Android cases, Android login, wait-and-check, 2 devices.
4. **Part C**: a11y, speed, security checks (API stays in the suites plan, step 3).

ADRs: ADR-025 test modes and depth, ADR-026 roles and sessions, ADR-027 mixed cases,
ADR-028 check areas. Tests with FakeLLM and the local fixture site (two logins on the
fixture app, fake ADB for Android); all gates as usual.

## Open questions

1. Order OK (A+B, then D, then E, then C)?
2. Which of the 12 roles are mobile-only, and which use both web and mobile?
3. Two phones at once needed now, or is one phone + web enough for the first build?
