# ADR-001: Terminal-first, interface-independent architecture

- Status: Accepted
- Date: 2026-12-14
- Source: docs/blueprint.md, sections 2.3 and 2.4

**Decision.** Sentinel is terminal-first, but no core component depends on the terminal. v1.0 ships a CLI only. The core is a set of application services that every interface, now or later, calls in the same way and that share the same project data.

**Rules**

1. All business logic lives in core services. A CLI command parses arguments, calls one service method and renders the result. It holds no rules, queries, adapter calls or model calls.
2. Services return typed results (Pydantic models) and raise typed errors. They never print, prompt, read stdin or format text for display.
3. Anything a service needs from a human goes through a port the interface implements: `ApprovalPort` (allow or deny an action), `InputPort` (answer a clarifying question) and `ProgressSink` (receive events). Headless implementations of every port exist from Phase 1 and are used in tests and unattended runs.
4. Progress, logs and status are published as events on the core event bus and persisted, so an interface can stream them live or read them afterwards.
5. All interfaces read and write the same project data through the same services. No interface keeps its own store.
6. Enforced in CI: import-linter forbids every core package from importing `sentinel.interfaces`, and forbids `typer`, `rich` and `click` (and any future web or audio framework) outside `sentinel.interfaces`.

**Core components and the services that expose them**

| Core component | Package | Service facade used by interfaces |
| --- | --- | --- |
| AI provider management | `llm` | `ProviderService`: keys, model lists, probes, routing, usage |
| Agent orchestration | `orchestrator` | `TaskService`: submit, plan, approve plan, resume, cancel |
| Project management | `workspace` | `ProjectService`: create, profiles, environments, grants |
| Computer-use engine | `adapters` + `tools` | No direct facade; reached only through `TaskService` and the tool pipeline |
| QA automation engine | `adapters/frameworks` + `analysis` | `AutomationService`: detect, run suite, generate test |
| Evidence collection | `evidence` | `EvidenceService`: list, open, verify, export |
| Analytics engine | `analysis` | `AnalyticsService`: metrics, trends, failure classification |
| Reporting engine | `reporting` | `ReportService`: build, render, regenerate; `FindingsService`: triage |
| Permission management | `policy` | `PolicyService` (grants, audit) and `ApprovalService` (pending approvals) |
| Execution history | `history` + `runtime` | `HistoryService` and `MonitorService`: tasks, steps, status, logs, cancel, recover |

**Interfaces**

| Interface | Release | Notes |
| --- | --- | --- |
| CLI (Typer + Rich) | v1.0 | The only interface in v1.0: projects, providers, tasks, approvals, monitoring, reports |
| Local web UI | Post-v1 | Evidence browsing and findings management. Runs locally, binds to 127.0.0.1 by default, needs no cloud hosting |
| Voice | Post-v1 | Section 8; uses the same services and ports |
| IDE integrations | Post-v1 | For example a VS Code extension talking to a local Sentinel process |

A web UI or IDE extension runs outside the CLI process, so post-v1 work adds a thin local API (`sentinel serve`, localhost only) that maps HTTP calls one-to-one onto the same services. It contains no business logic and is not built in v1.0.


## Consequences

- v1.0 ships the CLI only. No web UI, voice or IDE code is written before v1.0.
- Every feature is built as a service first, then exposed through a thin CLI command.
- Execution monitoring (status, progress, logs, cancellation, emergency stop, recovery) is specified in blueprint section 2.4 and is part of the core, not the CLI.
