# Sentinel

![Sentinel: a green robot face with red eyes beside the thin SENTINEL lettering](docs/brand/sentinel-banner.png)

A local, terminal-first QA agent. Give it a task in plain language; it drives a browser (and, later, an Android emulator), asks before risky actions, keeps evidence of everything it does and writes a report whose every finding links to that evidence.

Status: early development. See [the week-one plan](docs/plan-week1.md) and [the blueprint](docs/blueprint.md).

![A Sentinel task report: verdict, charts, run timeline and findings with screenshots](docs/images/report.png)

## Quick start (Windows)

Needs [uv](https://docs.astral.sh/uv/) (`winget install astral-sh.uv`). uv installs Python 3.12 for you.

```bat
git clone https://github.com/ParthGawli37/sentinel.git
cd sentinel
uv sync
uv run sentinel doctor
```

Then make `sentinel` a command you can run from any terminal (once):

```bat
install.bat
```

Now open a new terminal and type **`sentinel`**. It updates itself, checks your key and models (and asks for anything missing), shows the start screen and opens the chat. Paste a site URL (Sentinel opens it and waits for you), say what you want in your own words, or say "yes" to the next step it offers. `sentinel --no-update` skips the update.

Without the installer, run it from this folder with `uv run sentinel`. Later, to get the newest version by hand: `git pull` then `uv sync`. Close any window still running `sentinel` (for example `demo-site` or `watch`) first; otherwise `uv sync` fails with "os error 32" because `sentinel.exe` is in use.

## Try it on the built-in demo site (Windows cmd)

Sentinel ships a tiny practice shop with bugs planted on purpose (a missing page, a broken search, a login message that says "undefined", a broken image). It uses Microsoft Edge, which every Windows PC has, so there is nothing else to install.

1. Save your NIM key once. It goes into Windows Credential Manager, not a file. You paste it at a hidden prompt:

   ```bat
   uv run sentinel keys set nim
   uv run sentinel keys list
   ```

   (A `NVIDIA_API_KEY` environment variable also works; the keyring is checked first.)

2. Let Sentinel pick the models for that key (the `sentinel` start screen does this by itself):

   ```bat
   uv run sentinel models auto
   ```

3. Start the demo site in this window and leave it running:

   ```bat
   uv run sentinel demo-site
   ```

4. In a **second** cmd window (`cd sentinel` first), run a task. Add `--headed` to watch the browser:

   ```bat
   uv run sentinel run "Explore the demo site: open every page in the header, try the product search and log in with a wrong password. Record every bug you find." -p demo-site --headed
   ```

5. Open the HTML report path printed at the end. Then review what it found:

   ```bat
   uv run sentinel findings list -p demo-site
   uv run sentinel findings verify <finding-id> -p demo-site
   uv run sentinel report <task-id> -p demo-site --pdf
   uv run sentinel knowledge show -p demo-site
   ```

Run the same task again and Sentinel starts with what it learned (pages it has seen, notes it saved). After a few runs, see the trend across all of them:

```bat
uv run sentinel summary -p demo-site
```

![The project summary: findings per run, outcomes, and which issues are new, still open or not seen](docs/images/summary.png)

## Try it on a public practice site

Sentinel can drive forms, dropdowns, checkboxes, alerts and prompts, hover menus, double-click, drag and drop, sliders, file upload and Shadow DOM. A public automation-practice page is a good place to see that. The site's address lives only in your local project, never in this repository.

```bat
uv run sentinel project create practice --url https://testautomationpractice.blogspot.com/ --env local
mkdir "%LOCALAPPDATA%\Sentinel\projects\practice\uploads"
echo hello> "%LOCALAPPDATA%\Sentinel\projects\practice\uploads\hello.txt"
uv run sentinel run "Fill the form with test data, pick a country, try all three alert buttons, hover Point Me, double-click Copy Text, upload hello.txt and check the Shadow DOM section. Record anything that does not work." -p practice --headed --allow write
uv run sentinel report TASK-ID -p practice --pdf
```

`--env local` lets clicks and typing run without asking each time. Uploads are a write, so they need `--allow write`, and only files in the project's `uploads` folder can be chosen.

`sentinel doctor` lists what your machine has and what each capability still needs.

## Test an Android app (emulator)

Sentinel drives Android through ADB. No Appium is needed.

**Easiest: drag the APK into Sentinel.** Type `sentinel`, drag the `.apk` file from Downloads into the window and press Enter. Sentinel reads the app's name and package from the file, asks once what kind of build it is (test build, live app or your own local build), then finds a phone or emulator, installs the app, opens it and takes a read-only first look. You get the usual numbered options.

- **Sentinel's own phone** (Windows, recommended): the first time, Sentinel offers to set up Google's Android emulator for itself. One yes, about 2 GB to download, 12 GB of free disk; 16 GB of memory is advised and virtualisation must be on. After that it starts the phone, installs the app and closes the phone by itself. Say "hide the emulator", "show the emulator", "start with a fresh phone", "remove the emulator", "use my phone" or "use BlueStacks" (ADR-048).
- **BlueStacks 5** is set up for you: Sentinel uses the ADB that comes with BlueStacks, asks once to turn on ADB in BlueStacks' settings (BlueStacks restarts), starts BlueStacks when it is closed and connects to it every time. If the settings file can't be changed, turn on ADB yourself in BlueStacks: Settings > Advanced > Android Debug Bridge.
- **Android Studio emulator**: start a virtual device in Device Manager before you drop the APK. Sentinel finds ADB in `%LOCALAPPDATA%\Android\Sdk\platform-tools`.
- **A phone**: plug it in with USB debugging on.

`sentinel devices` lists what Sentinel can see (it connects to a running BlueStacks first).

Without the chat:

```bat
uv run sentinel project create notes-app
uv run sentinel project target -p notes-app app android://com.example.notes --apk C:\path\to\app.apk --env local
uv run sentinel run "Install and open the app, sign up with a test account, then log out and log in again. Record any crash or error." -p notes-app
```

Sentinel installs the APK, launches the app, reads each screen (elements are `a1`, `a2`...), taps and types, watches logcat for errors and crashes, and records findings with screenshots. If more than one device is connected, set `ANDROID_SERIAL` to the one to use. A project can have both web and Android targets.

## Run unattended (24/7)

Schedule tasks, then leave `sentinel watch` running. Each run is headless: anything that would need your approval is **denied**, so grant what a schedule may do with `--allow`. Every run writes its normal report and refreshes the project summary (`reports\summary\index.html`), and a schedule pauses itself after 3 failed runs in a row (for example an expired key or a site that's down).

```bat
uv run sentinel schedule add "Open every page in the header and record any errors" -p demo-site --every 60
uv run sentinel schedule add "Log in and out with the test account" -p notes-app --every 120 --allow execute
uv run sentinel schedule list
uv run sentinel watch
```

`sentinel watch` first marks tasks a crash left running as interrupted, then checks for due schedules every 30 seconds. Ctrl+C stops it after the current step. Use `schedule pause`, `resume` and `remove` to manage schedules.

To start it automatically when you log in to Windows (adjust the folder):

```bat
schtasks /Create /SC ONLOGON /TN "Sentinel watch" /TR "cmd /c cd /d C:\path\to\sentinel && uv run sentinel watch"
```

## Chat with Sentinel

Type `sentinel` (or `uv run sentinel chat -p demo-site` for one project). Talk to it in plain words (ask "what can you do?" for examples). While you type, grey text guesses the rest (Tab takes it) and a misspelled line gets "Did you mean ..." under it; Enter always sends exactly what you typed. The bar at the bottom shows the project, the kind of site, the role and the open bugs. The down arrow on an empty line shows a few ideas. /commands are only for settings (type `/`: `/settings`, `/login`, `/logout`, `/keys`, `/models`, `/browser`, `/open`, `/details`, `/debug`); everything else is asked for in words. `/settings` leaves the chat and shows every setting; say "done" and Sentinel restarts with the changes and returns to your chat. "Login as Super Admin" signs in with the login saved for that role and stays with it until you name another. "Add a Groq key" or `/keys` sets up an API key, typed hidden. Paste a URL (or drop an .apk) and Sentinel sets it up and tests nothing until you say so. Pick "check on my own" and it finds out whether it works: it opens it, walks every page or screen look-only, looks for code, UI and mechanism defects, re-checks what it found and gives a verdict (works / works with problems / broken) with a report. It asks what kind of site it is (test, live or on your PC) only before doing more than look. "Is it working now?" checks again. For a site with several roles, save one login per role with `/login ROLE` (e.g. `/login Tenant`) or in words ("save a login for Society Manager", "use the same login for Admin as Super Admin"): Sentinel then checks the site as each role and shows who can open what. Everything it learns goes into a site guide (`reports/guide/site-guide.html`: what each part is, why it is there, how to use it, whom it is for), and you can ask it "how do I…?" or "who can…?". Sentinel also keeps a locator map of every element it uses (test id, id, role + label, text, CSS, XPath): re-checks find elements by it, a step whose element changed is repaired and reported as "healed", and `reports/guide/locators.xlsx` lists the weak locators to ask developers for test ids. Paste a message on what to test (for example from WhatsApp: "pls check bill generation for A-101 as society manager"): Sentinel writes it as a test and offers 1) do it for me, 2) show me (you watch the browser), 3) guide me (you click, it tells you each next step and checks the page), 4) change the steps. Type steps in order ("open 3, login, select Smoke Society, then search Demo") and Sentinel does exactly those steps, in that order, after one yes. Type `/demo` to start the built-in practice site in the same terminal.

