# ADR-045: Sentinel starts nothing the person did not ask for

Status: Accepted (23 Dec 2026). Parth: "why does it perform test or any thing it wants".
Replaces "a URL or an APK starts an investigation at once" of ADR-032.

## What started work on its own

1. Pasting a URL, or a site already known, started a check of up to 40 pages and 20 minutes.
2. When the model read a remark as "check the site", that check began without a yes.
3. The model wrote one short request out as a longer job ("open Bills" became open, filter,
   create), and the agent followed the longer text.

## Decision

- Pasting a URL opens the project and tests nothing. Dropping an APK installs and opens the
  app, then stops. The look-only check is the first choice offered.
- The check needs a yes when the model proposes it. The yes says how long and how far. A
  picked option is its own yes.
- One clear typed step ("open the bills page") is done as typed, like ordered steps
  (ADR-036). "Open it again" still needs the conversation, so the model writes it out.
- Every other task carries the person's own words as its limit: no other pages, extra tests
  or test cases beyond them.
- Read-only web research (ADR-042) still needs no yes: Parth asked for that.

## Limits

The last limit is an instruction to the model, not a lock. What a task may click or change is
still held by the permissions.
