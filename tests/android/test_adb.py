from collections.abc import Sequence
from pathlib import Path

import pytest
from pydantic import ValidationError

from sentinel.adapters.android import AdbClient, AdbError, find_adb, parse_devices, parse_ui
from sentinel.adapters.android.adb import _subprocess_runner, escape_input_text
from sentinel.policy import EnvClass
from sentinel.runtime.cancellation import CancellationToken
from sentinel.tools import ScreenTracker, android_tools
from sentinel.tools.contract import ToolContext
from sentinel.workspace.knowledge import KnowledgeStore
from sentinel.workspace.profiles import ProjectProfile, ProjectStore, Target
from tests.android.fake_adb import LOGIN_XML, PNG, FakeAdb


def _client(fake: FakeAdb | None = None) -> tuple[AdbClient, FakeAdb]:
    fake = fake or FakeAdb()
    return AdbClient(adb="adb", run=fake), fake


def test_parse_devices_and_pick_first_ready() -> None:
    devices = parse_devices(FakeAdb().devices_out)
    assert [(d.serial, d.state, d.model) for d in devices] == [
        ("emulator-5554", "device", "Pixel_7"),
        ("R58M123ABC", "unauthorized", ""),
    ]
    assert devices[0].emulator and not devices[1].emulator
    client, _ = _client()
    assert client.device() == "emulator-5554"


def test_no_device_and_no_adb(monkeypatch: pytest.MonkeyPatch) -> None:
    client, _ = _client(FakeAdb(devices="List of devices attached\n\n"))
    with pytest.raises(AdbError, match="No phone or emulator"):
        client.screen()
    monkeypatch.setattr("shutil.which", lambda _n: None)
    for var in ("ANDROID_HOME", "ANDROID_SDK_ROOT", "LOCALAPPDATA"):
        monkeypatch.delenv(var, raising=False)  # CI runners ship an Android SDK
    with pytest.raises(AdbError, match="ADB not found"):
        AdbClient(run=FakeAdb()).devices()


def test_find_adb_in_sdk_folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("shutil.which", lambda _n: None)
    assert find_adb({}) is None
    tools = tmp_path / "platform-tools"
    tools.mkdir()
    (tools / "adb.exe").write_bytes(b"")
    assert find_adb({"ANDROID_HOME": str(tmp_path)}) == str(tools / "adb.exe")
    local = tmp_path / "local"
    (local / "Android" / "Sdk" / "platform-tools").mkdir(parents=True)
    (local / "Android" / "Sdk" / "platform-tools" / "adb").write_bytes(b"")
    assert find_adb({"LOCALAPPDATA": str(local)}).endswith("adb")  # type: ignore[union-attr]
    monkeypatch.setattr("shutil.which", lambda _n: "/usr/bin/adb")
    assert find_adb({}) == "/usr/bin/adb"


def test_parse_ui_keeps_useful_enabled_nodes() -> None:
    els = parse_ui("noise before " + LOGIN_XML + " noise after")
    assert [e.id for e in els] == ["a1", "a2", "a3", "a4"]
    assert els[0].describe() == "a1: TextView 'Sign in'"
    assert els[1].editable and "email" in els[1].describe()
    assert els[2].describe().endswith("[tap input]")
    assert els[3].centre == (540, 820)
    with pytest.raises(AdbError, match="no XML"):
        parse_ui("ERROR: null root node")


def test_screen_tap_type_keys_and_crash_detection() -> None:
    client, fake = _client()
    s = client.screen()
    assert s.package == "com.example.notes" and not s.crashed
    assert "a4: Button 'LOG IN' [tap]" in s.summary()
    client.type_text("a2", 'qa user\'s "pw"')
    assert ["shell", "input", "text", 'qa%suser\\\'s%s\\"pw\\"'] in fake.calls
    client.tap("a4")
    s = client.screen()
    assert s.crashed and "APP CRASHED" in s.summary() and s.errors
    client.key("back")
    client.swipe("up")
    with pytest.raises(AdbError, match="Unknown key"):
        client.key("volume")
    with pytest.raises(AdbError, match="up or down"):
        client.swipe("left")
    with pytest.raises(AdbError, match="Unknown element"):
        client.tap("a99")
    assert client.screenshot() == PNG


