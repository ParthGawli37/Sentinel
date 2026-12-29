# ADR-046: Type-ahead, and /commands only for settings

Status: Accepted (23 Dec 2026). Parth picked "Build it as planned" (docs/plan-type-ahead.md),
then wrote "/commands only for configuration and settings" and "add API key, setting them up".
Changes the on-screen list of ADR-037.

## Decision

- **A guess while typing.** Grey text shows the rest of a line; Tab or the right arrow takes
  it. **Enter sends exactly what was typed.** On an empty line the down arrow shows ideas.
- **Spelling.** A misspelled line gets "Did you mean ..." under it; Tab swaps it in. Links,
  quoted text, codes and lines with a password are left alone. When two words fit equally
  well, nothing is offered.
- **Local.** Guesses come from the jobs Sentinel knows in words and this project's records
  (pages, roles, bugs, cases, suites, earlier messages). No model is asked. Lines with a login
  are never offered again.
- **/commands are for settings**: login, logout, keys, models, browser, open, details, debug.
  Old ones still work when typed, but nothing lists them.
- **API keys** are added, changed and removed in the chat (`/keys`, "add a Groq key"). The key
  is typed hidden, saved in the OS keyring and tried once by listing the provider's models. A
  key pasted into a message is saved the same way and hidden from the model, the history and
  the screen.
- A terminal that cannot draw the guess asks "Did you mean ...?" after Enter instead.

## Limits

- Spelling is fixed from a word list for testing work plus the project's own names, not a full
  dictionary, and in English only. A rare word may go unnoticed.
- The Fish Audio key joins `/keys` when voice is built (plan-qa-brain B4).
