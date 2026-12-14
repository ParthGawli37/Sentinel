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

## First task

1. Put your model key in an environment variable (never in a file in this repo). In PowerShell:
   `setx NVIDIA_API_KEY "nvapi-..."` then open a new terminal. Groq (`GROQ_API_KEY`) and OpenRouter (`OPENROUTER_API_KEY`) work the same way; Ollama needs no key.
2. Pick the model chain Sentinel uses. Find an ID, then set it (later IDs are fallbacks):

   ```powershell
   uv run sentinel models list nim --contains nemotron
   uv run sentinel models use actor nim:<model-id> groq:<model-id>
   ```

   Choose a model whose card says it supports tool calling.
3. Create a project for the app you want to test, then run a task:

   ```powershell
   uv run sentinel project create demo --url https://example.com --env staging
   uv run sentinel run "Check that the home page loads and has a title" -p demo
   ```

Sentinel shows its plan, each step and the evidence it saved, and asks before anything the project's permissions don't already allow. Then:

| Command | What it does |
| --- | --- |
| `sentinel status -p demo` | Recent tasks |
| `sentinel show <task> -p demo` | Plan, steps, decisions and evidence (with SHA-256) |
| `sentinel logs <task> -p demo` | Execution log |
| `sentinel recover -p demo` | Mark tasks left running by a crash as interrupted |
| `sentinel providers` | Which provider keys are set |

Data lives in `%LOCALAPPDATA%\Sentinel` (override with `SENTINEL_HOME`), never in this repository.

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
