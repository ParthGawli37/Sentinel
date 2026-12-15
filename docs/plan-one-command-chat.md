# Plan: one command, one terminal, guided chat

Status: **approved and built** (15 Dec 2026). Parth agreed to number options and auto-update on every start. Decision: ADR-013. Builds on `sentinel chat` (ADR-012, PR #6).

## What Parth asked for

Open a terminal, type one command. Sentinel updates itself, checks its setup, shows a big SENTINEL logo and a short guide, then opens a chat like a local LLM. Paste a URL: Sentinel reads the site, plans an approach and offers options, with its own recommendation first. Pick one with a key press, or type your own approach and Sentinel plans that instead. Both sides keep their freedom.

## How it will look

```text
C:\> sentinel

  ███████ ███████ ███    ██ ████████ ██ ███    ██ ███████ ██
  ██      ██      ████   ██    ██    ██ ████   ██ ██      ██
  ███████ █████   ██ ██  ██    ██    ██ ██ ██  ██ █████   ██
       ██ ██      ██  ██ ██    ██    ██ ██  ██ ██ ██      ██
  ███████ ███████ ██   ████    ██    ██ ██   ████ ███████ ███████
  v0.x · updated · models: planner nemotron-3-ultra, actor nemotron-3.5-super · key: nim ✔

  Paste a URL to start, or pick a project: 1) demo-site  2) saucedemo
  /help commands · /projects · /models · /exit

you › https://www.saucedemo.com
sentinel › New site. Is it 1) a test/staging site (recommended)  2) live production (look only)  3) on my PC
you › 1
sentinel › (opens the site, reads it) It's a shop with a login page that lists test users.
  What should I do first?
  1) ★ Full QA pass of login, cart and checkout (writes cases, you approve, runs them)
  2) Quick smoke test: log in, open every page, record errors
  3) Compare the test users (problem_user, error_user) for bugs
  4) Something else: type it
you › 1
...
sentinel › 5 of 7 passed, 2 failed (both re-checked: reproduced). Next?
  1) ★ Show the 2 bugs   2) Open the report   3) Run this every night   4) Something else
```

## Parts

1. **One command, from anywhere.** A one-time `install.bat` puts a `sentinel` command on PATH. Each time it starts it:
   - updates itself (`git pull`, then `uv sync`) when the folder has no local changes. A clear message shows if an update fails, and it carries on with the current version. `--no-update` skips this.
   - Running from the repo folder with `uv run sentinel` keeps working as before.
2. **Start screen.** Big logo, version, model and key status, known projects and a short command guide.
3. **Setup check on start.** If anything is missing, Sentinel asks right there:
   - no model key: hidden prompt that saves it to the keyring;
   - no models chosen: suggests a planner and an actor from your provider's list;
   - no browser: points to `doctor`.
4. **URL to project.** Paste a URL: Sentinel opens the existing project for that site, or creates one after asking which kind of site it is (test, live, local). The type decides the safety rules.
5. **Read, then suggest.** For a new site Sentinel does a short read-only look first: it opens the page and notes forms, links and test hints. Then it answers with 2 to 4 options, its recommendation first (★). Every answer after that also ends with "what next" options.
6. **Your choice or your own way.** Press a number to pick. Or type your own approach: Sentinel turns it into a plan, shows the plan with options (run / change / cancel) and runs only after you say so. Free questions still get normal answers.
7. **Built-in demo site:** `/demo` starts it in the background in the same terminal. No second window.

## Rules kept

- Options are suggestions only. Nothing runs without your pick or your yes (the `ApprovalPort`).
- The first look is read-only, even on a test site.
- Live (production) sites stay look-only unless you grant more (rule 8).
- Site URLs go only into your local project profiles, never into the code (rule 9).
- Still one agent loop and terminal-only (rules 1 and 10). The chat logic stays in `ChatService`; the terminal only draws it (rule 2).

## Size and order

About 1 day: launcher and auto-update → start screen and setup check → URL to project plus first look → options in every reply → `/demo` → tests, README, ADR-013 (launcher and self-update), gates, PR.

## Not included

Arrow-key menus (numbers work everywhere, including cmd; arrow keys need a new library), voice, a web UI, TickBoxes (still waiting on supervisor approval).

## As built (differences from the plan above)

- `install.bat` puts the command in `%LOCALAPPDATA%\Microsoft\WindowsApps` (already on PATH), so PATH is not edited.
- The setup check covers the key and the models. A missing browser is still reported by `sentinel doctor`, not at start.
- After a run, the "what next" options come from records (findings, re-check, report, schedule), not from the model. Answers and first suggestions use model options, limited to allowed commands.
- `/schedule MIN TEXT` adds a recurring task; it runs while `sentinel watch` is running.
