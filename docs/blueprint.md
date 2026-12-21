# Project Sentinel — Master Planning Blueprint

Dec 14, 2026 · @Parth

## Executive summary

Sentinel should be built as a single-process, Windows-first Python application: one agent loop, a policy gate in front of every tool, specialised adapters for each target surface, and an evidence store that every action writes to. Reports are rendered from that evidence, never from model prose alone. Nothing below is implemented yet; this is a plan awaiting approval.

### Status legend used throughout

| Label | Meaning |
| --- | --- |
| Planned | In scope, design agreed, not built |
| Spike | Feasibility must be proven by a time-boxed prototype before committing |
| Deferred | Deliberately out of the first release; design leaves room for it |
| Implemented | Built and passing its phase acceptance criteria (nothing yet) |

### Key architectural decisions

1. **Modular monolith, single agent.** One Python process, one orchestrator loop. No microservices, no multi-agent swarm. Sub-planners can be added later behind the same interface.
2. **Adapters before pixels.** Playwright, Selenium, ADB/Appium, Newman and native CLIs are the primary control paths. Screenshot-driven mouse and keyboard control is the last-resort fallback, never the default.
3. **Evidence is the spine.** Every tool call produces an immutable evidence record (screenshot, DOM snapshot, log, HTTP exchange, command output, hash). Every finding must cite evidence IDs and carry a verification status.
4. **Policy gate on every action.** Each tool declares the permission it needs (Observe through Delete). A central policy engine decides allow, ask or deny before execution.
5. **Provider-neutral AI layer.** NVIDIA NIM, Groq, OpenRouter and Ollama all expose OpenAI-compatible chat APIs, so one thin client with per-provider profiles covers them. LangChain is not adopted by default.
6. **Project profiles isolate applications.** Each tested application (TickBoxes included) lives in its own profile and workspace. The core never contains application names.
7. **Reports from a canonical data model.** One report model feeds HTML (Jinja2), PDF (HTML printed by headless Chromium) and Excel (openpyxl) renderers.
8. **Terminal-first, interface-independent (approved, ADR-001).** v1.0 ships a CLI only (Typer + Rich). All business logic lives in core services that no interface owns, so a local web UI, voice and IDE integrations can be added later without rewriting the core. See section 2.3.

## 1. Product Requirements Document

Sentinel is a locally run, terminal-first QA agent that turns a tester's instruction into authorised actions, collected evidence and a verified report. Its first measurable goal is one end-to-end loop: instruction → web test run → evidence → HTML/PDF/Excel report, against any web application configured as a project profile.

### 1.1 Target users

| User | Primary need | Typical session |
| --- | --- | --- |
| Manual QA tester | Faster exploratory testing and less repetitive documentation | "Explore the visitor module on staging and draft test cases" |
| Automation engineer | Understand, extend and run an existing framework | "Add a TestNG test for logout timeout and run the smoke suite" |
| QA lead | Trustworthy summaries for stakeholders | "Produce the regression report for build 1.4.2" |
| Developer | Reproduce and isolate a failure | "Why did CheckoutTest fail on CI last night?" |

### 1.2 Core use cases

1. **Assess** an application: crawl a web app or inspect an APK, map screens and flows, produce an Application Assessment Report.
2. **Design** tests: generate a test strategy, scenarios and test cases (Gherkin, Excel, or framework code) traced to requirements.
3. **Execute** tests: run existing suites (Maven, Gradle, npm, Newman, pytest) or agent-driven exploratory sessions, capturing evidence.
4. **Investigate** failures: parse reports and logs, re-run with extra tracing, classify as product defect, test defect, environment or flaky.
5. **Analyse** data: read CSV/XLSX/DB extracts (read-only by default) and flag data-quality issues.
6. **Report**: render any of the 14 report types from stored evidence, in PDF, Excel, HTML and CSV.

### 1.3 Functional requirements

| ID | Requirement | Priority | Phase |
| --- | --- | --- | --- |
| FR-01 | Accept natural-language tasks through CLI (interactive and one-shot) | Must | 1 |
| FR-02 | Plan a task into explicit steps the user can view before execution | Must | 1 |
| FR-03 | Route model calls to a configured provider with fallback | Must | 1 |
| FR-04 | Enforce per-project permissions on every tool call | Must | 1 |
| FR-05 | Record every action as an evidence item with hash and timestamp | Must | 1 |
| FR-06 | Drive Chromium, Edge, Firefox via Playwright | Must | 2 |
| FR-07 | Run and parse existing suites: TestNG, JUnit, Cucumber, Playwright, pytest, Newman | Must | 3 |
| FR-08 | Generate framework-compatible test code into a project, behind approval | Should | 3 |
| FR-09 | Read PDF, DOCX, XLSX, CSV, HTML, logs, ZIP inside authorised paths | Must | 1 |
| FR-10 | Render reports in HTML, PDF, Excel, CSV from one data model | Must | 2 |
| FR-11 | Control Android devices and emulators via ADB and Appium | Should | 4 |
| FR-12 | Observe and control Windows desktop applications | Could | 5 |
| FR-13 | Voice input (STT) and spoken updates (TTS) as a separate interface | Could | Post-v1 |
| FR-14 | Track model usage, tokens and estimated cost per task and project | Should | 1 |
| FR-15 | Resume an interrupted task from its last checkpoint | Should | 2 |
| FR-16 | Show live progress, task status and execution logs for running tasks | Must | 1 |
| FR-17 | Cancel a running task cleanly from the interface or by signal | Must | 1 |
| FR-18 | Global emergency stop that halts all computer control within 1 s | Must | 2 |
| FR-19 | On start-up, detect interrupted tasks, clean up orphaned processes and offer resume | Must | 2 |
| FR-20 | HTML reports link every finding to its screenshots, logs, traces and execution record | Must | 2 |
| FR-21 | Expose all capabilities through core services usable without any interface | Must | 1 |

### 1.4 Non-functional requirements

- **Local execution:** runs on one Windows 10/11 machine with Python 3.12; cloud is used only for model inference when a hosted provider is chosen.
- **Offline mode:** with Ollama configured, every non-voice-cloud feature works without internet.
- **Traceability:** 100% of findings in a report link to at least one evidence item.
- **Safety:** no Write, Modify, Delete or Execute action on a production target without an explicit grant recorded in the audit log.
- **Secrets:** API keys never appear in logs, prompts sent to models, evidence or reports.
- **Replaceability:** swapping a model provider is a config change, not a code change.
- **Performance target:** CLI start under 2 s; evidence write under 200 ms per item excluding video.
- **Quality gates:** ruff, pyright (strict on core), import-linter contracts, pytest with coverage ≥ 80% on core packages.
- **Interface independence:** core packages import no interface library (Typer, Rich, Click, or any future web or audio framework); enforced by import-linter.

### 1.5 Out of scope for v1

- Any interface other than the CLI: the local web UI, voice interaction and IDE integrations are designed for but not built in v1.0.
- iOS testing, cloud device farms, distributed execution, multi-user server mode.
- Autonomous fixing of product code.
- Load testing at scale (Sentinel may call k6/JMeter later, but does not replace them).
- Bypassing CAPTCHAs, MFA or other anti-automation controls on any target.
- Security testing beyond passive observation (no exploitation or scanning of systems without separate written authorisation).

## 2. System architecture

Sentinel runs as one local process in which every action, whatever its source, flows through a single tool pipeline that checks policy before acting and records evidence after. The orchestrator never touches a browser, device or file directly.

