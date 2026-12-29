# ADR-039: Sentinel knows its surroundings

Status: Accepted (22 Dec 2026). Slice B2b of `docs/plan-qa-brain.md`. Parth: "make it
self-aware of the surroundings, list the control features, more free and flexible".

## Decision

- `ChatService.surroundings()` lists, in plain words, what Sentinel can reach right now
  and what it cannot. It covers the project and its sites (test, live look-only, on this
  PC), the saved logins and roles, the browser (shown or hidden), the Android devices
  connected, the models it thinks with, and files. It also says what it cannot do: no
  login saved, no device, no model, other programs on the PC (not yet), changing the
  app's code (never). Finding out starts and changes nothing:
  `DeviceService.connected()` only asks ADB for ready devices.
- Asked in words ("what can you control?", "where are we", "what is set up?"), it shows
  that list. The hidden shortcut is `/around`.
- The model gets the same list in its prompt. It plans only with what is there, tries
  another way that is there when one is blocked, and says what is missing.
- Approvals for clicking, typing and changing data are unchanged. Typed steps are still
  done as typed (ADR-036). Seeing other programs on the PC belongs to desktop control
  (Phase 5) and is not built here.
