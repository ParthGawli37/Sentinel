# Sentinel

Universal, locally run, terminal-first AI agent for computer use, QA automation, analytics and evidence-backed QA reporting. Not built for any one company or app: applications under test (TickBoxes included) are project profiles kept outside this repo.

## Status

- Building the one-week demo slice (`docs/plan-week1.md`, ADR-006). Days 1 and 2 merged; day 3 (browser, findings, reports, demo site), step 4 (Android through ADB), step 5 (scheduled unattended runs) and days 4 and 5 (more browser actions, keyring, project summary) in review. Terminal chat and the QA workflow (`docs/plan-chat-and-qa-workflow.md`) built on branch qa-chat, in review. One-command launcher and guided chat (`docs/plan-one-command-chat.md`) on branch one-command-chat, in review.
- Repeated tests without tokens (`docs/plan-automation-framework.md`): step 1, running the person's own Selenium framework (ADR-051), in review. Steps 2 to 4 need Parth's go.
- Stage A consolidation (`docs/plan-stage-a.md`, from `docs/assessment-guardian-architecture.md`) approved 17 Dec 2026: A0 merge the stack, A1 logs and start-up recovery (ADR-025), then A1b-A5.
- Accepted: ADR-001 to ADR-028, ADR-030, ADR-032 to ADR-053, ADR-055. Proposed: ADR-054, ADR-056, ADR-057, ADR-058, ADR-059, ADR-060, ADR-061, ADR-062, ADR-063 (029 and 031 are kept for Stage A3 and A5). Decision 8 (TickBoxes staging as a live target) is still open: use the fixture app until Parth confirms.
- Do not start a new step or phase until Parth explicitly approves it.

## Source of truth

- `docs/blueprint.md`: full plan (PRD, architecture, modules, providers, computer use, frameworks, filesystem, reporting, security, repo layout, roadmap, acceptance criteria, risks, testing).
- `docs/adr/`: accepted decisions. Add a new ADR for every significant decision; never silently contradict one.
- If code and blueprint disagree, stop and ask; then update whichever is wrong.

## Non-negotiable architecture rules

1. Modular monolith, one process, one agent loop. No microservices, no multi-agent setup.
2. Business logic lives only in core services (`src/sentinel/services/` and the packages behind them). CLI commands parse args, call one service, render the result. Nothing else.
3. Core packages never import `sentinel.interfaces`, `typer`, `rich` or `click`. Human interaction goes through ports (`ApprovalPort`, `InputPort`, `ProgressSink`).
4. Every model-initiated action goes through `tools.invoke()`: validate → policy → adapter → evidence + audit. Adapters are never called directly by the orchestrator.
5. Every finding cites evidence IDs and carries a verification status. Only a human or a deterministic re-check can mark a finding Verified.
6. Reports are rendered from stored records, never from model prose; narrative numbers must match data. Documents written from the talk (test plan, ADR-052) may have model wording, but only sentences that rest on kept notes or records.
7. AI providers are replaceable: OpenAI-compatible client per provider (NIM/Nemotron default, Groq, OpenRouter, Ollama). No hardcoded model IDs. No LangChain.
8. Production targets default to read-only. Write/Modify/Delete/Execute need explicit grants. Secrets live in the OS keyring and never appear in logs, prompts, evidence or reports.
9. Application-specific config lives in project profiles outside the repo. No company URLs, accounts or data in code, tests or fixtures.
10. v1.0 is CLI-only. Do not build the web UI or IDE integrations before v1.0. Exception (Parth, 22 Dec 2026): optional voice through Fish Audio (plan-qa-brain B4), built only after he checks how the text chat talks.

## Stack

Windows 10/11 first. Python 3.12, uv, Typer + Rich, Pydantic v2, SQLAlchemy 2 + Alembic on SQLite, openai SDK + httpx2 (the SDK's own HTTP stack), Playwright (primary web), Selenium (existing frameworks only), ADB + Appium (Phase 4), pywinauto (Phase 5), Jinja2 + Chromium print for HTML/PDF, openpyxl, keyring, tree-sitter, sqlglot. See blueprint section 12 before adding any dependency.

## Quality gates (every change)

- `ruff check` and `ruff format --check` clean
- `pyright` strict on core packages, zero errors
- `lint-imports` (import-linter) contracts pass, including interface-independence contracts
- `pytest` passes; core coverage ≥ 80%
- New CLI command ⇒ matching headless service test in `tests/headless/`
- Model calls in tests use recorded responses or `FakeLLM`; no live calls in the default test run

## How Parth works

- Incremental: one phase (or one agreed slice) at a time. Show the plan for the slice, get approval, build, run all gates, then stop for review.
- Report at each review: what was built, gate results, deviations from the blueprint, open questions.
- Specific, corrective feedback is expected; treat it as a change to the plan and update the docs.
- Once Parth says to continue through remaining steps, keep going and stop only for genuine blockers.
- Project reports and plans are delivered as `.md` files in `docs/`.

## Roadmap pointer

Phase 0 Foundations and spikes → 1 Agent core and services → 2 Web testing + reporting MVP (v0.1) → 3 Framework integration → 4 Android and data → 5 Desktop control → 6 Hardening (v1.0, CLI only). Post-v1: local web UI, voice, IDE integrations. Acceptance criteria: blueprint section 15.
