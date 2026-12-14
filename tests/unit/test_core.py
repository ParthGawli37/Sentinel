from pathlib import Path

import pytest

from sentinel.core.ids import new_id
from sentinel.core.paths import sentinel_home
from sentinel.core.redact import MASK, Redactor
from sentinel.runtime.cancellation import CancellationToken


def test_new_id_has_prefix_and_is_unique() -> None:
    a, b = new_id("task"), new_id("task")
    assert a.startswith("task_") and a != b


def test_sentinel_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert sentinel_home({"SENTINEL_HOME": str(tmp_path)}) == tmp_path
    monkeypatch.setattr("sys.platform", "win32")
    assert sentinel_home({"LOCALAPPDATA": "C:/Users/x/AppData/Local"}).name == "Sentinel"
    monkeypatch.setattr("sys.platform", "linux")
    assert sentinel_home({}).name == "sentinel"
    monkeypatch.setenv("SENTINEL_HOME", str(tmp_path))
    assert sentinel_home() == tmp_path


def test_redactor_masks_known_values_and_key_shapes() -> None:
    r = Redactor(["hunter2-password", "abc"])
    text = (
        "pw hunter2-password key nvapi-AAAAAAAAAAAAAAAA groq gsk_BBBBBBBBBBBBBB "
        "Authorization: Bearer tok123 short abc"
    )
    out = r(text)
    assert "hunter2" not in out and "nvapi-A" not in out and "gsk_B" not in out
    assert "tok123" not in out and "Authorization: Bearer " + MASK in out
    assert "abc" in out  # values shorter than 6 chars are not treated as secrets


def test_cancellation_token() -> None:
    t = CancellationToken()
    assert not t.cancelled
    t.cancel("stop")
    assert t.cancelled and t.reason == "stop"
