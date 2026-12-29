# ADR-047: Settings mode with a restart, and "login as ROLE"

Status: Accepted (23 Dec 2026). Parth: "/settings will change sentinel to setting model from chat
model to and once setting is set restart sentinel so all changes has taken effect", and "i want to
add multiple login for different roles ... when i say login as super admin or society manager by
using this words it select the save login config".

## Decision

- **`/settings` leaves the chat.** The line reads `settings>` and shows every setting with its
  value: API keys, models, test logins, browser window, technical details, log detail. A number or
  plain words pick one. Work ("test the login page") is not done there.
- **Done restarts Sentinel** when something changed: every service is built anew from the saved
  settings and keys, the start screen shows the new values, and the same chat goes on. Nothing
  changed means straight back to the chat. It restarts inside the same window and process; a new
  process would hand the Windows console over badly and add nothing, as all settings are in files
  and the keyring. It does not look for updates.
- Technical details and log detail are now saved, so they survive the restart.
- **Several logins in a row**, one per role, are added under Test logins.
- **"login as super admin"**, "use the tenant login" and "switch to society manager" pick that
  role's saved login without the model. Later work stays with that role (it shows in the prompt)
  until another role is named or a new chat starts.
- **A role with no login is never replaced by another one.** Sentinel says so, asks for the login
  there and goes on with the request.
- One message signs in as one role. Two roles in one message are sent back to be split.

## Limits

- "open settings" is left to the site under test; "settings" and "your settings" mean Sentinel's.
- Whether the site accepts a role's login is only known when it signs in.