def test_install_launch_stop_and_errors(tmp_path: Path) -> None:
    client, fake = _client()
    apk = tmp_path / "app.apk"
    apk.write_bytes(b"PK")
    assert client.install(apk).endswith("Success")
    with pytest.raises(AdbError, match="APK not found"):
        client.install(tmp_path / "missing.apk")
    client.launch("com.example.notes")
    client.stop("com.example.notes")
    assert any(c[:2] == ["shell", "monkey"] for c in fake.calls)
    bad = AdbClient(adb="adb", serial="x", run=lambda _c: (1, b"device offline"))
    with pytest.raises(AdbError, match="device offline"):
        bad.foreground()
    png_bad = AdbClient(adb="adb", serial="x", run=lambda _c: (0, b"not png"))
    with pytest.raises(AdbError, match="PNG"):
        png_bad.screenshot()


def test_empty_screen_and_unknown_focus() -> None:
    xml = "<?xml version='1.0'?><hierarchy rotation='0'></hierarchy>"

    def run(cmd: object) -> tuple[int, bytes]:
        args = list(cmd)[3:]  # type: ignore[call-overload]
        if args[:2] == ["exec-out", "cat"]:
            return 0, xml.encode()
        return 0, b""

    s = AdbClient(adb="adb", serial="x", run=run).screen()
    assert s.package == "" and "(none)" in s.summary() and "unknown" in s.summary()


def test_escape_and_real_runner() -> None:
    assert escape_input_text("a b&c") == "a%sb\\&c"
    code, out = _subprocess_runner(["python3", "-c", "print('hi')"])
    assert code == 0 and b"hi" in out


def test_only_the_apps_own_crashes_and_errors_count() -> None:
    """Seen on a real Android 14: Google's services and uiautomator fail by themselves."""
    log = (
        "E/AndroidRuntime( 1983): FATAL EXCEPTION: main\n"
        "E/AndroidRuntime( 1983): PID: 1983\n"
        "E/AndroidRuntime( 2987): FATAL EXCEPTION: main\n"
        "E/AndroidRuntime( 2987): Process: com.google.android.gms, PID: 2987\n"
        "E/Notes   (  321): could not save\n"
    )
    mine = "E/AndroidRuntime(  321): FATAL EXCEPTION: main\n"
    mine += "E/AndroidRuntime(  321): Process: com.example.notes:sync, PID: 321\n"
    now = {"log": log}

    def run(cmd: Sequence[str]) -> tuple[int, bytes]:
        if "pidof" in cmd:
            return 0, b"321\n"
        return 0, now["log"].encode() if "-d" in cmd else b""

    adb = AdbClient(adb="adb", serial="x", run=run)
    adb.app = "com.example.notes"
    assert adb.log_errors() == (["E/Notes   (  321): could not save"], False)
    now["log"] = log + mine
    errors, crashed = adb.log_errors()
    assert crashed and len(errors) == 3
    adb.app = ""  # not known: any app counts, a shell command never does
    now["log"] = log
    assert adb.log_errors()[1]
    now["log"] = log[: log.index("E/AndroidRuntime( 2987)")]
    assert not adb.log_errors()[1]


def test_a_tap_needs_a_reason_and_the_element_it_names(tmp_path: Path) -> None:
    adb, fake = _client()
    store = ProjectStore(tmp_path)
    store.create(ProjectProfile(name="notes"))
    project = store.open("notes")
    target = Target(name="app", url="android://com.example.notes", env=EnvClass.LOCAL)
    specs = android_tools(
        adb, [target], KnowledgeStore(project.db), ScreenTracker(), settle=lambda: None
    )
    tap = next(s for s in specs if s.name == "android_tap")
    assert {"element", "label", "why"} <= set(tap.input_model.model_json_schema()["required"])
    for bad in ({}, {"label": "LOG IN"}, {"why": "sign in"}, {"label": " ", "why": "x"}):
        with pytest.raises(ValidationError, match="why the task needs this"):
            tap.input_model.model_validate({"element": "a4", **bad})
    tap.input_model.model_validate({"element": "a4", "at": {"element": {"text": "LOG IN"}}})

    adb.screen()
    ctx = ToolContext(task_id="t", cancel=CancellationToken())

    def go(name: str) -> None:
        args = {"element": "a4", "label": name, "why": "step 2: sign in, the home screen opens"}
        tap.handler(tap.input_model.model_validate(args), ctx)

    with pytest.raises(AdbError, match="a4 is now 'log in', not 'Bills'"):
        go("Bills")  # the ID is from an older screen
    assert not any(c[:3] == ["shell", "input", "tap"] for c in fake.calls)
    said = tap.input_model.model_validate({"element": "a4", "label": "LOG IN", "why": "sign in"})
    assert tap.describe is not None and tap.describe(said) == ('Tap "LOG IN"', "Why: sign in")
    go("log in")
    assert any(c[:3] == ["shell", "input", "tap"] for c in fake.calls)
    project.close()
