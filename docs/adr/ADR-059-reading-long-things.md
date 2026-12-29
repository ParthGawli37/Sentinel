# ADR-059: Reading long things in pieces

Status: Proposed (27 Dec 2026). Parth: "your strengths pass it on to sentinel".

## Which strengths, and where they are now

| Strength | In Sentinel |
|---|---|
| A messy idea becomes a plan, then work | ADR-058; test plan and recommendations (ADR-052, 053) |
| QA thinking | Playbooks (ADR-057) |
| Explaining simply, adjusting to the person | Playbook "explain"; "from now on ..." is kept already |
| Reading a lot quickly | This decision |
| Writing code | No. Sentinel tests an app and does not change code |
| Several jobs at once | No. One process, one agent loop (rule 1); free model limits and one shared test login would clash too. A plan does its parts one after another, unattended |

## Decision

- A message with a file or folder and a question is read, not imported. Test case files,
  notes about the app and playbooks keep their own meaning.
- Short: the whole text goes with the question. Long: pieces of 16,000 characters go to the
  quick model, which notes the facts that help, each with its line. The powerful model then
  answers from the notes.
- Code checks the notes: a line that was not in the piece drops the note.
- More than 24 pieces: code picks the lines with the question's words, then those with trouble
  in them, then from the start. Rows of alike log lines are cut to the first and the last.
- Code, not the model, says how much was read.
- Saved passwords, API keys, tokens and "password=..." values are masked before anything is
  sent (rule 8).
- "And in the log, ...?" reads the same file again with the new question.

## Limits

- No PDF or pictures: that needs a new dependency.
- A fact spread over two pieces can be missed. A small model may overlook a line; it cannot
  invent one unnoticed, but it can describe a real line wrongly.
