# ADR-063: Ctrl+C is for copying

Status: Proposed (28 Dec 2026). Changes the stop keys of ADR-061.

## Why

Parth, 28 Dec: "we need to change the sentinel ctrl+C key it get in the way of copy". A Windows terminal copies with Ctrl+C only while text is selected. A moment too late, or pressed twice, it stopped the run or closed the chat.

## Decision

- At a Windows keyboard Ctrl+C never stops, answers or closes anything in Sentinel. The programs it starts do not get it either.
- **Esc** or "stop" stops a run. **"exit"** closes the chat. At a question Esc means no, or leaves it.
- On the typing line a short note says so when Ctrl+C is pressed; what was typed stays.
- On Linux and macOS Ctrl+C still stops a run, because Esc is not read during a run there and those terminals copy with other keys.
- `sentinel watch` and `sentinel demo` have no typing line and still end with Ctrl+C.

## Consequences

- If Sentinel hangs, Ctrl+C twice no longer ends it: close the window. The chat goes on at the next start.
