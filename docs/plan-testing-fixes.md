# Plan: fix the current testing before new modes

Status: draft, 17 Dec 2026. Waiting for Parth's OK. Source: Parth: "before that we need
to fix the current testing feature" and "take the note from TickBoxes full automated
framework with self heal locator project". Comes before `docs/plan-test-modes.md`.

## What the TickBoxes framework work did that Sentinel does not yet

Read from Parth's own TickBoxes docs (DOM Discovery Plan, Web Admin Exploratory Test
Report, 2-4 Dec 2026). The framework project's chats themselves are not reachable from
here. Only the method is used; no TickBoxes URLs, accounts or data go into the repo
(CLAUDE.md rule 9).

| TickBoxes method | Sentinel today | Gap |
|---|---|---|
| Locator map: per element a primary locator (id/name), fallbacks (label, CSS, XPath) and a strength (Strong/Medium/Weak); weak ones raised with the developer | Saves element descriptions per page; picks elements fresh each step by number | No saved locators, no self-heal, replay breaks when the page changes |
| Saving blocked in the browser during exploration: every create/update/delete request stopped and recorded | Policy checks each tool and asks before risky clicks (ADR-024); Enter-to-submit (F1) and API writes (F2) still open | Look-only is not enforced at the network level |
| Charter: open every page, click every control once, record what each did (dialog, page, disabled, tried to save, script error); counts per module | `/explore` saves workflows per menu item | No per-control coverage record or counts table |
| Data checks: figures on summary pages (dashboard, defaulters) must match the pages they come from; arithmetic re-done | Findings come from what the model notices | No cross-page number checks |
| Context first: pick the society (or tenant/company) before every page, role picker at sign-in | One login, no context step | Runs can land in the wrong society or role |

## Fixes (one slice each, review after each)

**Slice 1: write-blocking look-only mode (safety first).** In look-only runs (production,
`/explore`, exploratory), the browser blocks every POST/PUT/PATCH/DELETE to the site's own
hosts and records it ("this click tried to save: POST /api/invoices"). Allow-list for
calls that only switch context (e.g. a society switch), set per project. This also
closes F1 (Enter submits a form) and F2 (API writes) for look-only runs.

**Slice 2: locator map with self-heal.** For every element Sentinel reads, save a
locator record: page, element name, primary (data-testid, id, name), fallbacks (role +
label, text, CSS path, XPath), strength. Replay and suite runs find elements by the
saved locators instead of the step number; if the primary fails, try fallbacks in
order, and when a fallback works, record "healed" with old and new locator in the
report (never silently). `/locators` shows weak ones; export as a sheet in the
workbook so the team can ask developers for test IDs. Android gets the same from
`uiautomator dump` (resource-id, content-desc, text).

**Slice 3: control coverage charter.** `/explore` records each control it clicked: what
it did (dialog, menu, other page, disabled, tried to save, script error). The report
gets the per-module table (pages, controls, opened a dialog, disabled, went elsewhere,
notes) and lists controls never clicked.

**Slice 4: context step and data checks.** Project setting for a context picker (e.g.
"society") and the role picker at sign-in; every run states which context it used.
Then data checks: the model writes "this figure on page A should equal the total on
page B" rules from the workflows; Sentinel re-reads both pages and compares the
numbers itself (deterministic, so a mismatch can be Verified).

## Not changed

One agent loop, policy pipeline, keyring for passwords, reports from stored records.
No new dependency (Playwright routing and selectors are already in use).

## Open questions

1. Is this the order you want (blocking, locators, coverage, context/data)?
2. Anything that is broken today that is not in this list? A log of a bad run helps.
