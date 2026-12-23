"""Drop an APK into the chat: read it, set up BlueStacks, install, open, first look (ADR-027)."""

from __future__ import annotations

import json
import struct
import zipfile
from collections.abc import Sequence
from pathlib import Path

import pytest

from sentinel.adapters.android import AdbClient, AdbError, parse_devices
from sentinel.adapters.android.apk import parse_manifest, read_apk
from sentinel.adapters.android.bluestacks import (
    BlueStacks,
    BlueStacksPaths,
    adb_enabled,
    find_bluestacks,
    instances,
    with_adb_on,
)
from sentinel.llm import FakeLLM, LLMClient
from sentinel.llm.fake import call
from sentinel.policy import EnvClass
from sentinel.ports import (
    ApprovalDecision,
    ApprovalRequest,
    ProgressSink,
    RecordingProgressSink,
)
from sentinel.reporting import FindingStore
from sentinel.services import ChatService, FindingsService, QAService, ReportService, TaskService
from sentinel.services.devices import DeviceService, connect_bluestacks
from sentinel.services.investigate import InvestigateService
from sentinel.tools import ScreenTracker, Toolkit, android_tools, common_tools, finish_tool
from sentinel.workspace import Project
from sentinel.workspace.knowledge import KnowledgeStore
from sentinel.workspace.profiles import ProjectStore
from tests.android.fake_adb import FakeAdb

CONF = """bst.enable_adb_access="0"
bst.instance.Pie64.display_name="BlueStacks App Player"
bst.instance.Pie64.status.adb_port="5555"
bst.instance.Tiramisu64.adb_port="5565"
bst.instance.Tiramisu64.status.adb_port="5566"
"""


# -- a tiny Android binary XML writer, for the manifest inside test APKs ---------------
def _pool(strings: list[str], utf8: bool) -> bytes:
    body = b""
    offsets: list[int] = []
    for s in strings:
        offsets.append(len(body))
        if utf8:
            raw = s.encode()
            body += bytes([len(s), len(raw)]) + raw + b"\0"
        else:
            body += struct.pack("<H", len(s)) + s.encode("utf-16-le") + b"\0\0"
    body += b"\0" * (-len(body) % 4)
    header = 28
    start = header + 4 * len(strings)
    size = start + len(body)
    flags = 0x100 if utf8 else 0
    return (
        struct.pack("<HHIIIIII", 1, header, size, len(strings), 0, flags, start, 0)
        + struct.pack(f"<{len(strings)}I", *offsets)
        + body
    )


def _start(name: int, attrs: list[tuple[int, int, int, int]]) -> bytes:
    """attrs: (name index, raw string index or -1, data type, data)."""
    body = struct.pack("<IIHHHHHH", 0xFFFFFFFF, name, 20, 20, len(attrs), 0, 0, 0)
    for a_name, raw, dtype, data in attrs:
        body += struct.pack("<IIIHBBI", 0xFFFFFFFF, a_name, raw & 0xFFFFFFFF, 8, 0, dtype, data)
    return struct.pack("<HHIII", 0x0102, 16, 16 + len(body), 1, 0xFFFFFFFF) + body


def manifest(*, label: str | None = "Notes", utf8: bool = False) -> bytes:
    strings = ["manifest", "package", "versionName", "application", "label", "com.example.notes"]
    strings += ["2.1.0", label or ""]
    label_attr = (4, 7, 3, 7) if label else (4, -1, 1, 0x7F010001)  # text or @string/...
    chunks = _pool(strings, utf8)
    chunks += _start(0, [(1, 5, 3, 5), (2, 6, 3, 6)])
    chunks += _start(3, [label_attr])
    return struct.pack("<HHI", 3, 8, 8 + len(chunks)) + chunks


def make_apk(folder: Path, name: str = "notes-release-2.1.0.apk", **kw: object) -> Path:
    path = folder / name
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("AndroidManifest.xml", manifest(**kw))  # type: ignore[arg-type]
        z.writestr("classes.dex", b"dex")
    return path


