# ADR-048: Sentinel's own Android phone

Status: accepted (23 Dec 2026; Parth: "can we give Sentinel a built-in Android emulator, I
have to open my phone or BlueStacks", then approved docs/plan-android-emulator.md).

## Context

With ADR-027 an APK opens in BlueStacks or on a connected phone, so one of them has to be there.
BlueStacks is made for games and has no supported way to run hidden that we know of.

## Decision

1. **Google's Android emulator, managed by Sentinel** (`adapters/android/emulator.py`), in
   `<home>/android`. Android Studio's SDK and phones are not touched. Windows only for now.
2. **One yes to set it up.** The question names the download size, the disk it uses and Google's
   licence. Checked first: virtualisation (BIOS), 12 GB free disk, memory. If Windows Hypervisor
   Platform is off there is a second question, because it needs admin rights and maybe a restart.
   A no is remembered; "use the built-in phone" brings it back.
3. **Downloaded straight from Google** (`dl.google.com`, the newest stable packages in Google's own
   lists, checksums checked), not with the Android CLI: progress, carry-on after a break, and no
   other program to install. The emulator starts with `-no-metrics`.
4. **Android 14**, whose image runs x86_64 and 64-bit ARM apps. An APK with only 32-bit
   libraries gets **Android 11**, whose image also runs those (read from the images' `build.prop`).
5. **One chosen device** (`phone` in settings.json: built-in, phone or bluestacks). Every run is
   pinned to it, so a real phone that is plugged in is never used by surprise. If the built-in
   phone cannot start, BlueStacks is used for that session and the reason is said.
6. **Life of the phone:** started by a run or a dropped APK, found again by its name, closed when
   the Sentinel that opened it closes (it saves its state, so logins stay). Hidden in
   `sentinel watch`; otherwise "show / hide the emulator" decides.
7. The project's APK is installed again on this phone when the file changed. It happens inside
   the `android_launch` tool, so policy, evidence and audit are as before.
8. Wiping or removing the phone needs a yes (delete).
9. **No tap without intent** (Parth, 23 Dec: "it shouldn't randomly tap"). On any Android
   device, `android_tap` and `android_type` need the element's name and the reason. Without them
   the call is refused before policy; if the name is not what that ID is now, nothing is touched
   (IDs change with every screen, so a second tap from an old screen could hit something else).
   The reason is shown, asked with and kept in the step's record. A look-only check never taps a
   control that has no name. Replays aim by the saved locators, as before.

## Consequences

- About 2 GB to download and 5 GB on disk at first, plus the phone's own data.
- Camera, fingerprint, calls and real push behaviour still need a real phone, and an app may
  refuse to run on an emulator.
- Checked for real on Linux without hardware acceleration: download, unpack, first start, the
  state saved on closing, and a second start. There the emulator refused its own saved state and
  started in full instead, so the quick start is not proven yet.
- That real Android 14 also showed two faults of our own, fixed here: the app in front was not
  recognised (`dumpsys window windows` no longer says it), and a crash or error of any other
  program on the phone counted as the app's.
- The Windows parts (PC checks, the Windows feature, the window, the quick start) are tested with
  fakes only; the first run on Parth's PC is the check.
