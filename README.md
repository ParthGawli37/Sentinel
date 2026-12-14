# Sentinel

A local, terminal-first QA agent. Give it a task in plain language; it drives a browser (and, later, an Android emulator), asks before risky actions, keeps evidence of everything it does and writes a report whose every finding links to that evidence.

Status: early development. See [the week-one plan](docs/plan-week1.md) and [the blueprint](docs/blueprint.md).

## Quick start (Windows, PowerShell)

Needs [uv](https://docs.astral.sh/uv/) (`winget install astral-sh.uv`). uv installs Python 3.12 for you.

```powershell
git clone https://github.com/ParthGawli37/sentinel.git
cd sentinel
uv sync
uv run sentinel doctor
```

`sentinel doctor` lists what your machine has and what each capability still needs.

## Development

```powershell
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run lint-imports
uv run pytest
uv run pre-commit install   # run all of the above before each commit
```

## Architecture in one paragraph

One process, one agent loop. Every action the model wants goes through a single tool pipeline (validate, policy check, adapter, evidence). All logic lives in core services; the CLI is a thin layer that import-linter keeps separate (ADR-001). Each application under test, such as a web app or an APK, is a project profile kept outside this repository, and Sentinel stores what it learns about each app there (ADR-009). Decisions are recorded in [docs/adr](docs/adr).
