"""A thin ADB client: devices, apps, screen, UI tree, input and logs.

The UI tree comes from ``uiautomator dump``. Clickable, focusable or text-bearing
nodes get short IDs (``a1``, ``a2``...) and are tapped at the centre of their bounds.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from xml.etree import ElementTree

from pydantic import BaseModel, Field

from sentinel.core.errors import SentinelError

Runner = Callable[[Sequence[str]], tuple[int, bytes]]

_BOUNDS = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")
_FOCUS = re.compile(r"mCurrentFocus=Window\{[^ ]+ [^ ]+ ([\w.]+)/")
_LOG_PID = re.compile(r"^[EF]/.*?\(\s*(\d+)\)")
_CRASHED = re.compile(r"\): Process: ([\w.:]+), PID: \d+")
_DUMP_PATH = "/sdcard/sentinel_ui.xml"
KEYS = {
    "back": "KEYCODE_BACK",
    "home": "KEYCODE_HOME",
    "enter": "KEYCODE_ENTER",
    "tab": "KEYCODE_TAB",
    "delete": "KEYCODE_DEL",
    "recent": "KEYCODE_APP_SWITCH",
}


class AdbError(SentinelError):
    """ADB is missing, no device is connected, or a command failed."""


class Device(BaseModel):
    serial: str
    state: str
    model: str = ""

    @property
    def emulator(self) -> bool:
        """Android Studio emulators and emulators reached over local ADB (BlueStacks)."""
        return self.serial.startswith(("emulator-", "127.0.0.1:", "localhost:"))


class UiElement(BaseModel):
    id: str
    cls: str
    text: str = ""
    desc: str = ""
    resource_id: str = ""
    clickable: bool = False
    editable: bool = False
    bounds: tuple[int, int, int, int]

    @property
    def centre(self) -> tuple[int, int]:
        x1, y1, x2, y2 = self.bounds
        return (x1 + x2) // 2, (y1 + y2) // 2

    def describe(self) -> str:
        kind = self.cls.rsplit(".", 1)[-1]
        label = self.text or self.desc or self.resource_id.rsplit("/", 1)[-1]
        flags = ("tap" if self.clickable else "") + (" input" if self.editable else "")
        return f"{self.id}: {kind} '{label[:60]}'" + (f" [{flags.strip()}]" if flags else "")


class ScreenState(BaseModel):
    package: str
    elements: list[UiElement] = Field(default_factory=list[UiElement])
    errors: list[str] = Field(default_factory=list[str])
    crashed: bool = False

    def summary(self) -> str:
        lines = [f"Foreground app: {self.package or 'unknown'}"]
        if self.crashed:
            lines.append("APP CRASHED (FATAL EXCEPTION in logcat)")
        if self.errors:
            lines.append("Logcat errors: " + " | ".join(self.errors[:5]))
        lines.append("Elements:")
        if self.elements:
            lines.extend(f"  {e.describe()}" for e in self.elements)
        else:
            lines.append("  (none)")
        return "\n".join(lines)


def find_adb(env: Mapping[str, str] | None = None) -> str | None:
    """ADB on PATH, or under ANDROID_HOME / ANDROID_SDK_ROOT / the default SDK folder."""
    env = os.environ if env is None else env
    if found := shutil.which("adb"):
        return found
    roots = [env.get("ANDROID_HOME"), env.get("ANDROID_SDK_ROOT")]
    if local := env.get("LOCALAPPDATA"):
        roots.append(str(Path(local) / "Android" / "Sdk"))
    for root in filter(None, roots):
        for name in ("adb.exe", "adb"):
            candidate = Path(root) / "platform-tools" / name
            if candidate.exists():
                return str(candidate)
    return None


def _subprocess_runner(cmd: Sequence[str]) -> tuple[int, bytes]:
    try:
        done = subprocess.run(list(cmd), capture_output=True, timeout=60, check=False)  # noqa: S603
    except subprocess.TimeoutExpired as exc:
        raise AdbError(f"adb timed out: {' '.join(cmd[1:])}") from exc
    return done.returncode, done.stdout + done.stderr


def parse_devices(output: str) -> list[Device]:
    """Rows after "List of devices attached". ADB's own notes ("* daemon not running;
    starting now", "* daemon started successfully") are not devices."""
    lines = output.splitlines()
    heading = next((i for i, ln in enumerate(lines) if ln.startswith("List of devices")), -1)
    devices: list[Device] = []
    for line in lines[heading + 1 :]:
        parts = line.split()
        if len(parts) < 2 or line.startswith("*"):
            continue
        model = next((p.split(":", 1)[1] for p in parts[2:] if p.startswith("model:")), "")
        devices.append(Device(serial=parts[0], state=parts[1], model=model))
    return devices


