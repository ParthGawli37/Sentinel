# ADR-003: PDF reports by printing the HTML report in headless Chromium

- Status: Accepted (to be confirmed by a print-quality check during the web demo)
- Date: 2026-12-14
- Source: docs/blueprint.md, sections 9.4 and 12; "Decisions needed before Phase 0" item 2

**Decision.** PDF reports are produced by printing the rendered HTML report with Playwright's headless Chromium. ReportLab is not a dependency.

**Why.** One Jinja2 template then produces both formats, so HTML and PDF never drift apart. Playwright is already the primary web adapter, so this adds no new dependency.

**Consequences.**

- Report templates must include print CSS (page breaks, headers, footers).
- If print quality fails the check, ReportLab is reconsidered in a new ADR.
