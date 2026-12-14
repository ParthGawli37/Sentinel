# ADR-004: Windows 10/11 is the only fully supported OS for v1

- Status: Accepted
- Date: 2026-12-14
- Source: docs/blueprint.md, sections 1.4 and 13; "Decisions needed before Phase 0" item 3

**Decision.** v1 is built and supported for Windows 10/11 with Python 3.12. The core (everything except desktop control and Windows-only helpers) must also run on Linux, so CI runs on `windows-latest` and `ubuntu-latest`.

**Why.** The development and target machine is Windows; desktop control (pywinauto) is Windows-only. Keeping the core portable keeps CI cheap and the code honest.

**Consequences.**

- Paths go through `pathlib`; no hardcoded separators or drive letters.
- Windows-only modules live behind the `desktop` extra and are skipped on other platforms.
