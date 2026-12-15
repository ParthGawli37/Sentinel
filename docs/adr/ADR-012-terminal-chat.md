# ADR-012: Terminal chat sessions with confirmed JSON intents

- Status: Accepted
- Date: 2026-12-15
- Source: `docs/plan-chat-and-qa-workflow.md` Part A; Parth chose "Terminal chat (sentinel chat)"

**Decision.** `sentinel chat -p X` is a terminal prompt loop over a core `ChatService` (ADR-001: no web UI before v1.0).

- Each turn is stored in `chat_messages` under a session ID; `--resume` continues the last session.
- A free-text turn makes one model call **without tools**. The system prompt holds only stored records: targets, recent runs, findings, test cases, the latest QA run, the latest run's steps, and app knowledge. The model answers with one JSON object: `answer`, `task` (an instruction), `qa` (an area) or `recheck` (a finding ID). Plain text or bad JSON is treated as an answer.
- `task`, `qa` and `recheck` never run directly: the person confirms through `ApprovalPort`, then the existing `TaskService` / `QAService` do the work in the single agent loop. Every tool call still goes through `tools.invoke()` and policy.
- Slash commands (`/status`, `/findings`, `/verify`, `/reject`, `/report`, `/summary`, `/cases`, `/approve`, `/run`, `/qa`, `/recheck`, `/models`, `/help`, `/exit`) call services without the model.
- The chat uses the planner model route (falls back to the actor chain).

**Why.** Keeping actions out of the chat call means chat adds no new way to touch the app: policy, approvals, evidence and audit stay where they are. JSON intents are easy to test with `FakeLLM` and work with models whose tool calling is weak.

**Consequences.**

- Chat answers are model prose and can be wrong; they are not reports, and numbers in reports still come only from records (rule 6). The prompt tells the model to say "I don't know" when the records do not cover a question.
- Context is capped (last 8 runs, 15 findings, 20 cases, 15 steps, 20 messages) to keep prompts small.
- A later web or IDE chat can reuse `ChatService` unchanged.
