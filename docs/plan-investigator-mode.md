# Plan: The investigator trait (Sentinel checks on its own whether an app works)

- Status: approved 18 Dec 2026 ("go and finish fast", with the recommended answers); built as ADR-032
- Builds on: ADR-013 (guided chat), ADR-018 (autonomous mode), ADR-022 (page health),
  ADR-016 (explore map), ADR-027 (APK drop), ADR-028 (popups). Base branch: PR #13.

## What Parth asked

"Instead of waiting for orders, a QA personality like an investigator: just give the URL
or the app and it starts investigating whether it works or not. Don't add a separate
mode, make it the default. The less technical commands the better. It is an agent, not
an LLM chatbot: it should work on its own, fix defects/bugs."

## It is a personality trait, not a mode

Parth (18 Dec): "It's not a mode, it's a personality trait." Being an investigator is
part of who Sentinel is, next to "senior QA with 10 years of experience". It shows up
everywhere, not only on a pasted URL:

- **Given a URL or an APK**: it starts checking whether it works (below).
- **During any run** (explore, QA, a plain-words task): when it notices something odd
  on the way, such as a console error, a failed call, a broken layout or a dead link,
  it records it as a finding instead of ignoring it because it was not the task.
- **After any failure**: it re-checks it on its own before reporting it, and digs one
  step further (does it fail on reload, on another page, at phone width?).
- **When it answers**: it suggests what it thinks is most suspicious to look at next,
  rather than waiting for orders.

In code this is the shared persona in both system prompts (`orchestrator/agent.py`,
`services/chat.py`) plus the behaviour below; no setting, no command.

## Today vs. after this slice

| Today | After |
|---|---|
| Paste a URL → "what kind of site is it?" (pick 1-3) → 8-step first look → numbered options. Nothing else happens until you pick. | Paste a URL → investigation starts at once, look-only. You watch progress. At the end: a verdict, the problems found, and options to go deeper. |
| Drop an APK → "what kind of build?" → install, 6-step first look → options. | Drop an APK → install, open, investigation starts at once. Same verdict at the end. |

## What the investigator does (look-only, no questions)

1. **Does it open?** Load the site (or launch the app). Record load time, HTTP status,
   console errors and failed vital requests (ADR-022 rules). For an app: did it start,
   did it crash or freeze (logcat crash / "not responding").
2. **Map it.** Read the menu and main links into the explore map (ADR-016), so the
   work is saved and later `/explore` and `/auto` reuse it.
3. **Walk every page or screen** on the map, one by one: does it load, any error text,
   broken links (404/500), broken images, blank pages, popups that won't close
   (ADR-028), very slow pages. App: open each tab or menu item, press Back, check for
   crashes.
