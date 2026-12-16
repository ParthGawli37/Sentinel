# ADR-013: One-command launcher with self-update, and a guided chat

- Status: Accepted
- Date: 2026-12-15
- Source: `docs/plan-one-command-chat.md` (approved by Parth, with number options and auto-update on every start)

**Decision.**

- `install.bat` (run once) writes a small `sentinel.cmd` into `%LOCALAPPDATA%\Microsoft\WindowsApps`, which Windows already has on the user's PATH, so `sentinel` works in any new terminal without editing PATH.
- That command calls `scripts\sentinel.cmd`. It updates (`git pull --ff-only`, then `uv sync`) **before Python starts**, so `sentinel.exe` is never in use during the update (the "os error 32" problem). It skips the pull when the folder has local changes, keeps going on the current version when an update fails, and `--no-update` skips the whole step. `scripts/sentinel.sh` does the same on macOS and Linux.
- `sentinel` with no command shows the logo, model and key status and a short guide. It asks for a missing key (hidden prompt, saved to the keyring) and missing models (search the provider's list, pick by number), then opens the chat.
- Pasting a URL in the chat opens the project for that host, or asks which kind of site it is (staging = ask before acting, production = look only, local = act freely) and creates one named after the host. A new site gets a read-only first look: a short task whose approval port refuses everything that needs approval. Then the model suggests what to test.
- Every reply can end with 2 to 4 numbered options, recommended first (★). Model options must use an allowed slash command, or they are dropped. After runs, the options are built from records (findings, re-check, report, schedule), not by the model. Typing a number runs that option's command; typing anything else is a normal chat turn.
- `/demo` starts the built-in demo site on a background thread in the same process.

**Why.** Parth wants one terminal and one command. Updating inside Python cannot work on Windows while the exe is locked, so the launcher does it first. Number picks work in every terminal (cmd included) without a new dependency. Options keep both sides free: Sentinel says what it would do first, and the person can pick it or type their own approach.

**Consequences.**

- Picking an option is the person's explicit choice, so slash commands run without a second confirmation. Free-text proposals from the model still go through `ApprovalPort` (ADR-012).
- The launcher follows whichever branch is checked out. After the PRs merge, `git checkout main` once.
- Site URLs end up only in local project profiles (rule 9).

**Update (2026-12-15, Parth's feedback).** The options after every run (a task, a QA run
or a re-check) now come from the model looking at that result and the records
(`NEXT_PROMPT`), so they change with what was found. The fixed options are only a
fallback when the model offers none. After `/qa` writes cases, the options stay the
agreed choice from ADR-014: run all, save as Excel or Word, show steps.

## Update 2026-12-16: skills on the start screen

The start screen shows the main /commands grouped by job (Start, Learn the app, Test,
Results) so people can type a short command (a "skill") instead of a long message.
The list lives in the chat service (`SKILLS`) and every entry must also be in `/help`.
Plain sentences keep working.

## Update 2026-12-16: suggestions while typing

Typing `/` in the chat shows every skill with a one-line description; `/a` narrows it to
the ones starting with a. Tab or the arrow keys pick one. This adds `prompt-toolkit`
(CLI layer only; it works in Windows cmd and PowerShell). The suggestions come from the
same command list as `/help`. Outside a real terminal (pipes, tests) the chat falls back
to plain input.

## Update 2026-12-16: watch the browser live

`/browser show` opens a real browser window for runs so a person can watch, slowed by
250 ms per action to be easy to follow; `/browser hide` goes back to the background. The
choice is saved in `settings.json`, read at the start of every run (no restart needed)
and shown on the start screen. `--headed` on a command still forces a window for that
command only.

## Update (2026-12-16, plain words run the commands)

Parth: "this can work in natural language right without commands". Every /command can
be asked for in plain words. The chat model may answer with a `command` intent
(`{"type": "command", "command": "/suite run \"Release 1.4\" Cart"}`), which runs that
command. Only these may be run that way: /suite, /import, /runfile, /runcases, /runall,
/browser, /explore, /workflows, /auto, /export, /findings, /cases, /status, /report,
/summary, /approve. /runcases, /runall and /explore ask for one yes first; /suite run,
/runfile and /auto ask for their own. /login stays a command (the password is typed
hidden), and /verify and /reject stay commands (a person decides a finding). "Show me
the browser" / "hide the browser" are answered without the model; a file path pasted in
a message is imported (ADR-019). The reply starts with the command it ran, so people
learn the shortcut. The model sees the suites and each case's module.
