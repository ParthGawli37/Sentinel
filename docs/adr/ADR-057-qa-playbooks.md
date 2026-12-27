# ADR-057: QA know-how as short playbooks

Status: Proposed (27 Dec 2026). Parth: "your pro cost too much so i want you teach every thing
you know and do to sentinel". Daily QA work should run on Sentinel's own, cheap models.

## Decision

- **Know-how is text, not training.** 17 Markdown files in `src/sentinel/playbooks/library`
  say how to do one kind of QA work each: numbered steps, hard rules, and the shape of the
  answer. Each is under 320 words, because a small model follows a page and loses a book.
- **Code picks them.** The `when` phrases at the top of a file are matched with the person's
  words (spelling put right first). At most two go into a prompt. No model call is spent, and
  small talk loads nothing.
- **Where they are used.** In the chat: every message that calls for one. In a run started
  from the chat: the ones its words call for, shown as "Following my playbook: ...". Writing
  test cases: always test cases and test design, plus one for the area. Reviewing imported
  cases: test cases.
- **Where they are not.** Steps typed in order, saved test cases, look-only checks and learning
  runs keep their exact instructions.
- **How, never what.** The words around a playbook say that it does not widen the task
  (ADR-045) and does not change the choice between talking and working.
- **Finished text.** Bug reports, "what to test first", ticket questions and status reports
  end in words (`gives: words`). When such an order is answered in words, the second look of
  ADR-056 is skipped. "What to test first" and ticket questions go to the powerful model
  (`think: hard`, ADR-054).
- **The person can teach it.** A `.md` file given with the word "playbook" is copied to
  `<home>/playbooks` and used for every app. The same file name replaces a built-in one.
  Facts about one app still belong in `about-the-app.md` (ADR-056), never here (rule 9).

## Limits

- What real models make of the playbooks is not tested here (no keys): only picking, routing
  and what reaches the prompt.
- Matching is by words. A request in very different words gets no playbook and is answered as
  before; add the phrase to `when`.
- A playbook makes the prompt about 400 tokens longer, in a run on every step.
