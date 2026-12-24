# ADR-052: Documents written from conversation

Status: Accepted (23 Dec 2026). Parth: "discuss things in natural language like normal
conversation and sentinel use that as data and personal research to craft professional grade
documentation". He picked "Build it, test plan first" (docs/plan-conversation-docs.md).
Changes CLAUDE.md rule 6 and ADR-042 for these documents only.

## Decision

- **Notes while talking.** The chat model adds hidden `NOTE:` lines to its answer. Sentinel keeps
  them per project and shows one "Noted: ..." line. A note keeps the message it came from.
- **A second reading.** When a document is asked for, the talk not read yet is read once more, so
  a fact the chat model did not note is still found.
- **Only his words.** A note is kept only when its words and numbers are in the person's message,
  or in the line they agreed to. This is checked by code, not by the model.
- **Corrections.** A corrected or forgotten note stops counting and cannot come back from the
  same talk.
- **The test plan** is written only when asked (ADR-045), after at most three questions, asked
  once. Every version is a new file; an older one, perhaps edited by hand, is never overwritten.
- **Where the content comes from.** Facts: the notes. Numbers and bugs: the test records. The
  model words only the purpose, the approach and the handling of risks. A sentence goes in only
  when it names its basis and has no number, name or test result that is not there. If nothing
  usable comes back, standard sentences are used and Sentinel says so.
- What nobody said is "To be confirmed", in yellow, and listed under "Open points".
- A claim about results ("all of Bills passed") is compared with the records and never written
  into the document. A mismatch is said before writing.
- Web research may shape the method and is listed as a reference. It is never a fact about the
  app. Without it the plan is written just the same.

- **Speed** (24 Dec, "why does it take time"): the first plan read the whole chat history of the
  project, piece by piece, with the planner, the largest and slowest model. Now code first
  leaves out orders, picks and questions, so often nothing has to be read. What is left is
  read by the chat model, the fast one; the planner only words the document. The web look-up
  on methods is kept until Sentinel closes. Each step says what it does, and a wait of more
  than 15 seconds says how long it has been.

## Limits

- Not tried with real models: the build sandbox has no keys.
- The word check compares spelling, so talk in another language than the note is not kept.
- The name check cannot see an invented name at the very start of a sentence. The document says
  "Draft for review" for that reason.
- "Friday" is kept as said, with the day it was said, and is not turned into a date.
