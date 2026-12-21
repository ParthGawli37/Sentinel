# ADR-023: Stop unused model requests and count every token

Status: accepted (17 Dec 2026; Parth approved slice 2 of `docs/plan-review-fixes.md`).

## Context

Hedging (ADR-021) asks a backup model when the first one is slow. Once one answer was
picked, the other requests were only dropped: a request that was already streaming kept
running, and paying, until the model finished. Streamed answers (the usual path) also
recorded no token usage at all, so nobody could see what the hedging cost.

## Decision

- Every request the router starts carries a `StopSignal`. When an answer is picked (or the
  router gives up), every other request still running is stopped: its open stream is
  closed at once, which ends the request at the provider. A non-streaming client cannot be
  stopped; its answer is counted when it ends.
- Streamed requests ask for usage (`stream_options.include_usage`). A provider that refuses
  that option is asked again without it, and not asked for it again; its usage is then
  estimated from text length (about 4 characters per token) and marked estimated.
- A stopped request counts what it had cost so far (estimated: the request size plus what
  had arrived).
- Tokens are counted per model in the model stats file, exactly once per request: as used
  when its answer is picked, as wasted when it was stopped, finished after the race, or was
  a weaker answer held in reserve and then not used.
- `sentinel models rank` and `/models` show each model's tokens, and how many tokens were
  wasted on how many unused answers.

## Sentinel stopping vs the provider stopping

These are two different things:

- **Sentinel's side (built and tested):** on stop, Sentinel shuts down the request's
  socket and closes the stream. This also wakes a thread that is still waiting for the
  first token: closing the response alone did not, and the test with a real socket caught
  that. The server sees the connection end within milliseconds
  (`tests/unit/test_stream_stop_socket.py`). Sentinel then stops counting tokens for that
  request, apart from its estimate of what was used so far.
- **The provider's side (depends on the provider):** whether generation and billing stop
  when the connection ends is up to the provider. OpenRouter's documentation lists which
  upstream providers stop processing and billing when a stream is cancelled (for
  example OpenAI, Anthropic, DeepSeek and Together) and which keep generating and bill the
  whole answer (for example Groq, Google and Mistral). NVIDIA's forum says remote API
  calls count against trial credits. If that is per call, a stopped request still uses
  its credit, and what stopping saves there is time and rate limit. The check script and
  the credits page will confirm it.
- `scripts/check_stream_cancel.py` checks Sentinel's side against a real provider with the
  person's own key. The provider's side can only be confirmed from the provider's usage
  or credits page.

## Checked against a real provider (17 Dec 2026)

Parth ran `scripts/check_stream_cancel.py` on his PC against NVIDIA NIM
(`nemotron-3-ultra-550b-a55b`):

| Check | Result |
|---|---|
| Full answer | 28.0 s, first token after 2.8 s, 1530 output tokens; NIM sends usage in streams |
| Stop mid-answer | Sentinel ended 0 ms after the stop, 4.1 s in (instead of 28 s) |
| Stop before the first token | Sentinel ended 17 ms after the stop |

What this proves: Sentinel stops reading and closes the connection at once, in both cases,
on Windows and against the real provider. What it does not prove: that NIM then stopped
generating, or what it charged. That is only visible on NIM's credits page.

The run also showed that a thinking model's early chunks are thinking text, not answer
text, so the wasted estimate read ~0 output tokens. Thinking text (`reasoning_content` /
`reasoning`) now counts in the estimate, because it is paid for too.

## Not done

- Money: no prices are stored (no hardcoded model data, CLAUDE.md rule 7). Tokens are the
  cost measure; a price per model can be added to settings later.
- The skills exam is still 7 questions; it is one of two signals (real-run usability is
  the other). Growing it is left for a later slice.
