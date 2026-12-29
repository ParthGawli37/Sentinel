# ADR-027: Drop an APK into the chat; BlueStacks set up automatically

Status: accepted (17 Dec 2026; Parth asked for "drag the APK from Downloads into the
terminal, press Enter, Sentinel detects it and opens the app", with BlueStacks set up
without manual steps, and chose to build it before reviewing A1b).

## Context

Android support (step 4) needed Android Studio, `sentinel project target ... --apk` and,
for BlueStacks, a manual `adb connect`. Parth uses BlueStacks 5. His first
`sentinel devices` also listed ADB's "* daemon started" lines as two devices.

## Decision

1. **APK in the chat.** A path ending in `.apk` (typed, pasted or dragged, quoted or not)
   is read without Android tools (`adapters/android/apk.py`: the binary
   AndroidManifest.xml gives package, versionName and a plain-text label; a label that
   is a resource falls back to the file name).
   - A known app (a target `android://<package>`) opens at once; its APK path is updated.
   - A new app gets one question, like a new site: test build (staging, recommended),
     live app (production, look only) or own local build (local). The answer creates a
     project named after the app with target `app`.
2. **Opening the app** (`DeviceService.ready` + `open_app`): find a device; with
   BlueStacks, switch ADB on after **one yes** (an approval naming the effect: BlueStacks
   closes and opens again), start BlueStacks if closed, connect to `127.0.0.1:<port>` and
   wait until Android has booted (120 s). Then install (`adb install -r -g`) and launch.
   This is the person's own request (they gave the APK), so it runs from the service, not
   as a model tool call; it is logged in `sentinel.log`.
3. **First look** is read-only (`android_screen` only; taps are refused), then the usual
   suggested options.
4. **BlueStacks** (`adapters/android/bluestacks.py`, Windows): install and data folders
   from `HKLM\SOFTWARE\BlueStacks_nxt` (`InstallDir`, `DataDir`) or the default folders;
   `HD-Adb.exe` is used when no other ADB is found; ports from
   `bst.instance.<name>.status.adb_port`; ADB from `bst.enable_adb_access`. If the
   settings file can't be written, Sentinel says where the switch is.
5. **Every ADB client** (chat, `sentinel run`, schedules) connects to a running BlueStacks
   by itself when no device is attached; `sentinel devices` does the same.
6. ADB's own `* daemon ...` lines are no longer read as devices.

## Consequences

- No Android Studio or platform-tools needed with BlueStacks.
- BlueStacks is not a real phone: apps with emulator or root checks may behave
  differently there.
- Tested with a fake ADB and fake BlueStacks files; the first real run on Parth's PC is
  the check.
