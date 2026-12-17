# Plan: drawer mode (nothing on the PC but keys)

Status: declined (17 Dec 2026). Parth chose to keep the normal install. Not built.

## What Parth asked

Keep nothing on the PC except keys. Take Sentinel out when he needs it, put it back
when he's done, like a drawer.

## What stays on the PC

| Stays | Size | Why |
|---|---|---|
| Keys (model keys, site logins, saved sessions) | tiny | Windows Credential Manager, as today |
| `sentinel` launcher (one .cmd file) | a few KB | something has to open the drawer |
| `uv` (one program file) | about 35 MB | downloads Python and the packages |
| Sentinel data folder (see below) | a few MB | what Sentinel learned, your cases, reports |

## What goes in the drawer (downloaded at start, removed at exit)

- Sentinel's code (from your private GitHub repo)
- Python and the packages (about 150 MB)
- The Chromium browser for tests (about 300 MB)

All of it goes into one temporary folder. When Sentinel closes (normal exit or Ctrl+C)
the folder is deleted. If the PC crashed mid-run, the next start deletes the leftovers
first.

## The data folder

Projects, learned menu maps and workflows, test cases, suites, model rankings, settings
and reports live here. Without it, Sentinel forgets each site and has to explore again
every time. Default: `Documents\Sentinel`. It can also be a OneDrive folder or a USB
drive, picked once with `sentinel drawer data FOLDER`.

## Commands

- `sentinel`: opens the drawer (download), runs, closes it on exit. Same as today otherwise.
- `sentinel drawer status`: what is on the PC now and how big.
- `sentinel drawer close`: removes everything except keys, launcher, uv and data.
- `sentinel drawer off`: back to today's normal install (fast start).

## Real limits

- **Automatic, yes. Seconds, no.** Parth wants it to stay one word (`sentinel`) with
  setup done in seconds. The drawer is fully automatic, but downloading about 450 MB
  cannot take seconds. Starts stay fast only if the downloaded parts are kept
  somewhere: on a USB drive (the USB option), or in a cache on the PC (which is what
  today's install already is).

- **Slower start.** Every start downloads about 450 MB: about 1 to 3 minutes on a good
  connection, longer on a slow one. Today's start takes seconds.
- **Internet needed at every start.**
- **24/7 runs only while the drawer is open.** `sentinel watch` and `/auto --every` stop
  when the window closes.
- **GitHub sign-in.** The repo is private, so git needs your GitHub login each time. Git's
  credential manager keeps it, and it counts as a key.

## Other option: Sentinel on a USB drive

Install everything on a USB drive instead. Plug it in, type `sentinel`, unplug when done.
Nothing on the PC but keys, and starts stay fast. Needs a USB drive with about 1 GB free.

## Build steps (after OK)

1. Launcher: download to a temp folder, run, delete on exit and on the next start.
2. Data folder setting and a one-time move of today's data there.
3. `sentinel drawer status|close|off|data`.
4. Tests (headless, fake downloads), README, ADR-022.
