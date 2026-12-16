# ADR-021: Backup models on the same key, primary tried again each message

Status: accepted (16 Dec 2026, bug report from Parth).

## Context

The planner on NIM timed out and the chat gave up ("every model route failed"), because
its chain had one model. Parth: add NIM backups; when the primary does not answer, use a
backup for now, and on the next input try the primary again.

## Decision

- A role's chain is its own models, then backups: the new `backup` role
  (`sentinel models use backup nim:ID ...`), then the other roles' models. Backups on
  the primary's provider come first, so one NIM key keeps working when one NIM model is
  down. No model IDs are written in code (ADR-005).
- A route with routes after it times out after 25 s with no retry; the last route waits
  60 s and retries once. A dead primary costs at most 25 s per message.
- The router puts a failed route last for 2 minutes, so a long task does not wait for a
  dead primary on every step. Each chat message builds a new router, so the next message
  tries the primary first again.
- The terminal shows "X did not answer, trying Y" and once "Answered by backup Y. X is
  tried first again on your next message." `sentinel models show` prints the full order
  each role tries; the start screen shows the backups.
