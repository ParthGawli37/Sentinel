# ADR-024: Action-level risk for clicks and taps

Status: accepted (17 Dec 2026; Parth approved slice 3 of `docs/plan-review-fixes.md`).

## Context

Permissions were set per tool. Every `browser_click` was Execute, so clicking a menu link
and clicking "Delete employee" or "Pay now" were the same to the policy. Unattended runs
(`/auto`) get Execute on test and local sites (ADR-018), so only the prompt ("do not save
or delete anything") stood between the agent and a destructive click.

## Decision

- A tool may declare a `risk` function: from the call's arguments it returns a stronger
  permission and the reason, or nothing. The pipeline decides, asks and audits with that
  permission (CLAUDE.md rule 4: still validate, policy, adapter, evidence and audit).
- `browser_click`, `browser_double_click` and `android_tap` judge the element from its
  label, id/test id and link path (`sentinel.policy.risk`):
  - deletes data (delete, remove, erase, terminate, deactivate, close account...): Delete
  - moves money (pay, buy, checkout, place order, transfer, refund, confirm payment...):
    Modify
  - sends to real people (send, email, notify, invite, publish, post, share): Modify
- With the existing matrix (blueprint 10.2) this means: on local and staging sites a
  person is asked; unattended runs cannot ask, so they skip it (the model is told why);
  on production and unclassified sites it is denied, and Delete on production is denied
  even with a grant.
- Observation and navigation stay as before; typing test data stays Execute, allowed on
  test and local sites only (ADR-018).

## Consequences

- A QA case that needs a delete or payment flow on staging runs it only with a person's yes
  (interactive run), or with `--allow delete` / `--allow modify` for that run.
- Words are matched as whole words, so "Deleted items" or "Payroll" stay ordinary clicks;
  a generic label (e.g. "OK" in a delete confirmation) is not caught by itself, but the
  click that opened it was.
- Not covered yet: pressing Enter to submit a form, and HTTP tools sending writes. Both
  are left for a later slice.
