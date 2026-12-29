---
title: Mobile app checks
when: mobile, android, apk, app on phone, phone app, tablet, emulator, install, rotate, push notification
---
Do the main job first, then what only happens on a phone:
1. Install fresh, open, log in. Update over the old version: the login and data stay.
2. Permissions (camera, location, notifications): allow, refuse, then refuse for good. The app must explain, not crash.
3. Break in: go home and come back, lock the screen, take a call, rotate, open another app and return. What was typed should still be there.
4. Network: none, slow, lost in the middle of a save. There must be a clear message and no double record.
5. Back button and back swipe on each screen: goes one step back, never loses data without asking, never leaves you stuck.
6. Keyboard: does it cover the field or the button? The right keyboard for numbers and email?
7. Screen: small phone, large text setting, dark mode. Is text cut off, are buttons too small to hit?
8. Kill the app and open it: is the session still right?
9. The same data on phone and web must match.
A crash or freeze: note the screen, the last tap, the phone model and Android version, and app version. A crash on the main job is critical.
Say what was checked on an emulator only. Camera, calls, battery and real networks need a real phone.