def test_read_apk_name_package_and_version(tmp_path: Path) -> None:
    info = read_apk(make_apk(tmp_path))
    assert (info.package, info.version, info.name) == ("com.example.notes", "2.1.0", "Notes")
    utf8 = read_apk(make_apk(tmp_path, "b.apk", utf8=True))
    assert utf8.package == "com.example.notes" and utf8.label == "Notes"
    # A label that points to a resource: the name comes from the file name.
    ref = read_apk(make_apk(tmp_path, "my_shop-v2.3-release.apk", label=None))
    assert ref.label == "" and ref.name == "my shop"
    with pytest.raises(AdbError, match="APK not found"):
        read_apk(tmp_path / "missing.apk")
    (tmp_path / "bad.apk").write_bytes(b"not a zip")
    with pytest.raises(AdbError, match="not an Android app file"):
        read_apk(tmp_path / "bad.apk")
    with pytest.raises(AdbError, match="not Android binary XML"):
        parse_manifest(b"<manifest/>")
    no_pkg = tmp_path / "nopkg.apk"
    with zipfile.ZipFile(no_pkg, "w") as z:
        z.writestr("AndroidManifest.xml", struct.pack("<HHI", 3, 8, 8))
    with pytest.raises(AdbError, match="package name"):
        read_apk(no_pkg)


# -- ADB notes are not devices ----------------------------------------------------------
def test_daemon_start_lines_are_not_devices() -> None:
    out = (
        "* daemon not running; starting now at tcp:5037\n"
        "* daemon started successfully\n"
        "List of devices attached\n"
        "127.0.0.1:5555         device product:x model:BlueStacks device:x\n"
    )
    devices = parse_devices(out)
    assert [d.serial for d in devices] == ["127.0.0.1:5555"] and devices[0].emulator
    assert parse_devices("* daemon started successfully\nList of devices attached\n\n") == []


# -- BlueStacks ---------------------------------------------------------------------------
def _install(tmp_path: Path, conf: str = CONF) -> BlueStacksPaths:
    install = tmp_path / "Program Files" / "BlueStacks_nxt"
    install.mkdir(parents=True)
    (install / "HD-Player.exe").write_bytes(b"")
    data = tmp_path / "ProgramData" / "BlueStacks_nxt"
    (data / "Engine").mkdir(parents=True)
    (data / "bluestacks.conf").write_text(conf)
    return BlueStacksPaths(install=install, conf=data / "bluestacks.conf")


def test_find_bluestacks_conf_ports_and_adb_switch(tmp_path: Path) -> None:
    paths = _install(tmp_path)
    reg = {"InstallDir": str(paths.install), "DataDir": str(paths.conf.parent / "Engine")}
    assert find_bluestacks(lambda: reg, env={}) == paths
    env = {
        "ProgramFiles": str(tmp_path / "Program Files"),
        "ProgramData": str(tmp_path / "ProgramData"),
    }
    assert find_bluestacks(dict, env=env) == paths
    assert find_bluestacks(dict, env={"ProgramFiles": str(tmp_path / "x")}) is None
    assert instances(CONF) == [("Pie64", 5555), ("Tiramisu64", 5565)]
    assert not adb_enabled(CONF) and adb_enabled(with_adb_on(CONF))
    assert with_adb_on('a="1"') == 'a="1"\nbst.enable_adb_access="1"\n'
    assert with_adb_on("") == 'bst.enable_adb_access="1"\n'


class FakeWindows:
    """tasklist / taskkill / starting HD-Player.exe."""

    def __init__(self, running: bool = False) -> None:
        self.running = running
        self.calls: list[list[str]] = []

    def shell(self, cmd: Sequence[str]) -> str:
        self.calls.append(list(cmd))
        if cmd[0] == "taskkill":
            self.running = False
            return "SUCCESS"
        return '"HD-Player.exe","123"' if self.running else "INFO: No tasks are running"

    def launch(self, cmd: Sequence[str]) -> None:
        self.calls.append(list(cmd))
        self.running = True


