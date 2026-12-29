# ADR-055: Answers have a structure people can read

Status: accepted (25 Dec 2026; Parth: "it hard to read", "keep the text format structure people
should want to read and understand what to read")

Changes ADR-041 on one point: a longer answer may have headings and bullets again.

## Context

ADR-041 asked for flowing sentences only, because answers may be read aloud later. On a real
question ("learn everything about this site") that gave one block of eight sentences, 1,100
characters, as wide as the window. Answers were also printed as they came, so they did not use
the width, the wrapping or the parts of ADR-050.

## Decision

1. **The model is asked for one of two forms.** One to three short sentences, or: one sentence
   with the answer, then two to five parts with a name and short bullets, then a question. No
   tables and no bold; steps are numbered.
2. **The terminal lays the answer out** (`interfaces/cli/writer.py`), also while it is being
   written: at most 100 columns, whole words, next lines under the text, names of parts in green.
3. **A block that comes anyway is split** at the end of a sentence, at a label ("Bugs: ...") and
   before a question. No word is left out, moved or changed.
4. **Reading aloud still works:** `speakable` turns a heading into a line that ends with a colon.

## Consequences

- Answers from the model are no longer drawn as Markdown; the writer knows headings, bullets,
  numbers and bold, which is what the chat uses.
- Short talk stays as it was: one to three sentences.
