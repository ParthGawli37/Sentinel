# ADR-015: Saved site logins in the OS keyring

- Status: Accepted (2026-12-15, from Parth's feedback on the guided chat)
- Relates to: ADR-012, ADR-013, CLAUDE.md rule 8

## Context

Sites under test often need a test account. People will type the login into the chat
if there is no better way, which sends the password to the model and into chat history.

## Decision

- `/login` in the chat asks for the user name and a hidden password in the terminal and
  stores them in the OS keyring under `login:<project>` (`LoginStore`). `/logout` removes it.
- The agent gets one tool, `browser_login(username_element, password_element,
  submit_element?)`, that types the saved values into the page. The model only learns
  whether a login is saved; action text says "the saved password", and the password
  is added to the redaction list for every run on that project.
- The page reader never shows the value of a password box.
- A chat message that mentions a password is not stored in chat history; Sentinel warns
  and offers `/login` instead.
- Answering "what kind of site is it?" in words works. "On my PC" about a site on the
  internet means a test site (the browser runs on this PC either way); only localhost
  addresses become local sites.

## Consequences

Logins never go into profiles, prompts, evidence or reports. One login per project.

## Update 2026-12-16: seeing the saved login, and login runs that report what happened

- The project screen and any question like "is the password saved?" show the saved user
  name and say that a password is saved; the password itself is never shown.
- `/login` shows a `*` for each character of the password while it is typed, and after
  saving shows only its length.
- A password is detected in chat text by a value next to the word (`pwd - x`,
  `password: x`, `password is x`, a nearby value with digits or symbols) or by the saved
  password itself; a question about the password is answered, not refused.
- `browser_login` waits up to 15 seconds after submitting for the page to move on or show
  a message, then says which one happened. Staying on the login page means a wrong or
  expired test login, not a site bug, so no finding is recorded for it.
- The next-step suggestions are told whether a login is saved, so they no longer claim
  there is none.