class BlueStacksAdb(FakeAdb):
    """ADB that sees BlueStacks only after `adb connect`, while it is running."""

    def __init__(self, windows: FakeWindows, conf: Path) -> None:
        super().__init__(devices="List of devices attached\n\n")
        self.windows = windows
        self.conf = conf
        self.connected = False
        self.boot_checks = 0

    def __call__(self, cmd: Sequence[str]) -> tuple[int, bytes]:
        args = list(cmd[1:])
        if args[:1] == ["connect"]:
            self.calls.append(args)
            on = adb_enabled(self.conf.read_text()) and self.windows.running
            ok = on and args[1] == "127.0.0.1:5555"
            self.connected = self.connected or ok
            text = f"connected to {args[1]}" if ok else "cannot connect"
            return 0, text.encode()
        if args[-3:] == ["shell", "getprop", "sys.boot_completed"]:
            self.boot_checks += 1
            return 0, b"1\n" if self.boot_checks > 1 else b"\n"
        if self.connected:
            self.devices_out = "List of devices attached\n127.0.0.1:5555 device model:BS\n"
        return super().__call__(cmd)


class _Answer:
    def __init__(self, decision: ApprovalDecision) -> None:
        self.decision = decision
        self.asked: list[ApprovalRequest] = []

    def request(self, request: ApprovalRequest) -> ApprovalDecision:
        self.asked.append(request)
        return self.decision


def _bluestacks(
    tmp_path: Path, *, running: bool, conf: str = CONF
) -> tuple[BlueStacks, FakeWindows, BlueStacksAdb]:
    paths = _install(tmp_path, conf)
    windows = FakeWindows(running)
    bs = BlueStacks(paths, shell=windows.shell, launch=windows.launch)
    return bs, windows, BlueStacksAdb(windows, paths.conf)


def test_ready_turns_adb_on_after_one_yes_and_starts_bluestacks(tmp_path: Path) -> None:
    bs, windows, fake = _bluestacks(tmp_path, running=True)
    adb = AdbClient(adb="adb", run=fake)
    no = _Answer(ApprovalDecision.DENY)
    with pytest.raises(AdbError, match="turn on Android Debug Bridge"):
        DeviceService(adb, bs, wait=lambda _s: None).ready(no)
    assert "BlueStacks closes and opens again" in no.asked[0].effect
    assert windows.running and not bs.adb_on()  # nothing changed on a no

    yes = _Answer(ApprovalDecision.ALLOW)
    ready = DeviceService(adb, bs, wait=lambda _s: None).ready(yes)
    assert ready.serial == "127.0.0.1:5555"
    assert ready.notes == ["Turned on ADB in BlueStacks.", "Started BlueStacks."]
    assert bs.adb_on() and windows.running
    assert ["taskkill", "/IM", "HD-Player.exe", "/F"] in windows.calls
    assert windows.calls[-1][-2:] == ["--instance", "Pie64"]
    # Already connected: no question, nothing restarted.
    again = _Answer(ApprovalDecision.DENY)
    assert DeviceService(adb, bs).ready(again).serial == "127.0.0.1:5555" and not again.asked


def test_ready_without_bluestacks_or_when_it_never_answers(tmp_path: Path) -> None:
    empty = AdbClient(adb="adb", run=FakeAdb(devices="List of devices attached\n\n"))
    with pytest.raises(AdbError, match="No phone or emulator found"):
        DeviceService(empty).ready(_Answer(ApprovalDecision.ALLOW))
    on = CONF.replace('access="0"', 'access="1"')
    bs, windows, fake = _bluestacks(tmp_path, running=False, conf=on)
    windows.launch = lambda _cmd: None  # type: ignore[method-assign] - it never starts
    bs = BlueStacks(bs.paths, shell=windows.shell, launch=windows.launch)
    service = DeviceService(
        AdbClient(adb="adb", run=fake), bs, wait=lambda _s: None, boot_seconds=6
    )
    with pytest.raises(AdbError, match="did not answer within 6 seconds"):
        service.ready(_Answer(ApprovalDecision.ALLOW))


