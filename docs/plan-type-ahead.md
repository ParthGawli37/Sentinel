# Plan: type-ahead instead of /commands

Status: approved and built, 23 Dec 2026 (ADR-046), steps 1 and 2. Changed the same day by
Parth: "/commands only for configuration and settings" and "add API key, setting them up".

## What Parth asked

"Remove the /commands and use an autofill type feature: when I type, show a temporary line
of what I may be meaning to ask, like the Eclipse code editor." The /commands were only there
for when he can't think of the words, or misspells them.

## How it looks

```
web> verify t|hem, are they real bugs         (grey: a guess, not typed yet)
web> chek the bils page as tennant|
     Did you mean: check the Bills page as Tenant        Tab = use it
```

- The grey text is a guess at the rest of the line. Tab or the right arrow takes it. Keep
  typing and it changes or goes away.
- A misspelled line gets the corrected line under it. Tab swaps it in.
- **Enter always sends exactly what was typed**, never the guess.
- With nothing typed, the down arrow lists a few things that fit right now, in words.

## Where the guesses come from

What Sentinel can do in words, and this project's own names: pages, roles, bugs (BUG-01),
test cases, suites, and earlier messages. Lines with a login are never kept or suggested.
All of it is on the PC, so it is instant, free and works offline. No model is asked.

## The /commands

They stay for configuration and settings only: logins, API keys, models, browser, project,
details, debug. Testing, bugs and results are said in words, and settings can be too ("add a
Groq key"). Passwords and keys are typed at a hidden prompt. An old /command typed from habit keeps working, but nothing shows it.

## Build order

1. Grey text and spelling, tested with real misspellings from Parth's logs.
2. Cut the "/" menu down to settings, and take the /commands off the screen and the help.
3. Later, only if wanted: a model guesses when the PC's own list has nothing. It costs tokens
   and takes about a second, so it is not in the first version.

## Not possible

An old or very plain terminal cannot draw grey text. There Sentinel falls back to "Did you
mean ...?" after Enter, before doing anything.
