# ADR-050: One look for the terminal

Status: accepted (23 Dec 2026; Parth picked "Build it as in the pictures" for
`docs/plan-terminal-ui.md`).

## Context

Parth asked for a polished terminal, and that "the user must not be confused by multiple
things in front, everything should look organised and systematic". The start screen listed
models and keys, every step took two or three lines, a question sat among the steps, and bugs
and results came as lists of text.

## Decision

1. **Restyle the chat; no full-screen app.** Rich and prompt-toolkit stay. Scrolling back and
   copying keep working in cmd, and nothing new is installed.
2. **One module holds the look** (`interfaces/cli/look.py`): colours, signs, the box, tables,
   the step line, the status bar. The logo art is in `interfaces/cli/logo.py`.
3. **Each colour has one meaning:** green fine, amber look, red failed, blue the person, grey
   detail. A sign or a word always goes with it.
4. **One box at a time:** the welcome, a question that needs a yes, the result of a run, and
   settings mode. Everything else is plain lines.
5. **One line per finished step**, with the locator or address in grey at the right. This
   replaces the two-line form of ADR-026; its wording rules stay. `/details` still shows all.
6. **Only the step being done and a bar with the time move**, in a real terminal. They go away
   while a question is asked or an answer is written. Files and unattended runs get finished
   steps only, with letters in place of signs when the encoding cannot hold them.
7. **Tables are data.** A reply may carry a `View` (`services/view.py`): counts, facts, rows and
   what a word means (`Tone`), never a colour. The reply's text still says the same, so other
   interfaces, the history and the model lose nothing (ADR-001). If the text was changed on the
   way, the terminal shows the text.
8. **Conversation stays plain sentences** (ADR-041). Only records become tables.

9. **Sentinel asks a cmd window for full colours** at the start. If the window refuses, colours
   fall back to the basic 16 and nothing moves; steps are still printed as they finish.

10. **Every numbered option has the same layout** (added 23 Dec 2026, Parth: "they look like
    confusing sentence", "so we know this option is this and this is this much"): a short bold
    name, how much it is in one column beside the names, and under it one grey line on what it
    does or why it is offered. `services/options.py` fills these in for every command, also for
    options the model made. Sizes come only from the records and fixed limits; minutes only
    after three case runs, from what they took. No number is shown when none is known.
11. **The amber box uses the same layout:** what Sentinel wants in bold, then what it does,
    exactly what, how much and where, then the answers one under the other. "Always" is offered
    only for a site or an app, not for a question about one run, where it had no meaning.

## Consequences

- Models, keys and the browser are no longer on the start screen; they are in `/settings`, and
  a missing key or model is still asked for at the start.
- `/cases` shows a table; "show the steps" (`/cases steps`) shows every step.

## Update, 29 Dec 2026

- Parth: "remove the green robot face at the start". The start screen shows only the SENTINEL
  lettering. The face stays in `docs/brand/` for other uses.
- Steps that Sentinel has just read back ("Shall I go on with what you asked? ...") and that got
  a yes are not asked about a second time in the OK box (ADR-036: one yes).
- What kind of site it is (test, live, on this PC) is set only by an answer to that question, never
  by the words "test", "QA" or "on my" inside another request.
- The report of a job without bugs, but with steps that had a problem, says so in amber. It no
  longer says "No issues found" in green.
