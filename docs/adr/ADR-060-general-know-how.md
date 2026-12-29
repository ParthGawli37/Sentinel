# ADR-060: General working know-how, not only QA

Status: Proposed (27 Dec 2026). Parth: "not just QA, send also your normal claude code know-how".

## Decision

- Nine more playbooks (ADR-057), about the work around testing: finding the way in code, writing
  a script or test, debugging, reviewing code, git, Windows commands, databases, messages to
  the team, deciding between ways and estimating. All end in words (`gives: words`), so a run
  on the site never gets them.
- Two habits go into every run of the agent: look whether each action had its effect, and
  before finishing go through the task again part by part.
- Code in an answer is kept exactly: between lines of three backticks nothing is cleaned,
  joined or wrapped, on screen and in the reply, also while it is being written.

## What does not go in

- Editing files, running commands and committing on the PC. Sentinel is a tester with a
  browser and a phone; a coding agent needs its own permissions and undo. It writes the code
  or command, the person runs it.
- Several agents at once (rule 1).
- The skill of the model itself. A method helps a small model to skip fewer steps. It does not
  make it as good at hard code or long reasoning.