def test_list_and_runs_connect_to_a_running_bluestacks(tmp_path: Path) -> None:
    on = CONF.replace('access="0"', 'access="1"')
    bs, _windows, fake = _bluestacks(tmp_path, running=True, conf=on)
    service = DeviceService(AdbClient(adb="adb", run=fake), bs)
    assert [d.serial for d in service.list()] == ["127.0.0.1:5555"]
    # A run's own ADB client connects by itself when nothing is attached.
    _bs2, _w2, fake2 = _bluestacks(tmp_path / "second", running=True, conf=on)
    client = AdbClient(adb="adb", run=fake2, on_empty=connect_bluestacks(_bs2))
    assert client.device() == "127.0.0.1:5555"
    connect_bluestacks(None)(client)  # no BlueStacks: nothing happens
    assert DeviceService(AdbClient(adb="adb", run=FakeAdb())).list()


# -- the chat: drop the APK, pick the build kind, the app opens ---------------------------
def _j(**obj: object) -> str:
    return json.dumps(obj)


def _chat(
    home: Path, llm: FakeLLM, devices: DeviceService, fake: FakeAdb, *, investigate: bool = False
) -> ChatService:
    def factory(_sink: ProgressSink) -> LLMClient:
        return llm

    def tools(project: Project) -> Toolkit:
        screen = ScreenTracker()
        knowledge = KnowledgeStore(project.db)
        adb = AdbClient(adb="adb", run=fake)
        return Toolkit(
            [
                *android_tools(
                    adb, project.profile.targets, knowledge, screen, settle=lambda: None
                ),
                *common_tools(screen, knowledge, FindingStore(project.db)),
                finish_tool(),
            ]
        )

    tasks = TaskService(home, llm=factory, tools=tools)
    qa = QAService(home, tasks)
    return ChatService(
        home,
        llm=factory,
        tasks=tasks,
        qa=qa,
        investigate=InvestigateService(home, tasks, qa) if investigate else None,
        findings=FindingsService(home),
        reports=ReportService(home),
        routes=lambda: {"planner": [], "actor": ["nim:m"]},
        devices=devices,
    )


def test_drop_an_apk_pick_test_build_and_the_app_opens(tmp_path: Path) -> None:
    home = tmp_path / "home"
    apk = make_apk(tmp_path)
    bs, _windows, fake = _bluestacks(tmp_path, running=False)
    devices = DeviceService(AdbClient(adb="adb", run=fake), bs, wait=lambda _s: None)
    llm = FakeLLM(
        [
            "1. read the screen",
            call("android_screen"),
            call(
                "android_tap", element="a4", label="LOG IN", why="sign in"
            ),  # refused: the first look is read-only
            call("finish", summary="A notes app with a sign-in screen.", passed=True),
            _j(
                type="answer",
                text="Notes app.",
                options=[{"label": "Test the sign-in", "command": "/qa sign in"}],
            ),
            "1. read",
            call("android_screen"),
            call("finish", summary="Same sign-in screen.", passed=True),
            _j(type="answer", text="Again.", options=[]),
        ]
    )
    chat = _chat(home, llm, devices, fake)
    session = chat.start()
    sink = RecordingProgressSink()
    yes = _Answer(ApprovalDecision.ALLOW)

    asked = chat.turn(session, f'"{apk}"', approvals=yes, sink=sink)
    assert (
        asked.kind == "site" and "New app: Notes (com.example.notes, version 2.1.0)" in asked.text
    )
    assert asked.options[0].command == f'/site staging "{apk}"' and asked.options[0].recommended

    opened = chat.turn(session, "1 test build", approvals=yes, sink=sink)
    assert opened.project == "notes" and session.project == "notes"
    assert "Notes is installed and open on 127.0.0.1:5555" in opened.text
    assert "A notes app with a sign-in screen." in opened.text
    assert opened.options[0].command == "/qa sign in"
    assert [r.action for r in yes.asked] == ["turn on ADB in BlueStacks"]
    target = ProjectStore(home).get("notes").targets[0]
    assert (target.url, target.env, target.apk) == (
        "android://com.example.notes",
        EnvClass.STAGING,
        str(apk.resolve()),
    )
    steps = [e.message for e in sink.events if e.kind == "app.step"]
    assert steps[0] == "Looking for a phone or emulator" and "Installing and opening Notes" in steps
    assert ["install", "-r", "-g", str(apk.resolve())] in fake.calls
    assert not any(c[:3] == ["shell", "input", "tap"] for c in fake.calls)

    # The same app again (a new build): straight in, no question.
    again = chat.turn(session, f"test this {apk}", approvals=yes, sink=sink)
    assert again.kind == "answer" and again.text.startswith("This is project notes.")
    assert len(yes.asked) == 1


