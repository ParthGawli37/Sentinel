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
