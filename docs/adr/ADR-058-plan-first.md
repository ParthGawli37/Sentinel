# ADR-058: Plan it, talk it over, then do it

Status: Proposed (27 Dec 2026). Parth: "make sentinel work like you ... text, sometimes option
to select then plan, discuss", then "not identical, but let sentinel stop doing what it does and
have him start doing things how you do". It must also carry on when no other help is there.

## What was missing

Sentinel turned every order into one run and asked yes or no. A no ended the matter: the
proposal was gone and could not be talked about. A big job was one long run, which a small
model loses track of. The end was a verdict line.

## Decision

- **A bigger job becomes a plan**: a goal, two to five parts, what is left out and what is
  assumed. It is shown as text. Nothing runs.
- **It can be discussed.** While it waits, a question gets an answer and a change gets a new
  plan. Words that change it ("skip part 2, add the export") are not read as steps to do.
- **"Go" is the one yes.** Code recognises it, never the model. A bare "ok" after more talk
  does not start it.
- **Part by part.** Each part is a run of its own that gets the goal, its one job and the
  results so far. Clicks that delete, pay or send still ask (ADR-024).
- **Kept in the project's folder** after every part, so it goes on after Esc, a closed window
  or a model that stopped answering. The start screen then offers to go on.
- **The report** is written by code from the records: parts done, how each went, bugs, what was
  not covered.
- **Working manner** in the chat prompt: find the goal behind the words, ask only what changes
  the work, otherwise say the assumption, think again when the person disagrees, result first,
  never claim what the records do not show. The dry voice stays, but only now and then.

Unchanged: typed steps are done as typed (ADR-036), small jobs are not planned, only what was
asked (ADR-045: the person's words limit every part), picks only for a real choice (ADR-041).

## Limits

- The model decides whether a job is big. Real models were not tried here (no keys).
- A part cannot use what is open in the browser from the part before; only the login is kept.
- One plan per project. A new one replaces the old one.