Ask questions in plain words ("what failed last time?", "why did step 3 fail?") and Sentinel answers from its stored runs, findings and test cases. Ask it to do something ("check the login page", "write test cases for search") and it shows what it will run and waits for your yes. Type `/help` for quick commands such as `/status`, `/findings`, `/verify BUG-01`, `/report`, `/summary`, `/cases`, `/approve all`, `/qa AREA` and `/exit`. To learn a whole app, type `/explore`: Sentinel first reads the whole menu into an ordered map, then goes through it top to bottom (each module's sub-menus right after it), ticks each item off, writes each module's workflow to `reports/workflows.md` as it goes, picks up at the first item not ticked (`/explore remap` reads the menu again, `/explore restart` starts over), and then offers positive and negative test cases per module. Site needs a login? Type `/login`: the password is typed hidden, kept in your OS keyring and only ever typed into the site's login form (never sent to the model). `/logout` removes it. To lock your approved cases for a release, type `/suite save "Release 1.4"`: the suite keeps its own copy in a fixed order (module in menu order, then scenario, then case). `/suite run "Release 1.4"` runs it all, `/suite run "Release 1.4" Cart` one module, `/suite run "Release 1.4" TC-07` one case; `/suite` shows each suite's last result and `/suite export NAME excel|word` saves it with results. Closing and opening Sentinel goes on with the same chat; "new chat" starts a fresh one. Esc or "stop" stops the current run; Ctrl+C is free for copying ("exit" closes Sentinel).

## QA workflow: test cases, runs, re-checks

Sentinel works like a tester: look around, write test cases, run them, check failures again, report.

```bat
uv run sentinel qa design "login and search" -p demo-site
uv run sentinel cases list -p demo-site
uv run sentinel cases show TC-01 -p demo-site
uv run sentinel cases approve all -p demo-site
uv run sentinel qa run -p demo-site
```

Or all at once, with one approval prompt after the cases are written: `uv run sentinel qa full "login and search" -p demo-site` (`--auto` skips the prompt).

- In the chat, `/qa AREA` plans the scenarios and writes the cases, then offers: run them all (one yes for the whole run), save them as Excel, or save them as a Word document. On test and local sites, a run you started clicks and types without asking per step; live (production) sites stay look-only. When a prompt does appear, answer `a` to allow the same kind of action on that site for the rest of the session.
- Each failed case is **re-checked without the model**: Sentinel repeats the same clicks and typing and looks for the same error. If it shows again the finding becomes **verified**; if not, the case is marked *not reproduced* (likely flaky).
- The QA report (`reports\qa_...\index.html`) shows pass rate, results by priority, and the cases by module and page (each page in its own table, as in the terminal, on one Excel sheet per module and in the Word file) with links to each run, plus `PROJECT-test-run.xlsx`, a professional workbook (cover, summary, modules, scenarios, cases, defects). Every case has a picture of its last screen, large for the ones that did not pass; the workbook and the Word file show those too.
- The start screen lists the main /commands ("skills") by job: Start, Learn the app, Test, Results. Type one instead of a long message; plain sentences still work. `/help` lists every command. While typing, `/` shows every skill and `/a` the ones starting with a.
- Watch it work: `/browser show` opens a browser window you can follow live; `/browser hide` runs it in the background again. Sentinel remembers the choice.
- **Test plan from conversation** (ADR-052): talk about the release, what matters and who approves. Sentinel notes it in one line ("Noted: ..."). "write the test plan" asks at most three missing questions, then saves a Word file in the project's `reports` folder. What nobody said is marked "To be confirmed"; numbers come only from the test records. "what have you noted?", "forget note 2", "change the scope to only Bills" (writes a new version). The layout is `test-plan.docx` in the templates folder.
- **Steer it while it works** (ADR-061): type during a run ("pick the other society first", "skip that", "why did you do that?") and Sentinel reads it before its next step. Esc or "stop" stops it at once (on Linux and macOS: Ctrl+C), even while a model is slow. "continue" goes on with that work, also with a correction, also after closing the window. "yes, but use the QA society" is a yes with that change. If it lacks something only you know, it asks and goes on with your answer.
- **Plan first** (ADR-058): for a bigger job ("test the Bills module properly", "how would you test this?") Sentinel proposes a short plan and what it leaves out. Question it or change it in your own words, then say "go": that is the one yes. It does the parts one after another and ends with a short report. After Esc, or a restart, "continue the plan" does what is left. Small jobs and typed steps are still done at once.
- **Reads long things for you** (ADR-059): give a path and a question: `C:\logs\app.log why did the save fail?`, `read C:\docs\spec.docx, what is unclear?`, or a whole folder of code. It reads in parts, answers with line numbers and says what it did not read. Works for logs, text, Word, JSON/HAR and code files, not PDF or pictures. The text goes to your model provider; saved passwords, keys and tokens are masked first.
- **QA know-how** (ADR-057): Sentinel has 27 short written methods ("playbooks"): what to test first, exploratory testing, test design, roles, test cases, bug reports, retest and regression, smoke, forms, flows and totals, API calls, mobile, usability, requirements, narrowing a bug down, status and go/no-go, automation, explaining simply; and around testing: reading, writing, reviewing and debugging code, git, Windows commands, SQL, messages to the team, deciding. It picks the one that fits your words, at no model cost. Try "what should I test first?" with the list of changes, or "write a bug report: Save does nothing at 100". Teach it your own way: write it in a short `.md` file and say `C:\QA\payments.md is a playbook`. Your files are in `%LOCALAPPDATA%\Sentinel\playbooks`; one with the same name as a built-in one replaces it.
- **Feature recommendations** (ADR-053): "what features should we add or improve? compare with NAME". Sentinel lists up to six ideas (REC-01 ...) from what it learned of the app, the web and the talk. "drop 3", "for 2, only the owner should do it", "show REC-02", then "write the document" saves a Word file with what, why, where, how and how to test. They are never counted as bugs, and an idea without evidence is not shown. Explore the app first: it only judges what it has seen.
- Your own test cases: drag your Excel, CSV or Word file into the window (or `/import`). Headings can have any names, the heading row can be anywhere, and step-by-step workflow sheets (one step per row) work too; if nothing fits, the model reads the headings. Sentinel reads them in your order, reviews them like a senior QA (weak steps, results that cannot fail, duplicates, missing negative cases), then asks once: run with its fixes or as written. Pass/Fail goes into a copy of your file.
- Hands-off: `/auto login, PIM, leave` (or `sentinel auto "login, PIM, leave" -p PROJECT`) learns, designs, runs and saves each feature after one yes, retries trouble on its own and moves on if a stage stays blocked. Esc stops it; `/auto resume` continues. Add `--every 60` to rerun the cases every hour and see only what changed.
- `/export excel` or `/export word` (or asking in words) saves `reports\PROJECT-test-cases.xlsx` or `.docx`. Both are filled into saved templates in `%LOCALAPPDATA%\Sentinel\templates`: restyle those once (logo, colours, wording) and only the data changes after that.
- `sentinel cases edit TC-02 --priority low`, `cases retire`, `cases export`, `qa report`, and `qa recheck BUG-01` (re-check any finding).

## Your own app

1. Save your model key in the OS keyring: `uv run sentinel keys set nim` (also `groq`, `openrouter`; Ollama needs no key). Environment variables (`NVIDIA_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`) work too. Never put a key in a file in this repo.
2. There is no model to set. At launch Sentinel looks up what your keys offer, tests the promising models in the background and gives each kind of work the one that fits: a fast one for quick replies, a powerful one for plans, documents and hard questions, an able and quick one for the steps of a run. `/models` shows which. To look and test again right now: `uv run sentinel models auto`. To choose one yourself: `/settings`, or

   ```bat
   uv run sentinel models list nim --contains nemotron
   uv run sentinel models use actor nim:<model-id> groq:<model-id>
   ```

   Switching models is quiet: if a model has not started answering within its usual time, Sentinel also asks a backup and uses the first good answer, preferring models of equal or better skill; a model that is down is skipped and rejoins by itself when it answers again. Add backups in one go with `sentinel models use backup nim:ID1 nim:ID2` (or `--add`), Sentinel ranks models itself: `sentinel models test` gives each one a short skills test (new models take it in the background at start), real runs adjust the score, and `sentinel models rank` shows tier, score and speed. `sentinel models tier nim:ID N` overrides a tier by hand; `N = 0` goes back to the measured one.
3. Create a project for the app you want to test, then run a task:

   ```bat
   uv run sentinel project create demo --url https://example.com --env staging
   uv run sentinel run "Check that the home page loads and has a title" -p demo
   ```

Sentinel shows its plan, each step and the evidence it saved, and asks before anything the project's permissions don't already allow (on a `staging` target, clicking and typing ask each time; add `--allow execute` to approve them for the whole task). Then:

| Command | What it does |
| --- | --- |
| `sentinel status -p demo` | Recent tasks |
| `sentinel show <task> -p demo` | Plan, steps, decisions and evidence (with SHA-256) |
| `sentinel logs <task> -p demo` | Execution log of one run (also as a readable `<task>.log` in the project's `logs` folder) |
| `sentinel logs` | Sentinel's own log, `sentinel.log` (in chat: `/logs`, `/logs open`, `/debug on`) |
| `sentinel recover -p demo` | Mark tasks left running by a crash as interrupted |
| `sentinel report <task> -p demo --pdf` | Rebuild the HTML report, plus a PDF |
| `sentinel findings list/verify/reject` | Review findings; only a person marks them verified |
| `sentinel knowledge show/note/forget -p demo` | What Sentinel remembers about the app |
| `sentinel automation connect FOLDER / suites / run SUITE / results -p demo` | Run your own Maven + TestNG framework with the saved logins, 0 tokens (chat: "run my automation smoke tests") |
| `sentinel summary -p demo` | One report across all runs: trend, new / open / not-seen issues |
| `sentinel keys set/list/remove` | Provider keys in Windows Credential Manager |
| `sentinel providers` | Which provider keys are set, and from where |

Data lives in `%LOCALAPPDATA%\Sentinel` (override with `SENTINEL_HOME`), never in this repository.

## Development

```powershell
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run lint-imports
uv run pytest
uv run pre-commit install   # run all of the above before each commit
```

## Architecture in one paragraph

One process, one agent loop. Every action the model wants goes through a single tool pipeline (validate, policy check, adapter, evidence). All logic lives in core services; the CLI is a thin layer that import-linter keeps separate (ADR-001). Each application under test, such as a web app or an APK, is a project profile kept outside this repository, and Sentinel stores what it learns about each app there (ADR-009). Decisions are recorded in [docs/adr](docs/adr).