```
  Interfaces (thin, replaceable)
    CLI: Typer + Rich   [v1.0]        Local web UI      [post-v1]
    Voice               [post-v1]     IDE integrations  [post-v1]
                       |
                       |  call services, implement ports, subscribe to events
                       v
  Application services (the only API an interface may use)
    Projects | Providers | Tasks | Approvals | Monitor | Automation
    Evidence | Findings | Analytics | Reports | History
                       |
                       v
        Orchestrator (single agent)  ------>  Model router
        plan > approve > execute               NIM (Nemotron), Groq,
        > verify > report (checkpointed)       OpenRouter, Ollama
                       |
                       v
Policy engine <--  Tool pipeline (tools.invoke)  -->  Evidence store
permissions,       validate > policy > adapter        hashed blobs, SQLite,
grants, audit      > evidence + audit, every call     findings + status
                       |                                   |
                       v                                   v
        Adapters (structured first, pixels last)       Reporting
        Browser | API | Shell | Android | Desktop      HTML, PDF, Excel, CSV

Maven, Gradle, npm, Newman and pytest run through Shell; Desktop arrives in Phase 5.
```

The pipeline is the only path from the model's decisions to the outside world, so safety and traceability are enforced in one place rather than in each adapter. The service layer is the only path from an interface into the core, so every interface gets the same behaviour.

### 2.1 Request flow

1. An interface (the CLI in v1.0) calls `TaskService.submit()` with the instruction and project; the service creates a task bound to one project profile.
2. The orchestrator asks the model router's planner role for a step plan. State-changing steps raise an approval request through `ApprovalService`, which whichever interface is attached answers.
3. Each step becomes a tool call into the pipeline, which validates arguments and asks the policy engine for allow, ask or deny.
4. The adapter acts on the target and checks a post-condition; the pipeline stores artefacts and the audit entry.
5. A compact observation returns to the orchestrator, which decides the next step or re-plans.
6. When the task ends, the reporting module builds the requested reports from the evidence store, not from conversation history.

### 2.2 Runtime and deployment

Installed as a Python package with optional extras; started as `sentinel` from any terminal. State lives in per-project SQLite files and a content-addressed folder (section 7). External processes Sentinel may start and supervise: Playwright browsers, Appium server, build tools and the Ollama server if configured, plus Sentinel's own emergency-stop watchdog (section 2.4). No Sentinel-owned network service is exposed in v1.0.

### 2.3 Interface independence (ADR-001, approved 14 Dec 2026)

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

### 2.4 Execution monitoring

Every running task can be watched, cancelled, stopped in an emergency and recovered, whichever interface started it.

| Capability | Design | Phase |
| --- | --- | --- |
| Task status tracking | Persisted states: `QUEUED`, `PLANNING`, `AWAITING_APPROVAL`, `EXECUTING`, `VERIFYING`, `REPORTING`, `PAUSED`, `CANCELLING`, `CANCELLED`, `INTERRUPTED`, `FAILED`, `DONE`; every transition stored with time and cause | 1 |
| Live progress | Typed events (task started, step started or finished, approval requested, provider fallback, artefact saved, task finished) on the event bus; the CLI renders them with Rich live views, `sentinel status` lists active and recent tasks | 1 |
| Execution logs | Redacted, structured JSON lines per task in the project workspace, plus a readable `<task>.log` beside them, and Sentinel's own daily `logs/sentinel.log` (ADR-025); `sentinel logs <task> --follow` streams them | 1 |
| Cancellation | A cancellation token checked between steps and passed into adapters; the in-flight evidence write completes, sessions are released, the task becomes `CANCELLED`. In the CLI, the first `Ctrl+C` cancels gracefully | 1 |
| Global emergency stop | A separate watchdog process listens for a global hotkey (Win32 `RegisterHotKey`) and for a second `Ctrl+C`. It signals the main process, and if control has not stopped within 1 s it kills the registered process tree (browsers, Appium sessions, desktop input). It works even when the main process hangs | 2, mandatory before desktop control in Phase 5 |
| Recovery and cleanup | Every external process Sentinel starts is registered with its PID. On start-up and via `sentinel recover`, tasks left in `EXECUTING` become `INTERRUPTED`, orphaned processes are ended, staging and temporary files are cleaned, and the user chooses resume from the last checkpoint or close | 2 |

## 3. Component and module architecture

Sentinel is one installable Python package with internal modules layered so that lower layers never import higher ones. The layering is enforced by import-linter contracts in CI, not by convention. No package outside `interfaces` may import `interfaces`, Typer or Rich.

| Module | Layer | Responsibility | Must not import |
| --- | --- | --- | --- |
| `interfaces.cli` | Interface (v1.0) | Typer commands and Rich views only: parse arguments, call one service, render results; implements the ports | anything except `services`, `ports` and `core` |
| `interfaces.*` (web, voice, ide) | Interface (post-v1) | Not present in v1.0; same rules as the CLI | anything except `services`, `ports` and `core` |
| `services` | Application API | The service facades in section 2.3; the only entry point for interfaces; transaction boundaries | `interfaces` |
| `ports` | Application API | `ApprovalPort`, `InputPort`, `ProgressSink` protocols and headless implementations | `interfaces` |
| `orchestrator` | Application | Task intake, planner, step executor loop, checkpoints, retries | adapters directly (goes through tools) |
| `llm` | Application | Provider clients, router, fallback, capability registry, usage metering | tools, adapters |
| `tools` | Application | Tool registry and the single `invoke()` path: schema validation → policy → adapter → evidence | cli, orchestrator |
| `policy` | Domain service | Permission model, project grants, approval decisions, audit log | adapters, llm |
| `evidence` | Domain service | Evidence items, content-addressed blob store, redaction, hashing | adapters, llm |
| `reporting` | Domain service | Report data model, builders per report type, HTML/PDF/XLSX/CSV renderers | adapters, llm (except an optional narrative step via an injected interface) |
| `analysis` | Domain service | Test-result parsers, failure classifier, flaky detection, data-quality checks | adapters |
| `history` | Domain service | Tasks, steps, status transitions, execution logs, checkpoints | adapters, llm |
| `runtime` | Infrastructure | Cancellation tokens, process registry, emergency-stop watchdog, start-up recovery | orchestrator, llm |
| `adapters` | Infrastructure | browser, desktop, android, api, shell, frameworks, filesystem | orchestrator, llm, cli |
| `workspace` | Infrastructure | Project profiles, isolated workspace folders, path guard, document parsers | orchestrator |
| `core` | Foundation | Settings, typed config, IDs, clock, event bus, error types, logging with secret redaction | everything else |

### 3.1 The tool contract

Every capability the model can use is a tool with five declared parts: a name, a Pydantic input schema, the permission it needs (Observe … Delete), the target it touches (path, URL, device, process), and a handler in an adapter. The orchestrator can only reach adapters through `tools.invoke()`, which always runs the same pipeline:

1. Validate arguments against the schema.
2. Resolve the target and ask `policy` for allow, ask or deny.
3. On ask, emit an approval-requested event and wait on `ApprovalPort`, which the attached interface implements (the CLI prompts; a headless run denies unless a grant already covers the action).
4. Run the adapter handler with a timeout.
5. Write evidence (inputs, outputs, artefacts, hashes) and an audit entry, including on failure.
6. Return a compact, model-friendly observation; large artefacts stay in the evidence store and are referenced by ID.

### 3.2 Agent loop (single agent)

The orchestrator runs a plan-act-observe loop as an explicit state machine: `PLANNING → AWAITING_PLAN_APPROVAL → EXECUTING → VERIFYING → REPORTING → DONE`, with `PAUSED` and `FAILED` reachable from any state. State is checkpointed to SQLite after every step so a task can resume (FR-15). A hand-written state machine is preferred over LangGraph for v1; LangGraph is re-evaluated at the end of Phase 2 if branching plans become complex.

### 3.3 Project profiles

A profile is a folder of YAML plus secrets references: targets (environments and their URLs, devices, databases), classification (dev, staging, production), default permissions, framework locations, report branding and known test accounts by reference only. The core reads profiles through one typed schema, so application-specific knowledge such as TickBoxes' staging and production URLs never appears in code.

## 4. AI provider architecture

