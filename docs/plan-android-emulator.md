# Plan: Sentinel's own Android emulator

Status: approved and built, 23 Dec 2026 (ADR-048). Step 3, the try on Parth's PC, is open.

Changed while building:
- **Size:** the download is 1.9 GB on Linux and about 2 GB on Windows, 5 GB unpacked. Sentinel
  asks for 12 GB of free disk (Google advises 16).
- **No Android CLI.** Sentinel downloads Google's files itself: it can show progress, carry on
  after a break and check each file, and no extra program is needed.
- **The chat waits during the one-time download.** Esc pauses it; asking again carries on.

## What Parth asked

"Can we give Sentinel a built-in Android emulator? I have to open my phone or BlueStacks."

Yes. Sentinel would download Google's official Android emulator once, then start it, install
the app and close it by itself.

## How it looks

The first time only:

```
you> C:\Users\...\Downloads\tickboxes.apk
     I can set up my own Android phone on this PC, so you never open BlueStacks for this.
     It is Google's emulator: a one-time download of several GB, up to 16 GB of disk.
     Google's licence: <link>. Set it up?  yes / no, use BlueStacks
you> yes
     Downloading... 42%          (you can keep chatting; if it breaks, it carries on later)
```

Every time after that:

```
you> test the app login as Tenant
     Starting my Android phone... ready. TickBoxes is installed and open.
```

- **APK:** drop it in once. Sentinel installs it, remembers the file, and installs again when
  the file changes.
- **Watch or hide:** the phone window shows by default. "Hide the emulator" runs it with no
  window. Scheduled runs are always hidden.
- **Fast start:** Google says the first start takes about a minute. Later starts load a saved
  state and are faster. App logins stay between runs.
- **Clean phone:** "start with a fresh phone" wipes only this emulator, after a yes.
- **Closing:** it closes when Sentinel closes, so it does not keep using memory.
- **Phone or BlueStacks:** "use my phone" or "use BlueStacks" switches. If the emulator cannot
  run, Sentinel says why in one line and offers BlueStacks.

## What the PC needs

| Need | How Sentinel handles it |
| --- | --- |
| 16 GB RAM (Google's advice; less works but is not smooth) | Checks first. Gives the phone less memory on a smaller PC and says so |
| 16 GB free disk (Google's advice) | Checks before downloading. Stops if there is not enough |
| Virtualisation on in the BIOS | Checks. If it is off, shows the steps, because no program can switch it on |
| "Windows Hypervisor Platform" on | If off, asks once. Windows shows its admin prompt and may need a restart |

Seen on Parth's PC (folder names only, nothing opened): Android Studio and BlueStacks are
installed, but no Android SDK was visible in the usual folder. Docker and WSL folders are also
there, so the Windows feature may already be on. RAM and free disk are not known yet.

## Ways to do it

| Way | Good | Not so good |
| --- | --- | --- |
| **A. Google's emulator, managed by Sentinel (recommended)** | Official, free, can run hidden, starts from a saved state, made for app testing | Big download; needs virtualisation |
| B. Start and hide BlueStacks automatically | Already installed; small change | Still BlueStacks: made for games, no supported hidden mode that we know of |
| C. An Android phone in the cloud | Nothing on the PC | Costs money; the APK leaves the PC |

B stays as the fallback, since Sentinel can already start BlueStacks.

## How it is built

- Everything goes in `%LOCALAPPDATA%\Sentinel\android`. Android Studio's own files are not
  touched, and "remove the emulator" frees the space.
- Installed with Google's Android CLI, which replaces the older `sdkmanager`. Usage reporting
  to Google is switched off (`--no-metrics`).
- A new adapter, `adapters/android/emulator.py`, next to `bluestacks.py`. `DeviceService` tries
  the built-in emulator first, then BlueStacks. The tap, type and screen tools do not change.
- Every part of Sentinel is tied to one chosen phone, so a run never lands on a real phone that
  happens to be plugged in.
- The setup yes goes through the usual approval, and production apps stay look-only.

## Build order

1. **Check and set up:** PC checks, one yes, download that can resume, create the phone.
2. **Start and use:** start, wait until ready, install the APK, open it, close at the end;
   show, hide, fresh phone, use my phone.
3. **Try it on Parth's PC** with the TickBoxes APK. Our test machine cannot stand in for this,
   so steps 1 and 2 are first tested with a fake emulator.

Steps 1 and 2 come as one pull request with an ADR, then stop for review.

## Risks

- **Apps built only for phone chips (ARM).** PCs use a different chip. Google documents that its
  Android 11 emulator can run such apps, with some gaps. Sentinel reads the APK first; if it is
  ARM-only it uses Android 11, otherwise a newer Android.
- **It is not a real phone.** Camera, fingerprint, calls and real push behaviour still need one,
  and an app may refuse to run on an emulator.
- **Other programs.** Google warns that some virtual machine, antivirus and anti-cheat programs
  can clash with the emulator. Sentinel will name this as a likely cause if the start fails.

## Sources

- Needs and first start: https://developer.android.com/studio/run/emulator
- Windows features and clashes: https://developer.android.com/studio/run/emulator-acceleration
- Android CLI: https://developer.android.com/tools/agents/android-cli
- Hidden start: https://developer.android.com/tools/agents/android-cli/commands/emulator_start
- sdkmanager replaced: https://developer.android.com/tools/sdkmanager
- ARM apps: https://android-developers.googleblog.com/2020/03/run-arm-apps-on-android-emulator.html