def test_apk_kind_in_words_and_without_android(tmp_path: Path) -> None:
    apk = make_apk(tmp_path, "shop.apk", label=None)
    llm = FakeLLM([])
    devices = DeviceService(AdbClient(adb="adb", run=FakeAdb(devices="List of devices attached\n")))
    chat = _chat(tmp_path / "h", llm, devices, FakeAdb())
    session = chat.start()
    no = _Answer(ApprovalDecision.DENY)
    chat.turn(session, str(apk), approvals=no, sink=RecordingProgressSink())
    unclear = chat.turn(session, "hmm, not sure", approvals=no, sink=RecordingProgressSink())
    assert unclear.text.startswith("Which kind of build is it?")
    failed = chat.turn(session, "it's my local build", approvals=no, sink=RecordingProgressSink())
    assert failed.kind == "error" and "No phone or emulator found" in failed.text
    assert ProjectStore(tmp_path / "h").get("shop").targets[0].env is EnvClass.LOCAL
    tasks = TaskService(tmp_path / "h2", llm=lambda _s: llm, tools=lambda _p: Toolkit([]))
    bare = ChatService(
        tmp_path / "h2",
        llm=lambda _s: llm,
        tasks=tasks,
        qa=QAService(tmp_path / "h2", tasks),
        findings=FindingsService(tmp_path / "h2"),
        reports=ReportService(tmp_path / "h2"),
    )
    s2 = bare.start()
    got = bare.turn(s2, f"/site staging {apk}", approvals=no, sink=RecordingProgressSink())
    assert got.kind == "error" and "Android is not set up" in got.text


def test_drop_an_apk_and_it_opens_then_checks_when_picked(tmp_path: Path) -> None:
    """ADR-032, ADR-045: install and open; the look-only check is one pick away."""
    home = tmp_path / "home"
    apk = make_apk(tmp_path)
    on = CONF.replace('access="0"', 'access="1"')
    bs, _windows, fake = _bluestacks(tmp_path, running=True, conf=on)
    devices = DeviceService(AdbClient(adb="adb", run=fake), bs, wait=lambda _s: None)
    llm = FakeLLM(
        [
            "1. read the screen 2. visit each screen",
            call("android_screen"),
            call(
                "android_type", element="a2", label="email", why="sign in", text="me@x.test"
            ),  # typing: refused
            call(
                "android_tap", element="a4", label="LOG IN", why="sign in"
            ),  # "LOG IN" with empty boxes changes nothing
            call("finish", summary="Only the sign-in screen; it needs a login.", passed=True),
        ]
    )
    chat = _chat(home, llm, devices, fake, investigate=True)
    session = chat.start()
    sink = RecordingProgressSink()
    yes = _Answer(ApprovalDecision.ALLOW)
    opened = chat.turn(session, f'"{apk}"', approvals=yes, sink=sink)
    assert not opened.ran and session.project == "notes" and llm.requests == []
    assert opened.text.startswith("New app: Notes. Notes is installed and open on 127.0.0.1:5555")
    got = chat.turn(session, opened.options[0].command, approvals=yes, sink=sink)
    assert got.kind == "investigate"
    # The fake app crashes after LOG IN is tapped: the investigator catches it.
    assert "It is broken. I checked 1 screen: the app crashed." in got.text
    assert "what kind of build it is" in got.text
    assert not yes.asked
    target = ProjectStore(home).get("notes").targets[0]
    assert target.env is EnvClass.STAGING and not target.kind_confirmed
    assert not any(c[:3] == ["shell", "input", "text"] for c in fake.calls)
    assert sum(c[:3] == ["shell", "input", "tap"] for c in fake.calls) == 1
    ask = chat.turn(session, "/qa sign in", approvals=yes, sink=sink)
    assert ask.kind == "site" and session.pending_site == str(apk.resolve())
    done = chat.turn(session, "a test build", approvals=yes, sink=sink)
    assert done.options[0].command == "/qa sign in"
    assert ProjectStore(home).get("notes").targets[0].kind_confirmed
