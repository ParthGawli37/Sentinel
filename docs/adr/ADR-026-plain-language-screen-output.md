# ADR-026: Plain-language screen output

Status: accepted (17 Dec 2026; Parth approved Stage A, slice A1b of `docs/plan-stage-a.md`).

## Context

Parth: "half of what is generated is not understandable". The screen showed tool names
(`browser_click`), element handles (`e12`), evidence IDs (`ev_...`), raw tool results and
JSON the model wrote. He asked to keep URLs and locators but explain each line in plain
language.

## Decision

1. **Every step line starts with a plain sentence**: `> Click the "Save" button ...`, then
   a dim second line with the where: URL or locator (`#save`, `/settings`). Each tool may
   give a describer (`ToolSpec.describe`); browser tools name elements by kind and text
   (link, button, field, dropdown, checkbox). Tools without one use the `PLAIN` table in
   `tools/wording.py`.
2. **Every step result is one short outcome**: `done`, `skipped: <why>`,
   `page shows problems: <what>` (console errors, failed requests, 4xx/5xx), or
   `failed: <error>`. The full tool result stays in the run log and evidence.
3. **Approvals read as a sentence**: "Sentinel wants to <plain action> on your
   test/live/local site. This <effect>." with the where line, and numbered choices
   `1 Yes, once  2 No  3 Yes, for <host> until I close Sentinel` (y/n/a still work,
   default No). An unattended run prints "Not done: nobody is here to say yes."
4. **Model replies are cleaned before the person sees or stores them**
   (`core/plain.py`): fenced JSON and tool-call lines removed, evidence IDs dropped,
   element handles and tool names replaced by plain words. URLs and finding, case and
   task IDs stay. Both system prompts ask the model to write plainly.
5. **Details on demand**: `/details on|off` shows the full tool result under each step for
   one session. Unexpected errors say "Something went wrong inside Sentinel (<type>). The
   details are in the log: type /logs to see them."; the traceback goes to the A1 log.

## Consequences

- Evidence IDs remain in findings, reports and logs (CLAUDE.md rule 5); only the live
  screen drops them.
- Wording lives in one module, so later slices (A1c) can reuse it.
