# ADR-036: Steps typed in order are done now, in that order

Status: Accepted (22 Dec 2026, Parth: "it is not following instructions, fix it")

## Context

Parth typed "open 3 tickboxes link, login and select Smoke Society, then pick ABC CHSL,
then search and select a society with Demo in name". The model read the comma list as
features and chose `/auto`, so Sentinel explored the login page and wrote nine draft
test cases. It never logged in or picked a society. Two smaller faults showed in the
same run. First, with no project open, the request was dropped after he picked the site.
Second, after Esc, every tool call in the batch the model had already sent still ran.

## Decision

- A message of two or more clauses that start with an action (open, log in, select,
  pick, search, click, type ...) is a list of steps to do now. The first clause must be
  an action that does something, not a check. The message must have no "?" and no
  hands-off words (autopilot, hands-off, on its own, /auto). Sentinel finds this itself,
  before the model, and does not change the order.
- One yes ("do these steps in order"), then one task: "do exactly these steps, in this
  order; nothing else; no exploring, no test cases, no saved workflows; stop and say
  which step failed".
- "open 3", "open tickboxes link": 3 is the site list's third site. A word of a saved
  site's name or address also picks that site. With no site yet, Sentinel asks which
  site and keeps the steps. Picking one with /open then does them.
- A bare "login" step becomes "Log in with the saved test login". "as ROLE" picks the
  role login (ADR-033).
- The model may still answer `/auto`, but only when the person used hands-off words.
  Otherwise its answer becomes a task with the person's words.
- The chat prompt says that what the person types comes first. The numbered options
  are only suggestions, for a starter and for a better next step. They never take the
  place of what was typed (Parth, 22 Dec). Only a bare number, such as "2" or "2 then
  1", picks an option.
- The agent loop checks Esc between the tool calls of one model reply.

Pasted "what to test" messages (ADR-034) are unchanged: they start with a greeting or
"check", not with an action.