4. **Login wall.** If a saved login exists (`/login`), use it and walk the pages behind
   it too. If not, stop at the login page and say so ("save a test login with /login and
   I'll check the inside too").
   On every page it looks for three kinds of defect (Parth, 18 Dec: "find defects in
   code, UI and mechanism"):
   - **Code**: script errors in the console, crashed or failed calls behind the page
     (5xx, no answer, error JSON), app crashes or freezes (logcat).
   - **UI**: broken images, text cut off or overlapping, elements off the screen,
     blank areas, unreadable contrast, layout broken at phone width, error text shown
     to the user.
   - **Mechanism** (does it actually work): links that lead nowhere, menu items that
     open the wrong page, tabs, sort, filters, search, paging and "open then Cancel"
     dialogs that do nothing or throw an error. These controls change no data, so
     clicking them stays inside look-only. Saving, sending, deleting and paying are
     never pressed.
5. **Verdict**, worked out from the stored records, never from model wording (rule 6):
   - **Broken**: the site does not open, the app crashes on start, or most pages fail.
   - **Works with problems**: it opens but some pages or screens have errors.
   - **Works**: every page checked opened cleanly.
   Each problem is a finding with screenshot evidence, marked "not yet re-checked"
   (rule 5). The usual HTML/PDF report is written.
6. **Then offer next steps**: re-check the problems, test forms with test data (needs
   the site kind and one yes, ADR-014), full `/auto` QA of the main features.

## Safety

- The investigation is **look-only** for every site: open pages, follow links, close
  popups, click controls that change no data (tabs, sort, filters, search, paging,
  open-and-cancel dialogs), read screens. No filling forms, no submitting, no risky
  buttons. So it is
  safe even on a live site and needs **no question and no yes** before it starts.
- The "what kind of site is it?" question moves to the **end**, and only appears when
  you pick something that types or changes data. A known site keeps its saved kind.
- Logging in with a saved login is the only typing it does (same as `browser_login`
  today).
- Limits so it never runs forever: up to 40 pages or screens and 20 minutes, then it
  stops and reports what it covered. **Esc** stops it any time; `/auto resume`
  continues (it is saved as an autonomous job, ADR-018).

## No mode, no command

- This is simply what Sentinel does when it gets a URL or an APK. There is no setting
  and no new command to learn (Parth: "light on commands").
- The verdict and next steps are written in plain words, and the options are picked by
  number; no /command is shown to the person in this flow.
- "Check it again" or "is it working now?" in plain words runs it again on the current
  project.
- The same investigator habit carries on after any run: when something fails, Sentinel
  re-checks it on its own (replay without the model, ADR-011) before reporting it,
  instead of waiting to be told.

## "Fix defects"

Sentinel tests the app from the outside, like a tester. It cannot change the app's own
code. What it can do on its own:
- **Find, confirm and report** each defect with steps, screenshots and a re-check
  (this plan).
- **Fix its own tests**: when a page changes and a saved step breaks, find the element
  again and update the step (self-heal, Stage A step A4).
- Fixing the app's source code would need the app's code repo and is a different
  product; not planned unless Parth wants it.

## Build steps (about one session)

1. `InvestigateService` (new, in `services/`): stages open → map → walk → login →
   verdict, saved as an auto job so Esc/resume work. Reuses page health, explore map,
   popups, Android adapter; no new dependency.
2. Verdict + findings from stored records; report through the existing report service.
3. Chat: URL paste and APK drop always call it; site-kind question moved to "go
   deeper" options; plain-words "check it again"; automatic re-check of failures.
4. Tests: headless service test for the new path, fake browser/ADB runs for each
   verdict (works / problems / broken / login wall / limit reached), recorded model
   responses only. All gates (ruff, pyright strict, import-linter, pytest ≥ 80%).
5. New ADR (next free number) and README update.

## Decided

- No separate mode: it is the default (Parth, 18 Dec).
- "Fix defects" = find, confirm and report them, plus self-heal its own broken test
  steps. The app's code is never changed (Parth, 18 Dec). Not a coding agent, but it
  must find defects in the code, the UI and the mechanism (how it works).

## Questions for Parth (my recommendation first)

1. **Start without asking the site kind?** Recommended: yes, look-only for everyone, ask
   the kind only when you go deeper.
2. **Limits:** 40 pages/screens and 20 minutes OK, or different?

## Not in this slice

- Typing test data into forms on its own (that is `/auto` after the one yes).
- Comparing roles (planned in plan-test-modes.md).

---

# Part 2 (21 Dec 2026): investigator + guide

Status: G0, G1 and G2 approved (Parth picked "role logins + learn + ask first") and built
as ADR-033. G3 and G4 come after his review.

Parth: "being an investigator + a guide for the site, so it learns the what, why, how
and whom about the site and helps a user or manual tester successfully navigate the
site and its workflows."

Same trait, second half: what Sentinel learns while investigating, it can teach.

## What it learns (saved per page and per workflow, in the project)

| | Meaning | Where it comes from |
|---|---|---|
| **What** | The modules, pages and workflows, in the app's menu order | the menu map it already reads (ADR-016) |
| **Why** | What each one is for in the users' day ("raise a maintenance bill for a flat") | page wording, headings, help text; marked "guessed" until a person confirms |
| **How** | Step by step: where to click, which fields, what you see after, the rules it saw (required fields, error messages) | the steps it actually took, with one screenshot per step |
| **Whom** | Which roles use it and which roles cannot see it | the saved login's role now; every role once per-role logins exist (plan-test-modes) |

Today `save_workflow` already keeps purpose, steps, tabs, fields and buttons. This adds
"whom", the rules seen, a screenshot per step and a "confirmed by a person" mark.

## How it helps (plain words, no new commands)

1. **Site guide file.** After investigating, Sentinel writes a guide: one page per
   workflow with what / why / how / whom and the step screenshots (HTML, also Word via
   the existing templates). A new manual tester can read it on day one.
2. **Ask it.** "How do I add a tenant?", "who can approve a bill?", "why is this page
   here?" are answered from what it learned, with the steps. If it does not know, it
   says so and offers to find out.
3. **Show me.** "Show me how to add a tenant": in a browser you can watch, Sentinel
   does the workflow step by step, saying each step in plain words. Look-only rules
   still hold: it stops before anything that saves on a site whose kind is not set.
4. **Guide me.** "Guide me through adding a tenant": you click yourself in the browser
   Sentinel opened. After each of your steps it reads the page and says the next step,
   or "that is the wrong page, go back to Tenants". At the end it says whether the
   workflow worked, so a manual test run is guided and its result is recorded.
5. **What to test.** Each workflow in the guide lists what a tester should check there
   (positive, negative, edge cases), from the senior-QA persona.

## Several logins, one per role (Parth, 21 Dec)

Many sites give each role a different level of access. Today Sentinel keeps one test
login per site. This adds (same design as plan-test-modes.md, so it is built once):

- **One saved login per role.** `/login` asks "which role is this?" (Admin, Tenant,
  Society Manager...). Each is kept in the keyring as `login:<project>:<role>`; the
  password is typed hidden, never in chat. Plain words work: "add a Tenant login".
  If the site picks the role from a dropdown at sign-in, the login remembers which
  option to pick. One account with several roles = several saved logins.
- **Investigate as each role.** With several logins saved, the investigation walks the
  site once per role (each role in its own browser session, so they never mix up) and
  saves a separate menu map for each.
- **Who can see and do what.** From those maps it builds an access table: module by
  role, "sees it", "can open it", "cannot see it". Anything odd is a finding with
  evidence, e.g. a Tenant who can open Admin pages, or a page that shows an error only
  for one role. When the site has a Roles & Permissions page (set by a Super Admin),
  Sentinel reads it as the expected table and reports where the real access differs.
- **The guide's "whom"** comes from this table, so "who can approve a bill?" has a real
  answer.
- Look-only rules are the same for every role.

## Order (my recommendation)

- **G0** several logins per role + investigate as each role + access table.
- **G1** learn what/why/how/whom while investigating + the guide file.
- **G2** answer questions from it.
- **G3** "show me".
- **G4** "guide me" (watches your clicks; the hardest part, done last).

G1 and G2 together are about one session; G3 and G4 one more.

## Not in this part

- Videos of the workflows (screenshots only).
- Test cases that need two roles in one flow (e.g. Tenant raises, Manager approves):
  that is plan-test-modes.md, and it reuses these role logins.

---

# Part 3 (21 Dec 2026): paste "what to test", then guide or automate

Status: P1 built as ADR-030; P2 and P3 approved ("yes") and built as ADR-034.

Parth: "After pasting a WhatsApp message on what to test, it can guide the user on the
manual workflow or automate it and do it itself, and it should use locators and record
them to keep track for the map."

## How it works

1. **Paste the message as it is.** For example: "Hi, please check bill generation for
   flat A-101 as Society Manager, and that the tenant gets it." Sentinel reads it (no
   command needed) and turns it into a short test: which site, which role(s), the
   workflow, the steps and what should happen. It uses the site guide (part 2) to fill
   in where each step is. It shows this back in plain words with numbers:
   - **1. Do it for me** (automate): Sentinel runs it as the named role(s), records
     pass or fail with evidence, and keeps it as a test case (TC) you can run again.
   - **2. Guide me** (manual): you click in the browser Sentinel opened, and it says the
     next step after each of yours, or "wrong page, go back". At the end it asks you
     to confirm the result, and records it like any other test result.
   - **3. Change the steps first.**
2. **Unclear message.** If the message does not say enough (which site? which role?),
   Sentinel asks one short question with numbered choices, never a list of questions.
3. **Doing it for real needs one yes**, as today (ADR-014): it types test data and
   saves, so on a site whose kind is not set it asks the kind first. On a live site it
   stays look-only.

## Locators, recorded into the map

This is Stage A4 (plan-stage-a.md, approved 17 Dec), pulled in here. Built 21 Dec as
ADR-030 (P1, Parth picked "locator map first"):

- For every element Sentinel uses or sees, it saves a locator record: page, element
  name, best locator (test id, id, name), fallbacks (role + label, text, CSS, XPath)
  and a strength (strong, medium, weak). Android: resource-id, content-desc, text.
- The map links each workflow step to its locators, so the guide, "guide me" and runs
  all point at the same element.
- Re-runs and re-checks find elements by saved locator. If one stops working, it tries
  the fallbacks, and a fallback that works is recorded as "healed" and shown in the
  report (never silent). This is the "fix its own test steps" Parth chose on 18 Dec.
- The guide and the Excel workbook get a Locators sheet: weak locators are a list the
  team can give developers to ask for test IDs.

## Order (my recommendation)

- **P1** locator map and self-heal (A4), since everything else stands on it.
- **P2** paste a message, get the test, "do it for me".
- **P3** "guide me" (this is G4 from part 2; G3 "show me" comes along with P2).
