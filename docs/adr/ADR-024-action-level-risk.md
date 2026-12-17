# ADR-024: Action-level risk for clicks and taps

Status: accepted (17 Dec 2026; Parth approved slice 3 of `docs/plan-review-fixes.md`). Slice 3
is not complete until follow-ups F1 (Enter submits a form) and F2 (HTTP API writes) in that
plan meet their acceptance criteria.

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
- The element is judged by what the model saw and by the live element at the moment of
  the click: its text, aria-label, title, value, name, id, test ids, `data-action`, class
  names (icon classes such as `bi-trash`) and those of its icons. So a misleading label
  ("Save" with `data-action="delete-user"`), an icon-only button, and a button relabelled
  after the model looked are all caught. Zero-width characters and soft hyphens are ignored,
  and camelCase ids are split.
- A button that only says yes (Yes, OK, Confirm, Continue...) takes the risk of the dialog
  it sits in ("Delete employee John?"); Cancel never does.
- A browser `confirm()` that asks to delete, pay or send is dismissed unless the click that
  opened it was itself allowed as risky. The page state says so.
- `browser_select` is judged by the option picked ("Delete selected" in an actions dropdown).
  `browser_login`'s submit button is judged like a click.
- `browser_open` and `http_get` on an address that deletes (`/users/7/delete`,
  `?action=remove`) need Delete. Other words in an address don't count, because opening
  `/checkout` or `/blog/post/1` only shows a page.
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
- Open follow-ups, tracked with acceptance criteria in `docs/plan-review-fixes.md`: F1 Enter
  submits a form, F2 HTTP API writes. Known limit F3: an element that says nothing about
  itself (no words, classes, icons or confirm) cannot be judged.
