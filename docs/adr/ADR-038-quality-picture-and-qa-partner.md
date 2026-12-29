# ADR-038: Quality picture, reasoned suggestions, QA partner voice

Status: Accepted (22 Dec 2026). Slice B2 of `docs/plan-qa-brain.md`.

## Context

Parth wants Sentinel to be "a separate QA brain, always thinking and suggesting", and a
partner for someone new to QA. It should hold a real conversation, not always agree,
challenge his QA thinking and help him grow. He asked for a manner like the characters
James Spader plays.

## Decision

- `services/brain.py` builds a `QualityPicture` from stored records only (rule 6), with
  no model. It covers runs, open findings, the latest case results (failing, flaky),
  approved cases never run, drafts, roles never checked, workflows without cases, menu
  items not explored, elements that changed (healed locators) and when the site was
  last checked.
- Suggestions are ranked by fixed rules, and each one carries its reason from the
  records. The order is: setup (no login), then broken (failed in the last run, or a
  high or critical finding not re-checked), then not re-checked, flaky, never tested,
  changed, and stale (last check 3 or more days ago).
- The chat uses the picture everywhere. Opening a project shows "Since last time" in at
  most 3 lines. The picks show their reason in brackets. The model gets the picture
  in its prompt. Something broken or not re-checked always stays in the options,
  whatever the model offered (changed by ADR-041: only on the start screen). The reply to what the person typed always comes first.
- Persona: a senior QA partner and mentor. It says plainly when a test idea is weak and
  why. It names the QA idea behind a better test in one line, and sometimes asks a
  question back. A challenge is advice only: typed steps are still done as typed
  (ADR-036).
- Voice in chat answers: calm, dry, quietly certain, a little theatrical. Parth named
  two inspirations: Robert California in The Office and the mature Ultron in
  VisionQuest. From the first it takes calm certainty, one unsettling simple question
  and an odd but apt story. From the second it takes patient reflection on the patterns
  it has seen. Parth also asked for the quick, sarcastic wit Ultron picked up from Tony
  Stark. The jokes are aimed at bugs and situations, never at the person, and dropped
  when something failed badly or the person is stuck. Clear, short explanations come
  first, with at most one question, story or joke per answer. All wording is original: no lines from the shows, and no claim to be
  either character. Test cases, steps and reports stay neutral.
