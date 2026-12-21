# PR #8: merge-check results (17 Dec 2026)

These are the three checks Parth asked for before merging PR #8. Branch `claude/project-thread-0o89jl`, base `one-command-chat`.

## 1. Action-risk bypass testing

Each case below was tested on a real Chromium page (`tests/browser/test_risk_bypass.py`) and in unit tests (`tests/unit/test_action_risk.py`).

| Case | Before | Now |
|---|---|---|
| Misleading label ("Save" with `data-action="delete-user"`) | went through | Delete permission |
| Icon-only button (trash icon class) | went through | Delete permission |
| Button relabelled to "Delete" after the model read the page | went through | judged live, Delete |
| Hidden zero-width character inside "Delete", camelCase ids | went through | Delete permission |
| Generic "Yes" in a "Delete employee?" dialog | went through | takes the dialog's risk |
| Browser `confirm('Delete this record?')` after an innocent click | auto-accepted | dismissed unless the click was allowed |
| "Delete selected" picked in an actions dropdown | went through | Delete permission |
| Login tool's submit button | not checked | checked like a click |
| Opening or GET-fetching `/users/7/delete` or `?action=remove` | went through | Delete permission |
| Ordinary clicks, Cancel, "Deleted items", "Payroll", `/checkout` page | allowed | still allowed |
| Unknown or stale element ID | refused by the adapter | unchanged |
| Element with no words, classes, icons or confirm at all | went through | **known limit (F3)**, test kept |

## 2. Remaining safety gaps, tracked

`docs/plan-review-fixes.md` section 6 lists them with acceptance criteria:

- **F1:** pressing Enter to submit a form
- **F2:** HTTP API writes

Slice 3 is marked not complete until both are done (ADR-024 status).

## 3. Provider cancellation

- **Sentinel's side, over a real socket** (`tests/unit/test_stream_stop_socket.py`, runs on Windows and Ubuntu CI): the server sees the connection end. Stopping before the first token used to wait for that token; that bug was found and fixed by shutting down the socket.
- **Real provider:** NVIDIA NIM, run on Parth's PC.

  | Check | Result |
  |---|---|
  | Full answer | 28.0 s, 1530 tokens; NIM sends usage in streams |
  | Stop mid-answer | Sentinel ended 0 ms after the stop |
  | Stop before the first token | Sentinel ended 17 ms after the stop |

- **The provider's side:** it can't be seen from the client, so it's documented per provider in ADR-023. OpenRouter lists which providers stop billing when a stream is cancelled (OpenAI, Anthropic, DeepSeek...) and which don't (Groq, Google, Mistral...). For NIM's trial credits, the credits page is the only proof.
- The run showed that thinking text was missing from the wasted-token estimate. It now counts.

## Final gates

- ruff check and format: clean
- pyright strict: 0 errors
- import-linter: 2 contracts kept
- pytest: 266 passed, 1 skipped (the Windows launcher test). Coverage is 95.8%. The browser tests ran on a real Chromium.

## Changed files (29 in total against `one-command-chat`, +1940 / -85 lines)

- **Jobs:** `services/auto.py`, `history/auto.py`, `services/chat.py`
- **Page health:** `adapters/browser/playwright_adapter.py`, `tools/browser.py`
- **Model cost:** `llm/client.py`, `llm/router.py`, `llm/stats.py`, `llm/types.py`, `services/providers.py`, `interfaces/cli/app.py`, `scripts/check_stream_cancel.py`
- **Action risk:** `policy/risk.py` (new), `tools/contract.py`, `tools/pipeline.py`, `tools/browser.py`, `tools/android.py`, `tools/builtin.py`
- **Docs:** ADR-022, ADR-023 and ADR-024 (new), ADR-018 note, `plan-review-fixes.md`, this file, CLAUDE.md status
- **Tests:** `test_auto.py`, `test_llm.py`, `test_browser_health.py`, `test_action_risk.py`, `test_stream_stop_socket.py` and `test_risk_bypass.py`
