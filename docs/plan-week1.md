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
- Keys come from environment variables; OS keyring storage is added after the demo.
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

Open: TickBoxes staging and APK may be used as targets only after supervisor approval (decision 8).
