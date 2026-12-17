"""A fake `adb` that behaves like one emulator running a small login app."""
# ruff: noqa: E501 - verbatim uiautomator XML

from __future__ import annotations

from collections.abc import Sequence

PNG = b"\x89PNG\r\n\x1a\nfake"

LOGIN_XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
<node index="0" text="" class="android.widget.FrameLayout" package="com.example.notes" clickable="false" enabled="true" bounds="[0,0][1080,2340]">
<node index="0" text="Sign in" class="android.widget.TextView" package="com.example.notes" clickable="false" enabled="true" bounds="[80,200][1000,300]"/>
<node index="1" text="" resource-id="com.example.notes:id/email" class="android.widget.EditText" package="com.example.notes" clickable="true" enabled="true" bounds="[80,400][1000,520]"/>
<node index="2" text="" content-desc="Password" class="android.widget.EditText" package="com.example.notes" clickable="true" enabled="true" bounds="[80,560][1000,680]"/>
<node index="3" text="LOG IN" class="android.widget.Button" package="com.example.notes" clickable="true" enabled="true" bounds="[80,760][1000,880]"/>
<node index="4" text="Disabled" class="android.widget.Button" clickable="true" enabled="false" bounds="[0,0][10,10]"/>
<node index="5" text="Zero" class="android.widget.Button" clickable="true" enabled="true" bounds="[5,5][5,5]"/>
</node>
</hierarchy>"""

CRASH_LOG = """--------- beginning of crash
E/AndroidRuntime( 4242): FATAL EXCEPTION: main
E/AndroidRuntime( 4242): java.lang.NullPointerException: user was null
I/ActivityManager(  500): not an error
"""


class FakeAdb:
    def __init__(self, *, devices: str | None = None, crash_after_login: bool = True) -> None:
        self.calls: list[list[str]] = []
        self.devices_out = devices or (
            "List of devices attached\n"
            "emulator-5554          device product:sdk model:Pixel_7 device:emu\n"
            "R58M123ABC             unauthorized usb:1-1\n"
        )
        self.crash_after_login = crash_after_login
        self.logged_in = False

    def __call__(self, cmd: Sequence[str]) -> tuple[int, bytes]:
        args = list(cmd[1:])
        if args[:1] == ["-s"]:
            args = args[2:]
        self.calls.append(args)
        match args:
            case ["devices", "-l"]:
                return 0, self.devices_out.encode()
            case ["install", "-r", "-g", _]:
                return 0, b"Performing Streamed Install\nSuccess\n"
            case ["shell", "monkey", *_]:
                return 0, b"Events injected: 1"
            case ["shell", "uiautomator", "dump", _]:
                return 0, b"UI hierchary dumped to: /sdcard/sentinel_ui.xml"
            case ["exec-out", "cat", _]:
                return 0, LOGIN_XML.encode()
            case ["exec-out", "screencap", "-p"]:
                return 0, PNG
            case ["shell", "dumpsys", "window", "windows"]:
                return 0, b"  mCurrentFocus=Window{abc u0 com.example.notes/.LoginActivity}\n"
            case ["logcat", "-c"]:
                return 0, b""
            case ["logcat", "-d", "-v", "brief", "*:E"]:
                crashed = self.logged_in and self.crash_after_login
                return 0, (CRASH_LOG if crashed else "").encode()
            case ["shell", "input", "tap", x, y]:
                if (x, y) == ("540", "820"):
                    self.logged_in = True
                return 0, b""
            case ["shell", "input", ("text" | "keyevent"), _]:
                return 0, b""
            case ["shell", "input", "swipe", *_]:
                return 0, b""
            case ["shell", "am", "force-stop", _]:
                return 0, b""
            case _:
                return 1, f"unknown fake adb command {args}".encode()
