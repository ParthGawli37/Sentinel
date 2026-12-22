# ADR-037: Plain words only; /commands are hidden shortcuts

Status: Accepted (22 Dec 2026). Slice B1 of `docs/plan-qa-brain.md`. Parth: "I am OK if
you remove the commands entirely". The commands are hidden rather than deleted (the
recommended option in the plan), and that is easy to change.

## Decision

- No /command on screen. The start screen and the chat start drop the skills box and the
  "type /" tip. The greeting says: paste a URL or say what to do, a number picks a
  suggestion, ask "what can you do?". Replies, errors and hints say what to type in
  words ("say \"save a login for Tenant\""), and plain-words jobs no longer echo the
  command they ran.
- `services/words.py` (`plain_command`) maps short requests to the job, before the model
  and without it. Examples: "what bugs did you find" means findings, "how did the last
  run go" means status, "fd_... is real" verifies a finding, "run TC-02 and TC-05" runs
  those cases, "open saucedemo" opens that project (only when the name is a saved
  project), and "show me the logs" opens the log. The chat calls it first in each turn;
  the terminal calls it first too, for the jobs only the terminal does (logs, debug,
  technical view, hidden login prompt).
- Anything else goes to the model, which may now also pick open, projects, demo,
  verify, reject, recheck, suggest and models. The prompt tells it never to tell the
  person to type a /command.
- "help" or "what can you do?" answers with examples in words. With no project it also
  offers the start options. "help all" lists every shortcut, hidden ones too.
- Update (Parth, 22 Dec): a short list of /commands stays on screen, for setup and
  quick actions only. That list is /login, /logout, /models, /browser, /open, /status,
  /logs, /debug, /help and /exit (Esc stops a run). The start screen shows it, typing /
  suggests only these, and "help commands" lists them. Each still has a plain-words way
  in. Every other job (testing, exploring, cases, reports) is asked for in words.
- Logins in words, as before (ADR-033): "save a login for Tenant" opens the same hidden
  password prompt. The password never enters the chat.
- The /commands still work when typed, and typing / still lists them. The numbered
  options and the tests run through them.
