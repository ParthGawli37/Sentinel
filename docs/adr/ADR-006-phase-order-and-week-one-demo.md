# ADR-006: Phase order, and a one-week demo slice

- Status: Accepted
- Date: 2026-12-14
- Source: docs/blueprint.md, section 14; "Decisions needed before Phase 0" item 5

**Decision.** The phase order stays as in the blueprint: web testing and reporting first, then framework integration, Android, desktop; voice after v1.0. Before the full Phase 0 to 2 work, a one-week vertical demo slice is built (see `docs/plan-week1.md`):

1. Day 1: repository, packaging, quality gates and CI.
2. Days 2 to 3: agent core: model client, tool pipeline with policy and evidence, single agent loop, `sentinel run`.
3. Days 4 to 5: browser testing with Playwright, app profiles with learned app knowledge, HTML report with linked evidence.
4. Days 6 to 7 (stretch): Android emulator through ADB with the same evidence and report.

**Why.** The owner wants a working demo within the week of 14 Dec 2026. A thin end-to-end slice proves the architecture and gives something to show; the full phases then deepen each part.

**Consequences.**

- The slice follows every architecture rule in CLAUDE.md; it is a narrower scope, not a shortcut.
- Phase 0 spikes not needed for the demo (CDP attach, pywinauto, vision grounding) move to after the demo.
- Android is pulled forward as a stretch goal; it stays droppable.
