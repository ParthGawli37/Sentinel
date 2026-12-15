from collections.abc import Sequence

from sentinel.services import CheckStatus, DoctorService
from sentinel.services.doctor import _first_line, _has_module, _http_ok, _run, _which


def _service(
    *,
    found: dict[str, str] | None = None,
    outputs: dict[str, str | None] | None = None,
    ollama: bool = False,
    playwright: bool = False,
    python: tuple[int, int, int] = (3, 12, 8),
) -> DoctorService:
    found = found or {}
    outputs = outputs or {}

    def run(cmd: Sequence[str]) -> str | None:
        return outputs.get(cmd[0])

    return DoctorService(
        which=found.get,
        run=run,
        http_ok=lambda _url: ollama,
        has_module=lambda _name: playwright,
        python_version=python,
    )


def _by_name(svc: DoctorService) -> dict[str, CheckStatus]:
    return {c.name: c.status for c in svc.check().checks}


def test_all_present_is_healthy() -> None:
    svc = _service(
        found={"uv": "/bin/uv", "node": "/bin/node", "java": "/bin/java", "adb": "/bin/adb"},
        outputs={
            "/bin/uv": "uv 0.5.0",
            "/bin/node": "v22.1.0",
            "/bin/java": 'openjdk version "17"\nmore',
            "/bin/adb": "Android Debug Bridge version 1.0.41",
        },
        ollama=True,
        playwright=True,
    )
    report = svc.check()
    assert report.healthy
    assert all(c.status is CheckStatus.OK for c in report.checks)
    java = next(c for c in report.checks if c.name == "Java")
    assert java.detail == 'openjdk version "17"'


def test_missing_optional_tools_do_not_make_it_unhealthy() -> None:
    svc = _service()
    report = svc.check()
    assert report.healthy
    statuses = _by_name(svc)
    assert statuses["ADB"] is CheckStatus.MISSING
    assert statuses["Playwright"] is CheckStatus.MISSING
    assert statuses["Ollama"] is CheckStatus.WARN


def test_old_python_is_unhealthy() -> None:
    report = _service(python=(3, 11, 9)).check()
    assert not report.healthy
    py = report.checks[0]
    assert py.status is CheckStatus.MISSING
    assert "need 3.12+" in py.detail


def test_tool_found_without_version_is_a_warning() -> None:
    statuses = _by_name(_service(found={"adb": "/bin/adb"}, outputs={"/bin/adb": None}))
    assert statuses["ADB"] is CheckStatus.WARN


def test_default_probes_behave_on_a_real_machine() -> None:
    assert _run(["definitely-not-a-real-command-xyz"]) is None
    assert _http_ok("http://127.0.0.1:9/") is False
    assert _has_module("pydantic") is True
    assert _first_line("a\nb") == "a"
    assert _first_line("Picked up JAVA_TOOL_OPTIONS: x\nopenjdk 17") == "openjdk 17"
    assert _first_line("Picked up X") == "Picked up X"
    assert DoctorService().check().checks[0].name == "Python"
    assert _which("definitely-not-a-real-command-xyz") is None
    _which("adb")  # searches the SDK folders too; result depends on the machine
