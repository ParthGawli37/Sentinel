# ADR-005: Model providers and routing defaults

- Status: Accepted
- Date: 2026-12-14
- Source: docs/blueprint.md, section 4; "Decisions needed before Phase 0" item 4

**Decision.**

| Provider | Role in Sentinel |
| --- | --- |
| NVIDIA NIM (hosted, Nemotron models) | Default for every role |
| Groq | First fallback; preferred for the fast `actor` role when NIM is slow or rate-limited |
| OpenRouter | Second fallback; broad model choice including vision models |
| Ollama (local) | Optional. Used only for offline work or projects marked `data_locality: local-only`. Never the default, because local models are slow without a strong GPU |

Sentinel asks for a role (`planner`, `actor`, `coder`, `vision`, `writer`), not a model. Each role maps to an ordered chain of provider/model pairs in config. Model IDs are never hardcoded in source.

**Why.** The owner has a NIM key today and can add Groq and OpenRouter keys quickly. Hosted models keep the agent loop fast on a laptop; Ollama keeps an offline path open.

**Consequences.**

- Keys live in the OS keyring (environment variables accepted for CI).
- A provider that is not configured is simply skipped in a chain.
- Fallback never moves from a local model to a cloud model on a `local-only` project.