def parse_ui(xml: str, limit: int = 80) -> list[UiElement]:
    start = xml.find("<?xml")
    start = start if start >= 0 else xml.find("<hierarchy")
    end = xml.rfind("</hierarchy>")
    if start < 0 or end < 0:
        raise AdbError("could not read the UI tree (uiautomator dump returned no XML)")
    root = ElementTree.fromstring(xml[start : end + len("</hierarchy>")])  # noqa: S314 - from our device
    out: list[UiElement] = []
    for node in root.iter("node"):
        a = node.attrib
        clickable = a.get("clickable") == "true" or a.get("long-clickable") == "true"
        editable = "EditText" in a.get("class", "")
        text, desc = a.get("text", "").strip(), a.get("content-desc", "").strip()
        if not (clickable or editable or text or desc) or a.get("enabled") == "false":
            continue
        m = _BOUNDS.match(a.get("bounds", ""))
        if m is None:
            continue
        x1, y1, x2, y2 = (int(g) for g in m.groups())
        if x2 <= x1 or y2 <= y1:
            continue
        out.append(
            UiElement(
                id=f"a{len(out) + 1}",
                cls=a.get("class", ""),
                text=text,
                desc=desc,
                resource_id=a.get("resource-id", ""),
                clickable=clickable,
                editable=editable,
                bounds=(x1, y1, x2, y2),
            )
        )
        if len(out) >= limit:
            break
    return out


def _crashes(lines: Sequence[str], app: str) -> set[str]:
    """Process IDs that crashed: the app's own, not another program's or a shell tool's."""
    found: set[str] = set()
    for i, line in enumerate(lines):
        if "FATAL EXCEPTION" not in line or (pid := _LOG_PID.match(line)) is None:
            continue
        after = next((ln for ln in lines[i + 1 :] if f"({pid.group(1):>5})" in ln), "")
        who = _CRASHED.search(after)
        if who is None and "): PID: " in after:
            continue  # a command such as uiautomator, which is no app
        if who is None or not app or who.group(1).split(":")[0] == app:
            found.add(pid.group(1))
    return found


def escape_input_text(text: str) -> str:
    """Escape text for ``adb shell input text``: spaces become %s, specials are quoted."""
    out: list[str] = []
    for ch in text:
        if ch == " ":
            out.append("%s")
        elif ch in "\\\"'`$&|;()<>*?~#!{}[]":
            out.append("\\" + ch)
        else:
            out.append(ch)
    return "".join(out)


