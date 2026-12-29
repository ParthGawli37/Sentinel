# ADR-054: Sentinel picks its models itself: fast for quick work, powerful for demanding work

Status: Proposed (24 Dec 2026, waits for Parth's review). Parth: "use fast model for fast
response and use powerful model for demanding task" and "instead of setting models like planner
or actor, can we set an algorithm that auto sets up the model during launching".
Changes ADR-005 (roles filled by hand), ADR-021 and ADR-040 (the chat follows the planner).

## Which work gets which model

| Work | Model |
| --- | --- |
| Chat replies, what to do next, reading the talk for a document, reading file headings | fast |
| Plans, test plan wording, feature recommendations, case reviews, a hard question in the chat | powerful |
| The steps of a run | able and quick: there are many of them |

- A chat message is hard when it asks to analyse, compare, prioritise, weigh or go into detail,
  or is longer than 120 words (`services/effort.py`). Code decides: asking a model first would
  slow down every reply. The screen says which model is thinking.
- When the fast model cannot read the talk for a document, the powerful one does it.
- For quick work the first good answer wins, and the next model is asked after 4 seconds. For
  other work a better model that is already answering is still waited for (ADR-021).

## How the models are picked at launch

1. Ask every provider with a key what it offers, once a day (`models.json`). OpenRouter counts
   only when it is the only key, and then only its free models: it bills per model, and free
   ones may keep what they are sent.
2. Keep a few of each: the largest, the quickest and one in between, judged by the name. Models
   for embeddings, safety, speech and so on are left out. Models saved earlier stay in.
3. Test new ones in the background with the skills test (ADR-021), again after a week. One that
   does not answer two questions is left alone for a day.
4. Pick. Powerful: the best tier, then the largest. Steps: the best tier, then the
   quickest that is not a small one. Fast: the quickest of tier 1 or 2. A model that takes over 20 s for a short answer, or fails
   on more than 30% of its requests, is not a first choice. The rest are spares.

Until the tests are done, the models saved earlier are used, or the names decide. Picks change
only when all tests are done, and at a launch.

## By hand

Not needed, still possible: `/settings` > Models or `sentinel models use`. That job then keeps
its model; the others stay automatic. "Pick all of them for me" or `sentinel models auto` gives
all back. Models set before this decision are only a starting point, not a choice by hand.

## Limits

- No live provider was reached from the build sandbox. The choice was tried with the model list
  from Parth's PC and with stand-in models.
- A name says little about skill, so the first minutes after the very first launch may use a
  less suitable model.
- The test costs seven short questions per model, at most about seven models per provider.
