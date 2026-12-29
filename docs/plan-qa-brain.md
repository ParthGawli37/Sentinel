# Plan: Sentinel as a QA brain, plain words only

Status: B1 (ADR-037), B2 (ADR-038) and B2b (ADR-039) built, 22 Dec 2026. B3 and B4 (voice) wait for Parth's review; B4 also needs his OK to change rule 10.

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

## Who it is for (Parth, 22 Dec)

"I am still an inexperienced fresher in QA. I need a partner to ask things, that can
work with the tools on my device, do some of my work, have a good conversation without
always agreeing, challenge my QA way of thinking and help me become a better QA."
So B2 also gives Sentinel a mentor persona (it challenges weak test ideas with reasons
and names the QA idea behind a better test). Its voice is calm, dry, confident and a
little theatrical (Parth: "personality of James Spader"), without imitating a real
person. Which device tools he means is still open.

## Slice B2b: knowing its surroundings (Parth, 22 Dec)

"Make it self-aware of the surroundings, list the control features, and more free and
flexible." Sentinel knows where it is and what it can reach right now: project, site
and role, saved logins, the browser (shown or hidden), Android devices connected, the
models and keys set up, and what is missing. Asked "what can you control?", it lists
what it can do right now and says plainly what it cannot (for example: no Android
device connected, no desktop apps yet). The model gets the same list, so it plans with
what is really there and tries another way when blocked. Approvals for clicking, typing
and changing data stay as they are, and typed steps are still done as typed.
Seeing other programs on the PC (desktop control, Phase 5) is a separate, larger piece,
not built now.

## Slice B3: thinking between turns (look-only)

- While the chat waits for you, Sentinel can do look-only checks by itself. It re-checks
  open findings without the model (the replay re-check), and re-reads pages that
  changed. It never clicks Save, Delete or Send, and it types nothing. This follows the
  current look-only rules (ADR-032).
- Off by default. Turned on in words ("keep checking while I'm away"), with a time limit.
  It stops the moment you type. What it learned shows in the next "Since last time".
- 24/7 runs (`sentinel watch`, schedules) feed the same picture.

## Slice B5: live chat (feels like talking to a person)

A readable bug list and "verify them" (ADR-044), from the third chat log.

Web research on its own (ADR-042), asked for on 22 Dec after the second test.

After Parth's first text-chat test: relaxed logins, spoken answers, and picks
only when there is a choice to make (ADR-041).

Built so far (ADR-040): items 1, 2 and 4 (and 3 in the persona). Items 5 and 6 are next.

What it needs, in order of effect:
1. Words appear as they are written (streaming), not after the whole answer is done.
   The first words should show in about 1 second.
2. A fast model for talking ("chat" role), with the big models kept for planning and
   hard thinking. Small talk and questions get a quick answer; work goes to the big
   ones. Set up like the other models, with backups (ADR-021).
3. Short first, more if asked: one or two sentences, then "want the details?".
4. Cutting in: typing while Sentinel works stops it after the current step and takes the
   new message (Esc already stops a run).
5. It speaks first when something happens in a run ("the cart page just returned 500,
   want me to check it again?"), from the quality picture (B2).
6. Remembers the conversation across days (chat history is already saved per project)
   and refers back to it ("yesterday you asked about Bills").

## Slice B4: speaking and listening (Fish Audio)

Parth wants spoken conversation through the Fish Audio API. He said yes to changing
rule 10 for this (22 Dec), so CLAUDE.md now allows optional voice. Order: first he
checks the text chat (does it talk well, explain clearly, do QA tasks properly), then
the Fish Audio key and voice model are added and voice is built. Chat answers are
already written to sound natural read aloud. Shape:
- Typing stays the main way in (Parth: talk when alone and quiet, type when not). The
  reply matches the input: a typed message gets a text reply and no sound; a spoken one
  gets a spoken reply. The reply is always shown as text too.
- Hands-free, no key to hold (Parth, 22 Dec). Listening is off until turned on in words
  ("let's talk"), and a sign on screen shows while it listens. It detects when you
  start and stop speaking (voice activity detection), and you can cut in while it
  speaks: it stops talking and listens. What was heard is shown as text first; steps
  heard are done only after one yes.
- Set up like the AI keys (Parth): the Fish Audio key goes into the keyring through the
  same setup ("keys set fish"), and the voice model id and voice id go into the model
  routes, so they can be changed or replaced without code changes.
- For it to feel live: stream speech out while the text is still being written (first
  sound in about 1 to 2 seconds), stream speech in, and use the fast chat model (B5).
- Optional and off by default. Turned on in words ("talk to me"). It sends chat text to
  Fish Audio, outside the PC, so the start screen says so while it is on.
- Text to speech: `s3-pro-free` for trying it (free under fair use), `s3-pro` after
  ($15 per million bytes). Speech to text: `transcribe-2-pro` ($0.06 per audio hour
  until 31 Dec 2026, then $0.16). Check Fish Audio's terms on whether requests are used
  to train models before turning it on.
- The key lives in the OS keyring, like the other keys. Passwords, logins, URLs with
  tokens and secrets are never spoken or sent. Only chat answers are spoken, never
  reports.
- A stock voice that fits the persona. Never a clone of a real person's voice.
- Through a provider port, so another speech service can replace it (like rule 7).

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