class AdbClient:
    def __init__(
        self,
        *,
        adb: str | None = None,
        serial: str | None = None,
        run: Runner | None = None,
        on_empty: Callable[[AdbClient], None] | None = None,
        pick: Callable[[AdbClient], str | None] | None = None,
    ) -> None:
        self._adb = adb
        self.serial = serial
        self._run = run or _subprocess_runner
        self._pick = pick  # names the device the person chose, starting it if needed (ADR-048)
        self._on_empty = on_empty  # e.g. connect to BlueStacks when nothing is attached
        self._elements: dict[str, UiElement] = {}
        self.app = ""  # the app under test: only its crashes and errors count
        self.last_package = ""  # the app on the latest screen read

    def _exe(self) -> str:
        if self._adb is None:
            self._adb = find_adb()
        if self._adb is None:
            raise AdbError(
                "ADB not found. Install BlueStacks 5 or Android Studio (or the SDK "
                "platform-tools and add them to PATH)."
            )
        return self._adb

    def use(self, adb: str) -> None:
        """Use this ADB from now on (the one that came with Sentinel's own phone)."""
        self._adb = adb

    def _call(self, *args: str, device: bool = True) -> bytes:
        cmd = [self._exe()]
        if device:
            cmd += ["-s", self.device()]
        code, out = self._run([*cmd, *args])
        if code != 0:
            text = out.decode("utf-8", "replace").strip()
            raise AdbError(f"adb {' '.join(args)} failed: {text[:300]}")
        return out

    def _text(self, *args: str) -> str:
        return self._call(*args).decode("utf-8", "replace")

    def devices(self) -> list[Device]:
        return parse_devices(self._call("devices", "-l", device=False).decode())

    def connect(self, serial: str) -> bool:
        """``adb connect`` to a device reached over the network (BlueStacks)."""
        code, out = self._run([self._exe(), "connect", serial])
        text = out.decode("utf-8", "replace").lower()
        return code == 0 and ("connected to" in text) and "cannot" not in text

    def booted(self) -> bool:
        try:
            return self._text("shell", "getprop", "sys.boot_completed").strip() == "1"
        except AdbError:
            return False

    def device(self) -> str:
        if self.serial:
            return self.serial
        if self._pick is not None and (chosen := self._pick(self)):
            self.serial = chosen
            return chosen
        ready = [d for d in self.devices() if d.state == "device"]
        if not ready and self._on_empty is not None:
            self._on_empty(self)
            ready = [d for d in self.devices() if d.state == "device"]
        if not ready:
            raise AdbError(
                "No phone or emulator is connected. Open BlueStacks (with ADB on in its "
                "Settings > Advanced) or start an emulator in Android Studio."
            )
        self.serial = ready[0].serial
        return self.serial

    def install(self, apk: Path) -> str:
        if not apk.is_file():
            raise AdbError(f"APK not found: {apk}")
        return self._text("install", "-r", "-g", str(apk)).strip()

    def has(self, package: str) -> bool:
        """The app is installed on the device."""
        try:
            return "package:" in self._text("shell", "pm", "path", package)
        except AdbError:  # pm answers with an error code when it is not there
            return False

    def launch(self, package: str) -> None:
        self._call("shell", "monkey", "-p", package, "-c", "android.intent.category.LAUNCHER", "1")

    def stop(self, package: str) -> None:
        self._call("shell", "am", "force-stop", package)

    def foreground(self) -> str:
        m = _FOCUS.search(self._text("shell", "dumpsys", "window"))
        return m.group(1) if m else ""

    def clear_logs(self) -> None:
        self._call("logcat", "-c")

    def log_errors(self) -> tuple[list[str], bool]:
        out = self._text("logcat", "-d", "-v", "brief", "*:E")
        lines = [ln.strip() for ln in out.splitlines() if ln.startswith(("E/", "F/"))]
        crashes = _crashes(lines, self.app)
        if self.app:  # Android's own programs log errors all the time
            try:
                pids = set(self._text("shell", "pidof", self.app).split())
            except AdbError:  # not running
                pids = set[str]()
            pids |= crashes
            if pids:
                lines = [ln for ln in lines if (m := _LOG_PID.match(ln)) and m.group(1) in pids]
        crashed = bool(crashes)
        self.clear_logs()
        return lines[-20:], crashed

    def screen(self) -> ScreenState:
        self._call("shell", "uiautomator", "dump", _DUMP_PATH)
        elements = parse_ui(self._text("exec-out", "cat", _DUMP_PATH))
        self._elements = {e.id: e for e in elements}
        errors, crashed = self.log_errors()
        self.last_package = self.foreground()
        return ScreenState(
            package=self.last_package, elements=elements, errors=errors, crashed=crashed
        )

    def screenshot(self) -> bytes:
        data = self._call("exec-out", "screencap", "-p")
        if not data.startswith(b"\x89PNG"):
            raise AdbError("screencap did not return a PNG")
        return data

    def elements(self) -> list[UiElement]:
        """The elements of the latest screen read, in order."""
        return list(self._elements.values())

    def element(self, element_id: str) -> UiElement:
        try:
            return self._elements[element_id]
        except KeyError:
            raise AdbError(
                f"Unknown element '{element_id}'. Read the screen again to get fresh IDs."
            ) from None

    def tap(self, element_id: str) -> None:
        x, y = self.element(element_id).centre
        self._call("shell", "input", "tap", str(x), str(y))

    def type_text(self, element_id: str, text: str) -> None:
        self.tap(element_id)
        self._call("shell", "input", "text", escape_input_text(text))

    def key(self, name: str) -> None:
        code = KEYS.get(name.lower())
        if code is None:
            raise AdbError(f"Unknown key '{name}'. Keys: {', '.join(KEYS)}.")
        self._call("shell", "input", "keyevent", code)

    def swipe(self, direction: str) -> None:
        moves = {"up": (540, 1600, 540, 600), "down": (540, 600, 540, 1600)}
        if direction not in moves:
            raise AdbError("direction must be up or down")
        self._call("shell", "input", "swipe", *(str(v) for v in moves[direction]), "300")