All four requested providers can sit behind one OpenAI-compatible client, so Sentinel needs a thin routing layer rather than a framework. Nemotron through NVIDIA's hosted NIM endpoints is the default route; Groq, OpenRouter and Ollama are configured alternatives and fallbacks.

### 4.1 Provider facts that shape the design

- NIM serves models through OpenAI-compatible APIs, including tool calling, and recent Nemotron NIMs also expose Anthropic-compatible APIs ([NVIDIA NIM docs](https://docs.nvidia.com/nim/large-language-models/2.0.8/day-0/get-started-nemotron-3-ultra.html)).
- Tool calling is model-specific. NIM's documentation lists which models support it, and for some Nemotron reasoning models it requires detailed thinking to be off ([NIM function calling](https://docs.nvidia.com/nim/large-language-models/1.15.0/function-calling.html)). Capability must therefore be detected per model, not assumed per provider.
- Self-hosting a NIM container needs an NVIDIA GPU, Docker and Linux (Ubuntu is the validated OS). On a Windows laptop, Sentinel should treat NIM as a hosted API and use Ollama for local inference.
- The Nemotron line now includes vision-language models aimed at screenshots and computer use, such as Nemotron 3.5 Super VL ([NVIDIA blog](https://developer.nvidia.com/blog/post-train-nvidia-nemotron-3-5-super-vl-for-specialized-computer-use-agents/)) and Nemotron Nano 12B v2 VL, which supports tool calling on the VLM NIM ([NIM VLM docs](https://docs.nvidia.com/nim/vision-language-models/1.5.0/function-calling.html)). These are Spike candidates for the vision role.

### 4.2 Role-based routing

Sentinel never asks for "a model"; it asks for a role. Each role maps to an ordered chain of provider/model pairs in config.

| Role | Needs | Default chain (to be confirmed in Phase 1 spike) |
| --- | --- | --- |
| `planner` | Long-context reasoning, reliable tool calls | NIM Nemotron large reasoning model → OpenRouter equivalent → Ollama local model |
| `actor` | Fast, cheap tool calls inside the loop | NIM Nemotron small/medium model → Groq → Ollama |
| `coder` | Test code generation in Java/TS/Python | Strongest available coding model on any configured provider |
| `vision` | Screenshot understanding, element grounding | NIM Nemotron VL model → OpenRouter VL model; disabled if none pass the probe |
| `writer` | Report narrative from structured findings | Any model passing the JSON-schema probe |

Model IDs are discovered from each provider's model list at startup and cached; they are never hardcoded in source.

### 4.3 Capability detection

A capability record per provider/model holds: context window, tool calling, parallel tool calls, JSON-schema output, image input, streaming, reasoning toggle, and price per million tokens. It is filled in two ways:

1. A seed file shipped with Sentinel, versioned and editable.
2. `sentinel models probe`, which runs five tiny live checks (plain chat, single tool call, JSON-schema output, image description, 16k-token echo) and stores pass/fail with a date. A role refuses a model that has not passed its required probes.

### 4.4 Fallback and resilience

- Retry the same model on timeouts and 5xx with exponential backoff (max 2 retries), then move down the chain.
- On 429, move down the chain immediately and cool the provider for its `retry-after` window.
- Never fall back from a local model to a cloud model when the project is marked `data_locality: local-only`.
- Validate every structured response against its Pydantic schema; on failure, one repair attempt with the validation error, then fall back.
- Every fallback is logged as an event and shown in the task summary.

### 4.5 Usage and cost monitoring

Each call records provider, model, role, task ID, input/output tokens, latency, outcome and estimated cost (from the capability record's price). `sentinel usage` shows totals by day, project and role. Per-project budgets (tokens or currency) cause a pause-and-ask when 80% is reached and a hard stop at 100%.

### 4.6 Data sent to models

The prompt builder redacts known secrets, masks values from fields marked sensitive in the profile, and sends screenshots to cloud providers only when the profile allows it. Evidence blobs are referenced by ID; only the excerpt the model needs is included.

### 4.7 Library choice

Use the official `openai` Python SDK with a per-provider `base_url`, wrapped by Sentinel's own `LLMClient` interface. LangChain is not adopted: it would add a large dependency for features this layer does not need, and its abstractions would leak into the tool contract. LiteLLM is the fallback option if provider quirks become costly to maintain.

## 5. Computer-use architecture

Sentinel controls targets through the most structured channel available and drops to pixels only when nothing better exists. For each step, the executor tries three tiers in order: (1) an API or CLI, (2) a DOM or accessibility tree, (3) a screenshot plus vision model plus coordinates.

### 5.1 Adapter families

| Adapter | Primary library | Control channel | Status |
| --- | --- | --- | --- |
| Web (managed) | Playwright for Python | Launches Chromium, Chrome or Edge channels, Firefox, WebKit with fresh contexts | Planned |
| Web (attach) | Playwright `connect_over_cdp` | Attaches to a running Chrome or Edge started with a debugging port and a non-default profile directory | Spike |
| Web (legacy) | Selenium 4 | Used when an existing framework is Selenium-based or a grid is required | Planned |
| API | httpx + Newman CLI | Direct HTTP calls; Postman collections run headless via Newman | Planned |
| Shell | subprocess with allow-listed commands | Maven, Gradle, npm, pytest, git, adb | Planned |
| Android | adbutils/ADB + Appium (UiAutomator2) | Device and emulator control, APK install, UI hierarchy XML | Planned (Phase 4) |
| Windows desktop | pywinauto (UIA backend) + mss screenshots | UI Automation tree first, then coordinates | Spike (Phase 5) |
| Vision fallback | Vision-role model | Annotated screenshot (numbered boxes from the accessibility tree) → model picks a box, not raw pixels | Spike |

### 5.2 Constraints to design around

- **Existing browser sessions:** attaching works for Chromium-based browsers over CDP. Firefox attach is not supported by Playwright and is out of scope. Recent Chrome versions refuse remote debugging on the user's default profile, so Sentinel uses a dedicated profile directory it manages.
- **Edge and Chrome** are Playwright "channels" of Chromium and need the real browser installed; Firefox and WebKit use Playwright's own builds.
- **Eclipse** (SWT) and **VS Code** (Electron) expose only partial accessibility trees. Prefer their headless routes: Maven/Gradle and the `code` CLI for VS Code, and project files on disk. GUI control of either is a Phase 5 Could-have.
- **Postman GUI** automation is not planned; Postman work goes through exported collections, environments and Newman.
- **Desktop control shares the user's mouse and keyboard.** It runs only after an explicit session grant, shows a visible "Sentinel is driving" overlay, and stops on a global hotkey. Running it inside a Windows VM or a second user session is recommended.

### 5.3 Observation model

Every adapter returns the same `Observation` shape: a short text summary for the model, a structured snapshot (accessibility tree, DOM outline, UI hierarchy XML or HTTP exchange), and evidence IDs for full artefacts (screenshot, HAR, trace, video, logcat). The model sees the summary and a pruned snapshot; humans see everything in the report.

### 5.4 Action model

Actions are semantic first (`click(role=button, name="Save")`, `fill(label="Email", value_ref=secret:qa_user)`) and positional last (`click_xy`). Positional actions are always preceded and followed by screenshots stored as evidence. Credentials are passed by reference and resolved inside the adapter, so the model never sees them.

### 5.5 Verification after each action

After each state-changing action the adapter checks an expected post-condition (URL change, element visible, HTTP status, toast text). A step without a passing post-condition is marked `UNVERIFIED`, and anything built on it inherits that status in the report.

## 6. Automation framework integration architecture

Sentinel works with existing frameworks through their own build tools and report files; it never re-implements a test runner. Each ecosystem is a framework plugin with five parts: detect, model, run, parse, generate.

### 6.1 Plugin parts

1. **Detect:** identify the ecosystem from marker files (`pom.xml`, `testng.xml`, `build.gradle`, `package.json` with `@playwright/test`, `*.postman_collection.json`, `pyproject.toml` with pytest, `*.feature`).
2. **Model:** build a project map by static analysis (tree-sitter for Java, TypeScript and Python): test classes, page objects, step definitions, base classes, config readers, driver factories, tags and suites.
3. **Run:** call the native command (`mvn test -Dtest=...`, `gradle test`, `npx playwright test`, `newman run`, `pytest`) through the shell adapter with an allow-listed command template.
4. **Parse:** read the runner's machine output into Sentinel's normalised `TestRun` model.
5. **Generate:** write new tests that follow the project's existing patterns, behind Write approval.

### 6.2 Supported ecosystems and result formats

| Ecosystem | Run via | Results read from | Phase |
| --- | --- | --- | --- |
| Java + Selenium + TestNG | Maven or Gradle | `testng-results.xml`, Surefire JUnit XML | 3 |
| Java + Cucumber (Gherkin) | Maven or Gradle | Cucumber JSON, JUnit XML | 3 |
| Java + REST Assured | Maven or Gradle | Surefire JUnit XML | 3 |
| Playwright (TS/JS) | npm / npx | Playwright JSON reporter | 3 |
| Playwright / Selenium (Python) | pytest | JUnit XML via `--junitxml` | 3 |
| Postman collections | Newman CLI | Newman JSON reporter | 3 |
| Appium (Java or Python) | Maven / pytest | Same as host framework | 4 |
| Allure (any of the above) | Existing setup | `allure-results` folder | 3 (read only) |

### 6.3 Normalised result model

`TestRun` (suite, environment, build, start/end, command, exit code) contains `TestCaseResult` items (ID, name, tags, status, duration, failure message, stack trace, attached artefacts). Statuses map to one vocabulary: passed, failed, broken, skipped, flaky. This model feeds the analysis module and every execution, regression and defect report.

### 6.4 Test generation workflow

1. Retrieve two or three existing tests closest to the requested one as style exemplars.
2. Generate the test plus any new page-object methods into a staging copy, never directly into the working tree.
3. Compile only (`mvn -q test-compile` or equivalent); feed compiler errors back for up to two repairs.
4. Run the single new test against a non-production target.
5. Show a unified diff with the run result; apply to the project only on approval, ideally onto a new git branch.

### 6.5 Failure investigation

The analysis module classifies each failure as product defect, test defect, environment or data issue, or flaky. Signals: stack trace location (test code versus application), assertion type, history of the same test across runs, re-run outcome, and HTTP or console errors captured in evidence. Each classification is stored with a confidence value and stays `SUSPECTED` until a human or a deterministic re-check confirms it.

### 6.6 Prerequisites Sentinel does not install

JDK, Maven or Gradle, Node.js, Android SDK and Appium server stay under the user's control. `sentinel doctor` checks versions and PATH and explains what is missing; it does not install toolchains silently.

## 7. Local filesystem architecture

Sentinel reads and writes only inside paths a project has been granted, and keeps everything it produces in an isolated per-project workspace. All file access goes through one `PathGuard`; no module opens files by itself.

### 7.1 Workspace layout

```
%LOCALAPPDATA%\Sentinel\            (or a root chosen at setup)
  sentinel.db                        global settings, provider registry, usage
  projects\<project-id>\
    profile\                         project.yaml, targets.yaml, permissions.yaml
    project.db                       tasks, steps, evidence index, findings, audit
    evidence\<sha256[0:2]>\<sha256>  content-addressed blobs (screenshots, logs, HAR, traces)
    runs\<run-id>\                   run manifest and raw runner outputs
    staging\<task-id>\               generated code and edits awaiting approval
    reports\<report-id>\             rendered HTML, PDF, XLSX, CSV + report manifest
```

One SQLite database per project keeps projects isolated and makes a project folder portable as a single archive.

### 7.2 Path authorisation

- Grants are path prefixes with a permission level, for example `D:\work\tickboxes-automation` = Read + Analyse + Execute.
- Every path is canonicalised before checking: absolute, symlinks and junctions resolved, case-folded, `..` removed. A path that resolves outside its grant is denied.
- UNC network paths, other drives, user profile folders and Windows system folders are denied unless granted explicitly.
- Writes outside the workspace need Write; overwriting an existing file needs Modify; removal needs Delete and goes to the Recycle Bin (send2trash), never a hard delete.
- Writes are atomic: temporary file, fsync, rename.

### 7.3 Document and archive readers

| Format | Reader | Notes |
| --- | --- | --- |
| PDF | pypdf (text), pdfplumber (tables) | PyMuPDF is faster but AGPL-licensed: avoid unless licence is acceptable |
| DOCX | python-docx | Paragraphs, tables, headings |
| XLSX | openpyxl (read-only mode) | Large sheets streamed row by row |
| CSV | Python csv; pandas optional for analysis | Encoding sniffing for Windows-1252 exports |
| HTML | selectolax or BeautifulSoup | Includes test-report HTML |
| Logs | Streaming line reader with pattern library | Size-capped excerpts go to the model |
| ZIP | zipfile, read in place | Rejects absolute paths and `..` entries; caps total uncompressed size and file count; no nested auto-extraction beyond depth 2 |
| Source code | tree-sitter | Java, TypeScript, JavaScript, Python, Gherkin |

### 7.4 Large inputs

Readers produce chunks with source location (file, page, sheet and cell, line). Chunks are indexed in SQLite FTS5 for keyword search within the project. Vector embeddings are Deferred; they can be added later, possibly reusing your DocIntel retrieval components, without changing the reader interface.

## 8. Voice architecture

Voice is a post-v1 interface and is not built in v1.0. When added, it is an interface package like the CLI: it turns speech into calls to the same services and turns events into short spoken updates. Sentinel must install and run with no audio dependencies at all.

### 8.1 Pipeline

1. **Capture:** `sounddevice` microphone stream, push-to-talk hotkey by default (wake words are Deferred).
2. **Segment:** voice activity detection (Silero VAD) trims silence.
3. **Transcribe:** STT provider returns text with a confidence score.
4. **Interpret:** the text enters the normal task intake as if typed; low-confidence transcripts are echoed for confirmation.
5. **Speak:** a TTS subscriber listens to selected events (plan ready, step failed, approval needed, task done) and speaks a one or two sentence summary.

### 8.2 Providers

| Direction | Provider | Runs | Role |
| --- | --- | --- | --- |
| STT | faster-whisper | Local, CPU int8 or GPU | Default |
| STT | openai-whisper | Local, PyTorch | Optional; heavier install |
| STT | Cloud STT (e.g. Groq-hosted Whisper) | Cloud | Optional, behind data-locality rules |
| TTS | Windows SAPI via pyttsx3 | Local | Zero-setup fallback |
| TTS | Piper | Local, ONNX voices | Default local neural voice |
| TTS | Fish Audio | Cloud API | Optional premium voice |

Fish Audio's official Python SDK installs as `fish-audio-sdk`, reads the key from `FISH_API_KEY` or a direct argument, and selects a voice by `reference_id` ([Fish Audio docs](https://docs.fish.audio/developer-guide/sdk-guide/python/text-to-speech)). Sentinel stores that key in the OS keyring, exposes voice selection as `voice.tts.voice_id` in config, and pins the SDK version because the package recently changed its client and version scheme.

### 8.3 Voice safety rules

- Voice can start, pause and query tasks, but cannot grant Write, Modify, Delete or production Execute approvals. Those always need a keyboard confirmation.
- Spoken text passes the same redaction as logs: no secrets, tokens, test passwords or masked field values.
- Audio recordings are not stored by default; transcripts are stored as evidence only when the project enables it.
- Speech output is rate-limited (at most one update per 15 s unless an approval is pending) so long runs do not become noise.

## 9. QA analytics and reporting architecture

A report is a rendering of stored, verified records, never free-form model output. The model may write narrative paragraphs, but every number, status and finding in a report comes from the database, and every finding links to evidence.

### 9.1 Core records

| Record | Key fields |
| --- | --- |
| `EvidenceItem` | id, sha256, kind (screenshot, DOM, HAR, trace, video, log, command output, HTTP exchange, file excerpt), mime, step\_id, target, captured\_at, redaction flags |
| `Step` | task\_id, tool, arguments (redacted), permission used, outcome, post-condition result, evidence\_ids |
| `TestRun` / `TestCaseResult` | as in section 6.3 |
| `Finding` | id, type (defect, observation, improvement, risk, data quality, security observation), title, severity, priority, environment, steps to reproduce, expected, actual, verification status, confidence, evidence\_ids, origin (agent or human), reviewer |
| `ReportManifest` | report type, scope, filters, input record IDs and hashes, template version, model used for narrative, generated\_at |

### 9.2 Verification status

| Status | Rule | Shown in headline counts |
| --- | --- | --- |
| Verified | Reproduced deterministically at least twice, or confirmed by a named reviewer | Yes |
| Observed | Seen once with supporting evidence, not yet reproduced | Yes, labelled |
| Suspected | Inferred by analysis or the model with partial evidence | No, listed separately |
| Unverified | An action's post-condition was not confirmed | No |
| Rejected | Refuted by re-test or reviewer; kept for audit | No |

Only a human or a deterministic re-check can promote a finding to Verified. The model can propose; it cannot verify.

### 9.3 Report pipeline

1. **Collect:** gather records for the requested scope (project, environment, build, date range, tags).
2. **Analyse:** compute metrics (pass rate, failure categories, flaky rate, defect density by module, trend versus previous run).
3. **Review:** new findings enter a triage queue in `FindingsService`, where a tester accepts, edits or rejects them (`sentinel findings review` in v1.0; the post-v1 web UI uses the same service).
4. **Build:** a report builder for the chosen type selects sections and produces a `ReportDocument` (sections, tables, charts, findings, appendix of evidence).
5. **Narrate (optional):** the writer model drafts summaries from the structured document; a checker rejects any narrative containing a number not present in the data.
6. **Render:** HTML, PDF, XLSX and CSV renderers consume the same `ReportDocument`.
7. **Record:** the manifest stores input hashes so any report can be regenerated identically later.

### 9.4 Renderers

| Format | Technology | Why |
| --- | --- | --- |
| HTML | Jinja2 templates, inline SVG charts, embedded thumbnails linking to evidence | Primary, interactive, self-contained single file |
| PDF | The same HTML printed by headless Chromium via Playwright | Reuses an existing dependency; avoids hand-building layouts in ReportLab and WeasyPrint's GTK setup on Windows |
| Excel | openpyxl with one sheet per table, native Excel charts, frozen headers, data validation for status columns | Testers keep working in the file |
| CSV | Python csv | Raw tables for other tools |

ReportLab stays a fallback for PDF only if Chromium printing proves unsuitable in the Phase 2 spike.

### 9.5 Navigable evidence in HTML reports

Evidence is stored independently of any interface and any report; reports only reference it.

- Each HTML report is written as a bundle: `report.html` plus an `evidence/` folder holding copies of the referenced artefacts, joined by relative links, so the bundle still works when zipped, moved or opened offline. `--evidence link` uses links into the workspace instead of copies.
- Every finding links to its screenshots (thumbnail to full image), log excerpts with a link to the full log, Playwright traces, HAR files, command output, and the execution record of its task.
- Each task has an execution record page: a timeline of steps with status, permission decision, duration, provider used and the evidence for each step.
- A browser cannot open Playwright traces directly, so each trace link sits beside the local command `playwright show-trace <path>`. The hosted trace viewer is not used, to keep evidence on the machine.
- Copied evidence is checked against its stored SHA-256 when the bundle is written; a mismatch fails the report.

### 9.6 Report catalogue

| Report | Main inputs | Phase |
| --- | --- | --- |
| Test Execution | TestRun, findings | 2 |
| Defect | Verified and Observed findings | 2 |
| Application Assessment | Crawl map, observations | 2 |
| Test Case Specification | Generated and approved test cases | 2 |
| Test Strategy | Profile, assessment, risk input | 3 |
| Regression | Two or more TestRuns compared | 3 |
| API Testing | Newman / REST Assured runs, HTTP evidence | 3 |
| Executive QA | Aggregated metrics and top findings | 3 |
| Product Improvement | Improvement-type findings | 3 |
| Mobile Testing | Android runs, device matrix | 4 |
| Database Quality | Read-only query results, data-quality checks | 4 |
| Financial QA | Calculation checks against expected values defined in the profile | 4 |
| Performance | Timings from traces and runner durations; external tool results imported | 5 |
| Security Observation | Passive observations only (headers, cookies, exposed errors) | 5 |

Financial QA and Performance reports depend on project-defined expectations and external tools; Sentinel reports on them but does not invent pass criteria.

## 10. Security and permissions architecture

The model proposes actions; only the policy engine and the human decide what runs. Every tool call is checked against the permission it needs, the target's environment class and the project's grants, and the decision is written to an append-only audit log.

### 10.1 Permission levels

| Level | Allows | Examples |
| --- | --- | --- |
| Observe | Look without reading content in depth | Screenshot, list windows, list devices, page title |
| Read | Read content | Open files, read DOM, GET requests, SELECT queries |
| Analyse | Send read content to a model, compute metrics | Summarise logs, classify failures |
| Execute | Run something that can change target state | Click Save, POST/PUT requests, run a test suite, install an APK |
| Write | Create new files or records | Save a report outside the workspace, add a new test file |
| Modify | Change existing files or records | Edit a page object, update a config |
| Delete | Remove files, records, apps | Recycle a file, uninstall an APK, DELETE request |

Levels are separate grants, not a ladder: a project can allow Write without Modify.

### 10.2 Default decision matrix

| Environment class | Observe / Read / Analyse | Execute | Write / Modify | Delete |
| --- | --- | --- | --- | --- |
| Local / dev | Allow | Allow | Ask | Ask |
| Staging / test | Allow | Ask per task | Ask | Ask, every time |
| Production | Allow (Analyse asks if data leaves the machine) | Deny unless granted per task | Deny unless granted per task | Deny |
| Unclassified target | Ask | Deny | Deny | Deny |

Grants have a scope (target, path, tool) and a lifetime (once, this task, this session, persistent). Persistent grants for production targets are not allowed.

### 10.3 Secrets

- API keys and test credentials are stored in the OS keyring (Windows Credential Manager through the `keyring` library). Environment variables are accepted for CI.
- Profiles reference secrets as `secret:<name>`; adapters resolve them at the last moment.
- A logging filter redacts registered secret values and common key patterns from logs, evidence text, prompts and reports. Tests assert that a planted canary key never appears anywhere in output.

### 10.4 Databases

Database targets connect with read-only credentials by default. As a second layer, every query is parsed (sqlglot) and only SELECT is allowed unless a write grant exists. Queries get a statement timeout and a row cap, and results larger than the cap are summarised, not fetched whole.

### 10.5 Untrusted content and prompt injection

- Text from tested applications, files and web pages is passed to the model as data, inside clearly delimited blocks, never as instructions.
- The model cannot change permissions, grants, profiles or policy; those tools do not exist in its tool list.
- Plans that include Execute, Write, Modify or Delete steps are shown to the user before execution.
- Shell access uses allow-listed command templates per framework plugin; free-form shell is a separate, off-by-default grant.
- Outbound network calls are limited to configured model providers and the project's declared targets.

### 10.6 Audit and kill switch

The audit log records who or what requested each action, the decision, the grant used and the evidence IDs. Entries are hash-chained so tampering is detectable. Cancellation, the emergency-stop watchdog and recovery are specified in section 2.4.

## 11. Proposed repository structure

One repository, one `src`-layout package, managed with uv. Optional capabilities are pip extras so a base install stays small: `sentinel[web]`, `sentinel[android]`, `sentinel[desktop]`, `sentinel[all]`. A `sentinel[voice]` extra is added only post-v1.

```
sentinel/
  pyproject.toml              uv, ruff, pyright, pytest, import-linter config
  .importlinter               layer contracts (section 3) + interface-independence contracts (section 2.3)
  README.md  SECURITY.md  CHANGELOG.md
  docs/
    adr/                      architecture decision records (one per key decision)
    architecture/  user-guide/  profiles/
  src/sentinel/
    core/                     settings, ids, event bus + event types, errors, logging + redaction
    ports/                    ApprovalPort, InputPort, ProgressSink + headless implementations
    services/                 project, provider, task, approval, monitor, automation, evidence,
                              findings, analytics, report, policy, history services
    interfaces/
      cli/                    typer app, commands/ (thin), rich views, port implementations
                              (web/, voice/, ide/ are added here post-v1; none exist in v1.0)
    orchestrator/             intake, planner, executor, state machine, checkpoints
    llm/                      client, providers/, router, capabilities, probes, usage
    tools/                    registry, contract, invoke pipeline, builtin tool specs
    policy/                   permissions, matrix, grants, approvals, audit
    evidence/                 models, blob store, hashing, redaction
    workspace/                profiles, path_guard, readers/, archive, fts index
    adapters/
      browser/                playwright_adapter, selenium_adapter, cdp_attach
      api/                    http_client, newman_runner
      shell/                  command templates, runner
      android/                adb, appium, apk_inspect     (extra: android)
      desktop/                uia, screen, input, overlay  (extra: desktop)
      frameworks/             java_testng/, cucumber/, playwright_js/, pytest/, postman/
    analysis/                 result parsers, failure classifier, flaky, data_quality
    history/                  task and step records, status transitions, execution logs
    runtime/                  cancellation tokens, process registry, watchdog, recovery
    reporting/
      model/                  ReportDocument, sections
      builders/               one module per report type
      renderers/              html, pdf, xlsx, csv
      templates/              jinja2 templates, css, assets
      bundle/                 evidence copy, relative links, hash verification, execution record pages
    storage/                  sqlalchemy models, repositories, alembic migrations
  profiles/examples/          generic-web-demo/, sample-android/  (no real company data)
  tests/
    unit/  contract/  integration/  e2e/  security/  golden/
    headless/                 every CLI scenario run through services with headless ports
    fixtures/                 local demo web app, sample frameworks, sample reports
  scripts/                    dev helpers (fixture server, probe runner)
```

Real project profiles, including any TickBoxes profile, live outside the repository in the user's workspace folder, so no company URLs, accounts or data are ever committed.

## 12. Technology compatibility assessment

Ten of the fifteen proposed technologies are adopted as proposed; LangChain is dropped, LangGraph is deferred, ReportLab and openai-whisper are replaced by better-fitting defaults, and Appium is adopted with prerequisites. Every "Adopt" item is still confirmed by the Phase 0 environment spike on the actual Windows machine.

| Technology | Verdict | Reasoning and conditions |
| --- | --- | --- |
| Python 3.12 | Adopt | Widest wheel coverage on Windows for pywinauto, CTranslate2 (faster-whisper) and tree-sitter. Re-test 3.13 after Phase 2. |
| Typer | Adopt | Typed CLI, sub-commands, shell completion. |
| Rich | Adopt | Tables, live progress, diff views, approval prompts. |
| LangChain | Do not adopt | Sentinel needs an OpenAI-compatible client and a tool registry, both small. LangChain adds churn and wraps the tool contract Sentinel must own for policy and evidence. |
| LangGraph | Defer | Useful for complex branching graphs and checkpointing, but a single explicit state machine suffices for v1. Re-evaluate at the end of Phase 2. |
| SQLite | Adopt | One file per project, FTS5 for search, WAL mode for concurrent reads. |
| SQLAlchemy 2 + Alembic | Adopt | Typed ORM and migrations; keeps a path to PostgreSQL if a server mode ever appears. |
| Playwright (Python) | Adopt | Primary web adapter; traces, HAR, video, PDF printing. CDP attach limited to Chromium-based browsers. |
| Selenium 4 | Adopt (scoped) | For existing Selenium frameworks and grids, not as Sentinel's own web driver. |
| Appium | Adopt with prerequisites | Needs Node.js, the Appium server, the UiAutomator2 driver and the Android SDK. Sentinel checks and explains; it does not bundle them. |
| ADB | Adopt | Via `adbutils` or the platform-tools binary; device list, install, logcat, screenshots. |
| ReportLab | Replace (fallback only) | HTML plus Chromium print gives one template for HTML and PDF. ReportLab only if print quality fails the spike. |
| openpyxl | Adopt | Read-only streaming for inputs, rich formatting and charts for outputs. |
| Whisper (openai-whisper) | Replace with faster-whisper (post-v1) | Same model family, lower memory, CPU int8 mode suited to laptops. openai-whisper stays optional. |
| Fish Audio | Adopt (optional, post-v1) | Official SDK, key in keyring, version pinned. Cloud only, so subject to data-locality rules. |

### 12.1 Additions recommended

| Library | Purpose |
| --- | --- |
| uv | Python, dependency and lockfile management |
| Pydantic v2 | Config, tool schemas, structured model output |
| openai SDK + httpx | Provider-neutral model client and HTTP adapter |
| keyring | Secret storage in Windows Credential Manager |
| tree-sitter | Source parsing for Java, TS, JS, Python, Gherkin |
| pywinauto + mss | Windows UI Automation tree and fast screenshots |
| sqlglot | SQL parsing for read-only enforcement |
| Jinja2 | Report templates |
| pypdf, pdfplumber, python-docx, selectolax | Document readers |
| Piper, sounddevice, Silero VAD | Local voice stack (post-v1) |
| send2trash | Recoverable deletes |

## 13. Dependency and infrastructure assessment

Sentinel itself needs only Python and a model provider key; everything else is per-capability and checked by `sentinel doctor`. The heaviest optional costs are disk for Android emulator images and RAM for local models.

### 13.1 Machine requirements

| Capability | Minimum | Recommended | Notes |
| --- | --- | --- | --- |
| Core + web + reports | Windows 10/11, 8 GB RAM, 5 GB disk | 16 GB RAM, SSD | Playwright browsers take roughly 1 GB |
| Local models (Ollama) | 16 GB RAM, CPU only | 32 GB RAM or a GPU with 8 GB+ VRAM | CPU-only tool calling will be slow; plan hosted providers as default |
| Android emulator | Hardware virtualisation enabled, 10 GB free disk | 16 GB RAM, 20 GB disk | Emulator images are large; a physical device avoids this |
| Desktop control | Single monitor at 100% scaling to start | Dedicated VM or second Windows user | DPI scaling is a known source of coordinate errors |
| Voice (post-v1) | Microphone, speakers | GPU optional for faster-whisper | CPU int8 is adequate for short commands |

### 13.2 External software (user-installed, version-checked)

| Software | Needed for | Check |
| --- | --- | --- |
| Python 3.12 + uv | Everything | `sentinel doctor` |
| Playwright browsers; real Chrome/Edge for channels | Web | `playwright install` status |
| JDK 17+, Maven or Gradle | Java frameworks | `java -version`, `mvn -v` |
| Node.js LTS, npm | Playwright JS, Newman, Appium | `node -v` |
| Newman | Postman collections | `newman -v` |
| Android SDK platform-tools, emulator | Android | `adb version` |
| Appium server + UiAutomator2 driver | Android UI automation | `appium driver list` |
| Ollama | Local models | API ping on localhost |

### 13.3 Accounts and keys

| Service | Required? | Use |
| --- | --- | --- |
| NVIDIA API key (build.nvidia.com) | Recommended default | Nemotron via hosted NIM |
| Groq | Optional | Fast actor-role fallback |
| OpenRouter | Optional | Broad model fallback, including vision |
| Fish Audio | Optional, post-v1 | Premium TTS |

Free tiers and trial credits change often; Phase 0 records current limits for each provider before routing defaults are fixed.

### 13.4 Development infrastructure

- GitHub repository with Actions on `windows-latest` (primary) and `ubuntu-latest` (core only).
- CI jobs: lint and types, unit and contract tests, integration tests against the local fixture web app with Playwright, security canary tests, golden report comparisons.
- Model calls in CI use recorded responses (cassettes); live-provider tests run nightly or manually with a small budget cap.
- Android and desktop tests run locally on a tagged schedule, since hosted Windows runners do not provide emulators or an interactive desktop reliably.

## 14. Development roadmap

Sentinel v1.0 is built in seven phases and ships as a CLI-only product; the first usable release (v0.1) arrives at the end of Phase 2. Each phase ends at a review gate where you approve the work against the criteria in section 15 before the next phase starts. Additional interfaces come after v1.0.

| Phase | Effort | Scope | Gate |
| --- | --- | --- | --- |
| 0 Foundations and spikes | 2 weeks | Repo, quality gates incl. interface-independence contracts, doctor, provider probes, 4 spikes | Spike ADRs |
| 1 Agent core and services | 3 weeks | Service layer and ports, thin CLI, model router, tool pipeline, policy, evidence, history, live progress, logs, cancellation | Core is safe |
| 2 Web testing and reporting MVP | 4 weeks | Playwright, findings triage, 4 reports with navigable evidence, emergency stop, recovery and cleanup | **v0.1 MVP** |
| 3 Framework integration | 4 weeks | Run and parse 5 ecosystems, failure triage, test generation | v0.2 |
| 4 Android and data (droppable) | 4 weeks | ADB, Appium, APK testing, read-only databases, data quality | v0.3 |
| 5 Desktop control (droppable) | 3 weeks | UIA adapter, vision fallback, emergency-stop drills on the desktop | v0.4 |
| 6 Hardening | 2 weeks | Packaging, user guide, threat review, interface-independence audit, real-project trial | **v1.0 (CLI only)** |

Post-v1 interfaces, each scheduled only after its own approval:

| Phase | Scope | Gate |
| --- | --- | --- |
| 7 Local API and web UI | `sentinel serve` on localhost; evidence browser; findings management | v1.x |
| 8 Voice interface | Section 8, over the same services and ports | v1.x |
| 9 IDE integrations | For example a VS Code extension over the local API | v1.x |

Phases 4 and 5 are independent of each other and can be swapped or dropped; nothing in Phases 0 to 3 depends on Android or desktop control. v1.0 contains no web UI, voice or IDE code, and the post-v1 phases add interfaces without changing core services. Week counts (about 22 weeks to v1.0) are relative sizing, not commitments, and are re-estimated at every gate.

## 15. Acceptance criteria for each phase

A phase is complete only when every criterion below passes in CI or in a recorded manual demo with evidence, and the user approves the phase review. All phases also require the standing gates: ruff clean, pyright strict on core packages with zero errors, import-linter contracts passing, and core coverage of at least 80%.

### Phase 0: Foundations and spikes

- [ ] Repository, uv lockfile, CI on Windows and Ubuntu, pre-commit hooks running all quality gates.
- [ ] `sentinel doctor` reports Python, browsers, JDK, Node, ADB and Ollama status correctly on the dev machine.
- [ ] Provider probe spike: each configured provider passes or fails the five probes, with results recorded; at least one Nemotron model passes tool calling.
- [ ] Spike reports written as ADRs for: CDP attach, Chromium PDF printing, pywinauto on Eclipse and VS Code, vision-model grounding on three sample screens.
- [ ] ADR-001 (interface independence) committed, and its import-linter contracts fail the build when a core package imports `sentinel.interfaces`, Typer or Rich.

### Phase 1: Agent core and services

- [ ] A one-shot CLI task reads a folder, summarises it and writes a Markdown note into the workspace, with plan shown and approved first.
- [ ] The same task runs through the services with headless ports and no CLI, and produces the same stored results; every CLI command has such a headless test.
- [ ] Live progress shows each step's status as it runs; `sentinel status` lists tasks and `sentinel logs <task> --follow` streams the redacted log.
- [ ] Cancelling a running task stops it before the next step, completes the in-flight evidence write, releases sessions and records `CANCELLED`.
- [ ] Killing the primary provider mid-task triggers fallback, and the task completes; the fallback appears in the task summary.
- [ ] A tool call to a path outside the grant is denied and audited; an Execute on a production-classified target is denied without a task grant.
- [ ] A planted canary API key does not appear in logs, prompts, evidence or output (automated test).
- [ ] `sentinel usage` shows tokens and estimated cost per task.

### Phase 2: Web testing and reporting MVP (v0.1)

- [ ] Against the bundled fixture web app, Sentinel explores at least 10 screens and produces an Application Assessment Report in HTML, PDF and XLSX.
- [ ] Every finding in the HTML report links to its screenshots, logs, traces and execution record, and every link still works after the report folder is zipped and opened on another machine.
- [ ] The emergency-stop hotkey halts a running browser task within 1 s, including when the main process is made unresponsive in a test.
- [ ] After Sentinel is killed mid-task and restarted, the task shows `INTERRUPTED`, orphaned browser processes are gone, staging is cleaned, and resume works.
- [ ] A seeded bug in the fixture app is found, reproduced twice and reported as Verified; a non-reproducible issue stays Observed.
- [ ] Regenerating a report from its manifest gives an identical data section (golden-file test).
- [ ] An interrupted task resumes from its last checkpoint.

### Phase 3: Framework integration (v0.2)

- [ ] Detects, runs and parses the sample Java/Selenium/TestNG/POM project, a Cucumber project, a Playwright TS project, a pytest project and a Postman collection.
- [ ] Generates one new TestNG test that compiles, passes against the fixture app and matches existing page-object style; nothing is written to the project until approved.
- [ ] Classifies 20 seeded failures with at least 80% agreement with the labelled answers.
- [ ] Produces Regression, API Testing and Executive QA reports from two runs.

### Phase 4: Android and data (v0.3)

- [ ] Installs a sample APK on an emulator and a physical device, navigates five screens via Appium, and collects screenshots and logcat as evidence.
- [ ] A database target with read-only credentials rejects an UPDATE at the parser layer before reaching the database.
- [ ] Mobile Testing and Database Quality reports render with evidence links.

### Phase 5: Desktop control (v0.4)

- [ ] Opens a Windows app, completes a five-step task via the UIA tree, and uses the vision fallback for at least one step, with before and after screenshots.
- [ ] The emergency stop halts desktop control within 1 s and releases mouse and keyboard.

### Phase 6: Hardening (v1.0)

- [ ] Clean install from the wheel on a fresh Windows VM in under 15 minutes following the user guide.
- [ ] Threat-model review completed and all high findings closed.
- [ ] Two real project profiles used for two weeks each with no data leaving the declared targets and providers.
- [ ] Interface-independence audit: each module in `interfaces/cli` reviewed for business logic, and the headless suite covers every CLI command.
- [ ] The v1.0 package contains no web UI, voice or IDE code.

### Post-v1 interfaces (for later approval)

- [ ] Local web UI binds to 127.0.0.1 by default, needs no cloud hosting, and calls only existing services; no new business logic is added to support it.
- [ ] A spoken command starts a task; spoken approval of a Write is refused and redirected to the keyboard.
- [ ] Sentinel installs and runs with voice and web extras absent.

## 16. Technical risks and limitations

The largest risks are model reliability in long tool-calling loops, the fragility of desktop control, and scope: the brief describes several products' worth of features for what is likely one developer. The roadmap orders work so the evidence-and-reporting core is useful even if later phases slip.

| Risk | Likelihood | Impact | Mitigation |
| --- | --- | --- | --- |
| Scope exceeds one developer's capacity | High | High | Phases ship usable releases; Android and desktop are droppable; web UI, voice and IDE work is post-v1 |
| Business logic leaks into CLI commands, blocking later interfaces | Medium | High | Service layer from Phase 1, import-linter contracts, headless tests for every command, Phase 6 audit |
| Model makes wrong or invented claims in findings | High | High | Model cannot verify; status rules in 9.2; number-consistency check on narrative; human triage queue |
| Tool-calling quality varies by model and provider | High | Medium | Capability probes, role-based routing, schema validation with one repair, fallbacks |
| Prompt injection from tested pages or files | Medium | High | Content passed as data, no policy tools exposed to the model, plan approval for state-changing steps |
| Accidental change to a production system | Low | Very high | Production denies Execute/Write/Modify/Delete by default, no persistent grants, read-only DB credentials plus SQL parser |
| Desktop control unreliable (DPI scaling, partial UIA trees in Eclipse and VS Code, focus stealing) | High | Medium | Prefer CLI and file routes; desktop is Phase 5 and Could-have; VM recommended |
| Existing-session browser attach breaks with Chrome security changes | Medium | Low | Use a Sentinel-managed profile; attach is a convenience, not a dependency |
| Hosted provider pricing, limits or model IDs change | High | Medium | Model IDs discovered at runtime; budgets and cost table in config; Ollama local fallback |
| Local models too slow on CPU for the agent loop | High | Medium | Hosted default; local models used for small roles or offline mode only |
| Android toolchain setup friction | Medium | Medium | `sentinel doctor` with exact fixes; physical device as alternative to emulator |
| Secrets leak into logs, prompts or reports | Medium | High | Keyring storage, redaction filter, canary tests in CI |
| Evidence storage growth (video, traces) | Medium | Low | Retention policy per project; video off by default; content-addressed dedupe |
| Dependency churn (Fish Audio SDK, Appium majors, Playwright releases) | Medium | Low | Lockfile, pinned majors, contract tests per adapter |

### 16.1 Known limitations for v1

- The CLI is the only interface in v1.0.
- Windows-first; macOS and Linux run the core and web features but desktop control is Windows-only.
- No iOS, no Firefox session attach, no CAPTCHA or MFA automation.
- Test generation targets existing patterns; it does not design a framework from nothing.
- Performance and security reports summarise observations and imported tool results; they are not load or penetration testing.
- Accuracy of failure classification and assessment depends on the model; reports always show verification status so readers can judge.

## 17. Testing strategy for Sentinel itself

Sentinel is tested mostly without live models: deterministic layers get conventional tests, model-dependent behaviour is tested with recorded responses and a scripted fake model, and live-model quality is measured separately by an evaluation suite. Safety properties are tested as hard pass/fail gates.

| Layer | What is tested | How | When |
| --- | --- | --- | --- |
| Unit | Policy matrix, path guard, redaction, parsers, report builders, state machine | pytest, Hypothesis property tests for path canonicalisation and redaction | Every commit |
| Contract | Each adapter and provider client meets its interface | Shared contract test suites run against every implementation and fakes | Every commit |
| Integration | Tool pipeline end to end: validate → policy → adapter → evidence | Local fixture web app, sample framework projects, SQLite in temp dirs | Every commit |
| Agent loop | Planning, fallback, retries, resume | `FakeLLM` that replays scripted tool calls; recorded provider responses | Every commit |
| End to end | CLI task → report on the fixture app | Playwright against the fixture server on Windows CI | Every commit to main |
| Golden files | Report data sections and XLSX structure | Snapshot comparison, ignoring timestamps | Every commit |
| Interface independence | Every capability works without the CLI; no interface imports in core | Headless ports run all CLI scenarios; import-linter contracts | Every commit |
| Monitoring and recovery | Cancellation, emergency stop, orphan cleanup, resume | Fault injection: killed process, hung adapter, stop hotkey during a browser task | Every commit to main |
| Security | Canary secret never leaks; production writes denied; ZIP traversal blocked; injection text in pages cannot trigger tools | Dedicated test module, required to pass | Every commit |
| Model evaluation | Task success, finding precision, false-positive rate, cost per task by model | 30 to 50 scripted scenarios on the fixture app with seeded bugs and labelled answers | Nightly or before routing changes |
| Device and desktop | Android and Windows UI adapters | Local runs on emulator, device and VM, tagged tests | Weekly and before Phase 4/5 releases |

### 17.1 Fixtures Sentinel ships with

- A small local web app with known screens, forms, a login, an API and seeded bugs (wrong total, broken link, server error on one input, slow page).
- Sample automation projects: Java/Selenium/TestNG/POM, Cucumber, Playwright TS, pytest, and a Postman collection, each with passing and failing tests.
- A sample APK with labelled screens for Phase 4.
- Recorded provider responses for each probe and core scenario.

### 17.2 Dogfooding

Sentinel's own Phase 2 onward test runs are reported with Sentinel: CI publishes a Test Execution Report for each build. A report Sentinel cannot produce about itself is a gap in the product.

## Decisions needed before Phase 0

Answered 14 Dec 2026 except item 8. The week-one demo slice is in `docs/plan-week1.md`.

| # | Decision | Outcome |
| --- | --- | --- |
| 1 | Drop LangChain and defer LangGraph in favour of a thin own client and state machine? | **Accepted 14 Dec 2026** (ADR-002) |
| 2 | PDF via Chromium printing instead of ReportLab? | **Accepted 14 Dec 2026** (ADR-003), confirmed by print check |
| 3 | Windows 10/11 as the only fully supported OS for v1? | **Accepted 14 Dec 2026** (ADR-004) |
| 4 | Default hosted route: NVIDIA NIM Nemotron, with Groq and OpenRouter as fallbacks? | **Accepted 14 Dec 2026** (ADR-005); Ollama optional, offline only |
| 5 | Phase order: web + reporting before frameworks, Android, desktop; voice moved after v1.0? | **Accepted 14 Dec 2026** (ADR-006), plus a one-week demo slice |
| 6 | Are screenshots of staging apps allowed to go to cloud models by default? | **Accepted 14 Dec 2026**: no, opt in per project (ADR-007) |
| 7 | License for the repository (private, MIT, Apache-2.0)? | **Deferred** until after the demo; repo private, no licence (ADR-008) |
| 8 | Is the TickBoxes staging site allowed as a live test target, given company data and policies? | **Open**: confirm with supervisor; use the bundled fixture app until then |
| 9 | Terminal-first, interface-independent architecture with a CLI-only v1.0 (ADR-001) | **Approved 14 Dec 2026** |

Also accepted: ADR-009, per-app knowledge stored in project profiles (how Sentinel "learns" an application).

## Sources

- [NVIDIA NIM: Get started with Nemotron 3 Ultra](https://docs.nvidia.com/nim/large-language-models/2.0.8/day-0/get-started-nemotron-3-ultra.html)
- [NVIDIA NIM: Function (tool) calling for LLMs](https://docs.nvidia.com/nim/large-language-models/1.15.0/function-calling.html)
- [NVIDIA NIM for VLMs: Call functions (tools)](https://docs.nvidia.com/nim/vision-language-models/1.5.0/function-calling.html)
- [NVIDIA blog: Post-train Nemotron 3.5 Super VL for computer-use agents](https://developer.nvidia.com/blog/post-train-nvidia-nemotron-3-5-super-vl-for-specialized-computer-use-agents/)
- [Fish Audio: Python SDK text to speech](https://docs.fish.audio/developer-guide/sdk-guide/python/text-to-speech)

Other compatibility statements reflect general knowledge of the named libraries and are re-checked in the Phase 0 spike.
