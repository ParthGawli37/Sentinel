# Week-one demo plan

Agreed with Parth on 14 Dec 2026 (ADR-006). Goal: a working demo where Sentinel takes a plain-language QA task, drives a browser (and, as a stretch, an Android emulator), collects evidence and writes a report.

| Step | Days | What gets built | Done when |
| --- | --- | --- | --- |
| 1. Foundations | 1 | Repo, uv project, package layout, CLI skeleton (`sentinel version`, `sentinel doctor`), ports, ruff, pyright, import-linter, pytest, CI on Windows and Ubuntu, ADRs 002 to 009 | All quality gates green in CI; `git clone` + `uv sync` + `uv run sentinel doctor` works on Windows |
| 2. Agent core | 2 to 3 | `LLMClient` (NIM default, Groq and OpenRouter fallback, Ollama optional), tool registry and `tools.invoke()` with policy and evidence, single agent loop with checkpoints, `sentinel run "<task>"` with live progress and cancel | A task runs end to end against a fake tool set with `FakeLLM` in tests and with NIM live |
| 3. Browser demo | 4 to 5 | Playwright adapter, project profiles with learned app knowledge (ADR-009), findings with evidence IDs, HTML report (PDF by print) linking to screenshots and logs, local fixture web app | `sentinel run` explores the fixture app and produces an HTML report whose findings link to evidence |
| 4. Android stretch | 6 to 7 | ADB adapter: list devices, install APK, tap, type, screenshot, logcat; same evidence and report | A sample APK is tested on an emulator and reported |

After the demo: 24/7 unattended runs (scheduler, recovery, emergency stop), test-framework integration, then the rest of Phases 0 to 2.

## Deviations from the blueprint (week-one slice)

- Day 2 stores tasks, steps, evidence index and audit with the standard-library `sqlite3` module (`sentinel.storage.db`). SQLAlchemy 2 + Alembic replace it when the schema needs migrations.
- The `openai` SDK (3.x) now depends on `httpx2`, a fork of httpx; Sentinel uses `httpx2` directly so one HTTP stack is installed.
- Keys: from day 4 the OS keyring (`sentinel keys`) is read first, then environment variables, so an existing `setx` keeps working. Tests never touch the real keyring.
- The `planner` role writes the plan and the `actor` role runs the tool steps; an unset `planner` uses the `actor` chain.
- Day 3: the browser defaults to Microsoft Edge on Windows (Playwright `msedge` channel) so no browser download is needed; elsewhere bundled Chromium. `SENTINEL_BROWSER` overrides it (`chromium`, `chrome`, `msedge`).
- Day 3: elements are addressed by short IDs (`e1`, `e2`...) that the adapter writes as a `data-sentinel-id` attribute on the page under test. This touches the DOM of the page (attributes only).
- Day 3: Playwright and Jinja2 are core dependencies rather than a `web` extra, so `uv sync` is the only install step for the demo.
- Day 3: reports are task reports (one per run). The other report types in blueprint 9.6 come later.
- Step 4 (Android): ADB only (`uiautomator dump` for the UI tree, `input` for taps and text, `screencap`, logcat for errors and crashes). Appium is not used yet; it comes back if ADB input proves too limited (for example WebViews or complex gestures). Elements are addressed as `a1`, `a2`...
- Step 4: the read-only database and data-quality half of blueprint Phase 4 is not included.
- Step 4: Android is tested here with a fake ADB that mimics an emulator; it has not yet run on a real emulator.
- Step 5 (unattended runs): chosen as the recommended option while Parth's choice between "24/7 runs" and "desktop control" was pending. Schedules live in each project's database; `sentinel watch` is a foreground loop (start it with Windows Task Scheduler for 24/7). Unattended approvals are always denied; grants are stored per schedule. No notifications (email, chat) yet: results are in reports and the watch output.
- Selenium is not part of the demo (Phase 3, existing Selenium suites only).

## Days 4 and 5 (approved by Parth on 15 Dec 2026)

Prompted by the first live run on Parth's PC (all 4 planted bugs found, two rough edges).

| Day | What was built | Done when |
| --- | --- | --- |
| 4 | Missing `favicon.ico` no longer marks a page as failed. Every step result starts with what was done and the page now showing ("Now on page: ..."); acting on element IDs from a page that has changed, or on an unknown ID, is refused with a hint. New browser tools: select, hover, double-click, drag (onto an element or by pixels, for sliders), scroll, upload (project `uploads` folder only, Write permission) and dialog handling (alert, confirm, prompt are recorded and accepted or dismissed). Elements in open Shadow DOM are tagged; labels come from `<label for>`; dropdowns list their options. `sentinel keys set/list/remove` stores provider keys in the OS keyring. | Tests for each action on a local fixture page; checked by script against a public automation-practice site (form, dropdown, all three dialogs, hover, double-click, Shadow DOM, upload, scroll) |
| 5 | `sentinel summary -p <project>`: one HTML page (and PDF) across all runs with findings-per-run chart, outcomes, and each issue marked new, open or not seen (ADR-010). `sentinel watch` refreshes it after every scheduled run. README rewritten around the demo, with screenshots. | Summary built from stored records; headless test; README commands work on Windows cmd |

Deviations and limits (days 4 and 5):

- Issues are matched across runs by page and a similar title (ADR-010). Two different bugs on one page with similar titles can merge; a reworded title on another page stays separate.
- "Not seen" does not mean fixed: the latest run may not have tested that area.
- Drag and drop uses Playwright's mouse; HTML5 drag events work, and pixel drags cover jQuery-style sliders. Canvas and SVG drawing are not supported yet.
- New tabs and pop-up windows opened by the page are not followed yet; the agent stays on the first tab.
- From this sandbox the practice site's third-party scripts (jQuery, CDNs) were blocked, so its date picker, slider and drag-and-drop widgets were only exercised on the local fixture page. They need a check on a normal network.

Open: TickBoxes staging and APK may be used as targets only after supervisor approval (decision 8).
