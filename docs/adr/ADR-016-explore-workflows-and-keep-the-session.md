# ADR-016: Explore workflows module by module, resume, and keep the login

- Status: Accepted (2026-12-16, from Parth's OrangeHRM runs)
- Relates to: ADR-009 (learned knowledge), ADR-012 (chat), ADR-015 (saved logins)

## Context

Exploring a real app (11 modules) never finished: every run stopped at 20 steps, began
with a fresh login, wasted steps re-reading pages, and kept nothing from a stopped run.

## Decision

- **`save_workflow` tool.** As soon as a module is explored the agent saves its workflow
  (page, daily use, steps, tabs, fields, buttons) in the project database (`workflows`
  table, one row per module). `reports/workflows.md` is rewritten after every save.
- **Resume.** Documented workflows are part of the knowledge given to every run, and the
  explore prompt starts from the first module without one.
- **`/explore [AREA]`** (and an `explore` chat intent) runs rounds of 40 steps on its own
  while each round adds workflows (at most 6 rounds), then lists every workflow and
  offers to write positive and negative cases per module. `/workflows` shows them.
- **Session kept.** The browser's cookies for the project's own sites are saved in the
  OS keyring (`cookies:<project>`, at most 2400 bytes) when a run ends and put back when
  the next starts. `/logout` removes them with the saved login.
- **Fewer wasted steps.** Page reads wait (up to about 2.5 s) for pages drawn by script,
  so element IDs are there; the agent is told not to re-read after an action.
- **Chat step limits.** Chat tasks get 40 steps and QA design 60. The CLI keeps 20.
- **QA mindset.** The agent and the chat speak as a senior QA engineer with 10 years of
  experience: workflows first, then happy path, negative cases, edge cases and risk.

## Consequences

A stopped exploration loses nothing. Session cookies are secrets and stay in the
keyring, never in files, prompts or reports.

## Update (2026-12-16, after the first full /explore run)

- Asking in words for an Excel or Word file of the test cases runs `/export` directly
  (no agent task). Exports carry scenario IDs: Excel has a "Test scenarios" sheet
  (TS ID, scenario, case IDs) before "Test cases" (TC ID, TS ID, ...); Word headings
  start with the TS ID.
- QA design works from documented workflows instead of exploring again, and covers every
  module with at least one positive and one negative case (chat: up to 45 cases, 80 steps).
- Several numbered picks in one line ("2 then 1", "1, 3") run in that order.
- An address that does not load raises a clear error and the last page is reopened in a
  fresh tab, so the agent is not left on the browser's error page.
- A call repeated 3 times within 12 steps gets a loop note telling the agent to change
  approach or finish.
- List arguments sent as one string (evidence IDs, workflow steps) are accepted.

## Update (2026-12-16, explore in the app's own order)

Parth saw `/explore` jump between modules and menus at random. Exploring now follows a
navigation map:

- The first `/explore` only reads the navigation (top bar left to right, then the sidebar
  or menu top to bottom, opening each menu to read its sub-menus) and saves it with the
  `save_navigation` tool (table `nav_items`). Each module's sub-menu items come right
  after it, so one module is finished before the next. Log out / sign out items are
  skipped.
- Then one run per item, in map order ("item 4 of 23"). `save_workflow` ticks the item
  off; `skip_menu_item` marks one that cannot be explored, with the reason. An item not
  written down after 2 runs is skipped so the map keeps moving.
- The next `/explore` resumes at the first item not ticked. `/explore remap` reads the
  menu again (ticks kept), `/explore restart` explores everything again, and other words
  (`/explore leave`) explore only the matching items.
- The map with its ticks is in every prompt, in `/workflows` and in `workflows.md`;
  workflows are listed in map order. `/auto` learning names the matching map items in
  order. With no menu to read, the old round-based exploration is used.

## Update (2026-12-16, fixes from a staging run)

- Login: `browser_login` is OK when the page moved on after submit; errors on the next
  page are reported as page problems, not as a failed login.
- Dropdowns and menus drawn in a portal (Radix and similar): items with roles option,
  menuitem, combobox, checkbox, radio, switch, treeitem and cmdk items are listed, and
  items of an open popup come first, marked "(in open popup)". Clicking the page behind
  an open popup explains what to do instead of timing out silently. Typing into a
  button-like dropdown clicks it and types on the keyboard.
- Every page state lists the page's own API calls (fetch/XHR: method, status, URL), so
  "check the network tab" uses captured evidence; the agent has no DevTools.
- An API host the app's pages call, whose name shares a word with the site's host
  (api.stg.example-shop.in for example-shop-staging.web.app), takes the site's class
  instead of "unclassified".
- The agent may not make up URLs or query parameters.
- The same call is not run again after it failed twice, or after 4 repeats in 12 steps.
- If the browser window is closed under a run, it is opened again on the last page.
