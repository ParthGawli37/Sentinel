# Plan: a polished, organised terminal

Status: draft, 23 Dec 2026. Waiting for Parth's OK. Nothing is built yet.

## What Parth asked

"Even in terminal can we have polish look user interface", and "the user must not be confused
by multiple things in front, everything should look organised and systematic".

## How it would look

The pictures are previews with example data.

![Start screen](images/ui-1-start.png)
![While it works](images/ui-2-working.png)
![Results and typing](images/ui-3-results.png)

## The rules that keep it organised

1. **Always the same order:** what you typed, what Sentinel did or says, then your typing line,
   then the status bar at the bottom.
2. **One box at a time.** Only three things get a box: the welcome, a question that needs your
   OK, and the result of a run. Everything else is plain lines.
3. **One line per step.** The page or locator sits in grey on the right, not on a second line.
4. **Each colour means one thing:** green = fine, amber = look at this, red = failed, blue = you
   and the numbers you can type, grey = extra detail. A sign or a word always goes with it.
5. **Setup details stay out of sight.** Models, keys and the browser leave the start screen and
   live in /settings. They show only when something is wrong, such as a missing key.

## What changes

| Part | Now | After |
|---|---|---|
| Start screen | Logo, 3 lines of models and keys, a guide box | Same logo and face, one small box: project, last time, next |
| Status bar | None | Project, kind of site, role, open bugs |
| While it works | Two or three lines per step | One line per step, a moving mark on the current one, time, "Esc stops" |
| Asking for your OK | Yellow text among the steps | Its own amber box, same three choices |
| Bug list and results | Lists of text | A short sentence, then a tidy table |
| Typing help | Grey text and "Did you mean" | Same behaviour, matching colours |

What Sentinel does, and what it says, stays the same. Conversation answers stay plain sentences
without tables; only lists of records (bugs, test cases, results) become tables.

## Ways to build it

- **A. Restyle the chat we have (recommended).** Same tools as today (Rich and prompt-toolkit),
  nothing new to install. You can still scroll up and copy text.
- **B. A full-screen app with fixed panes.** More like a desktop program, but it needs a new
  library and a rewrite of the chat screen. Scrolling and copying get harder in cmd, and more is
  on screen at once, which goes against rule 2.
- **C. Only new colours.** Quick, but the screen stays as crowded as it is now.

## Build order

1. One place for colours, signs and boxes; start screen; status bar; typing line.
2. Steps on one line, the moving mark, the amber OK box.
3. Tables for bugs, test cases and results. The chat service hands over the rows as data, and
   the terminal only draws them (ADR-001).

Then all the gates, an ADR, and a stop for Parth's review.

## Checks

- Works in Windows cmd and Windows Terminal. Only signs that the usual cmd fonts have are used:
  no emoji, no rounded corners. Parth's own cmd window is the final check.
- A narrow window (80 columns) shortens the grey text first, never the sentence.
- Output sent to a file, and unattended runs, stay plain text with no moving parts.
- Start-up time is measured before and after, and must not get slower.
- Typing during a run and Esc keep working while the mark moves.

## Based on

The PR 19 branch, so PR 18 and PR 19 should be merged first.
