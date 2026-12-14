# ADR-002: Own thin LLM client and state machine; no LangChain, LangGraph deferred

- Status: Accepted
- Date: 2026-12-14
- Source: docs/blueprint.md, sections 3.2, 4.7 and 12; "Decisions needed before Phase 0" item 1

**Decision.** Sentinel talks to models through its own small `LLMClient` built on the official `openai` SDK with a per-provider `base_url`. The agent loop is a hand-written state machine. LangChain is not used. LangGraph is re-evaluated at the end of Phase 2 only if branching plans become hard to manage.

**Why.** All target providers (NVIDIA NIM, Groq, OpenRouter, Ollama) expose OpenAI-compatible chat and tool-calling APIs, so a thin client covers them. Sentinel must own the tool contract so that every call passes the policy gate and writes evidence; a framework would wrap that contract and hide it.

**Consequences.**

- Retries, fallback, schema validation and usage metering are Sentinel code and are tested directly.
- LiteLLM is the fallback option if provider quirks become costly to maintain.
