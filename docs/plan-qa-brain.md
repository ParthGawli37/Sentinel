# Plan: Sentinel as a QA brain, plain words only

Status: B1 built (ADR-037, 22 Dec 2026); B2 and B3 wait for Parth's review of B1.

## What Parth asked

"I want Sentinel to be a separate QA brain, always thinking and suggesting. Right now it
is just a command chatbot. I am OK if you remove the commands entirely." His earlier
rule still holds: steps he types are done as typed (ADR-036), and suggestions never
replace them.

## The idea in one line

Sentinel keeps its own picture of the app's quality and works from it. It knows what was
tested, what wasn't, what broke and what changed. After every answer and every run it
says what it thinks matters next, and why. You talk to it in plain words, and there is
nothing to remember.

## Slice B1: plain words only (no commands on screen)

- The start screen loses the skills box and the "type /" tips. It shows a short plain
  greeting, what Sentinel knows about the project (see B2), and its suggestions.
- Every command gets a plain-words route. Most already have one; the gaps are filled
  below. Words are matched by Sentinel first (fixed patterns, no model). Only what it
  can't place goes to the model.
- The /commands stay as hidden shortcuts. They don't show on screen or in help, but
  they still work if typed. The numbered options also run through them, and the tests
  use them. Recommended over deleting them: nothing breaks, and nobody has to learn them.
- "help" or "what can you do" answers in words, with examples, not a command list.

| Today | In plain words |
|---|---|
| /login ROLE | "save a login for Tenant", "add admin login". The terminal still asks for the user name and the password, typed hidden (* per character). The password never enters the chat. |
| /logout ROLE | "forget the tenant login" |
| /open NAME, /projects | "open tickboxes", "switch to saucedemo", "what projects do I have" |
| /demo | "start the practice site" |
| /status | "what ran lately", "how did the last run go" |
| /findings, /verify, /reject | "what bugs did you find", "that one is real", "F-3 is not a bug" |
| /report, /summary | "make the report", "give me the summary page" |
| /cases, /approve | "show the test cases", "approve them all" |
| /runall, /runcases | "run all the cases", "run TC-02 and TC-05" |
| /export excel\|word | "give me the Excel" (already works) |
| /import, /runfile | drag the file in or "use C:\QA\cases.xlsx" (already works); "run my file with your fixes" |
| /suite ... | "lock these as Release 1.4", "run the Release 1.4 suite, only Bills" |
| /run, /qa, /explore | steps typed in order (ADR-036); "write test cases for Bills"; "learn the menu" |
| /auto | "test Bills and Complaints on autopilot" (only on hands-off words) |
| /recheck ID | "check F-3 again" |
| /suggest | not needed: suggestions come after every turn (B2) |
| /do /show /guideme /steps | "do it", "show me", "guide me", "change step 2" (already works) |
| /browser show\|hide | "show me the browser" (already works) |
| /debug, /logs | "turn on detailed logs", "show the log" |
| /exit | "bye", "exit", Ctrl+C |

## Slice B2: the QA picture and reasoned suggestions

- A `QualityPicture` is built from stored records only (rule 6), with no model. It holds
  the modules and roles from the explore map and the role logins, what was tested and
  when, open findings and whether each was re-checked, failed or healed steps, flaky
  steps (pass then fail), pages that changed since the last look (locator map heals),
  cases never run, and roles never checked.
- Suggestions are ranked from that picture by fixed rules. The order is: broken first,
  then not re-checked, then never tested, then changed since the last run, then stale.
  Each suggestion says why: "Bills was never checked as Society Manager", "F-3 failed 2
  days ago and nobody checked it again", "the society picker changed: 2 locators healed".
- The model writes the words of the suggestions, and may add one of its own. It never
  removes a rule-based one. The person's typed request always runs first. Suggestions
  come after the answer, never instead of it.
- Opening a project starts with "Since last time": what changed and what's still open,
  in 3 lines at most.

## Slice B3: thinking between turns (look-only)

- While the chat waits for you, Sentinel can do look-only checks by itself. It re-checks
  open findings without the model (the replay re-check), and re-reads pages that
  changed. It never clicks Save, Delete or Send, and it types nothing. This follows the
  current look-only rules (ADR-032).
- Off by default. Turned on in words ("keep checking while I'm away"), with a time limit.
  It stops the moment you type. What it learned shows in the next "Since last time".
- 24/7 runs (`sentinel watch`, schedules) feed the same picture.

## Not in this plan

- No second agent: one loop, one brain (rule 1). "Thinking" means rules over stored
  records plus the same agent loop, not a separate model running all the time.
- No learning by training models (ADR-009).

## Order and checks

B1, then B2, then B3. Each slice: build, all gates, stop for Parth's review. B1 tests:
every row of the table has a headless test that types the words and checks the route.
B2 tests: picture and ranking from fixture records.

## Question for Parth

Should the /commands be hidden (recommended: they still work, nothing to learn) or
deleted entirely?
