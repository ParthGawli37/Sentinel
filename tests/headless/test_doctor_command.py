"""Headless counterpart of `sentinel doctor`: the same service, no interface."""

from sentinel.services import DoctorService


def test_doctor_service_runs_headless() -> None:
    report = DoctorService(
        which=lambda _exe: None,
        http_ok=lambda _url: False,
        has_module=lambda _name: False,
        python_version=(3, 12, 0),
    ).check()
    assert report.healthy
    assert [c.name for c in report.checks] == [
        "Python",
        "uv",
        "Node.js",
        "Java",
        "ADB",
        "Playwright",
        "Ollama",
    ]
