"""ADR-047: settings mode, the place where every setting is shown and changed."""

from __future__ import annotations

from pathlib import Path

import pytest

from sentinel.services import build_services
from sentinel.services.chat import command_hints
from sentinel.services.words import plain_command
from sentinel.workspace.keys import MemoryKeyStore
from sentinel.workspace.profiles import EnvClass, ProjectProfile, ProjectStore, Target


def _project(home: Path) -> None:
    target = Target(name="web", url="https://shop.test", env=EnvClass.STAGING)
    ProjectStore(home).create(ProjectProfile(name="shop", targets=[target]))


def test_every_setting_is_shown_with_its_value_and_never_a_secret(tmp_path: Path) -> None:
    _project(tmp_path)
    keys = MemoryKeyStore({"nim": "nvapi-first-key-0001"})
    services = build_services(tmp_path, {}, keys=keys)
    services.providers.set_routes("actor", ["nim:big-model"])
    services.chat.save_login("shop", "asha@shop.test", "s3cret-pw")
    lines = services.settings.lines("shop")
    assert [x.key for x in lines] == ["keys", "models", "login", "browser", "details", "debug"]
    shown = {x.key: x.value for x in lines}
    assert "NVIDIA NIM" in shown["keys"] and "big-model" in shown["models"]
    assert "asha@shop.test" in shown["login"]
    assert (shown["browser"], shown["details"], shown["debug"]) == ("hidden", "off", "off")
    text = str(lines)
    assert "nvapi-first" not in text and "s3cret-pw" not in text
    assert "open a site first" in {x.key: x.value for x in services.settings.lines("")}["login"]


@pytest.mark.parametrize(
    ("said", "means"),
    [
        ("1", "/keys"),
        ("2", "/models"),
        ("3", "/login"),
        ("4", "/browser"),
        ("6", "/debug"),
        ("models", "/models"),
        ("change the model", "/models"),
        ("add a groq key", "/keys groq"),
        ("show me the browser", "/browser show"),
        ("turn off technical details", "/details off"),
        ("save a login for Tenant", "/login Tenant"),
        ("/keys nim", "/keys nim"),
        ("done", "/done"),
        ("go back to the chat", "/done"),
        ("0", "/done"),
        ("/exit", "/done"),
        ("", "/settings"),
        ("test the login page", ""),  # work belongs to the chat
        ("/runall", ""),
        ("9", ""),
    ],
)
def test_a_number_or_plain_words_pick_a_setting(tmp_path: Path, said: str, means: str) -> None:
    _project(tmp_path)
    assert build_services(tmp_path, {}).settings.command("shop", said) == means


def test_a_switch_is_remembered_after_a_restart(tmp_path: Path) -> None:
    settings = build_services(tmp_path, {}).settings
    assert settings.switch("details", True) and settings.switch("browser")  # no value: the other
    assert settings.switch("debug", True) and not settings.switch("debug")
    again = {x.key: x.value for x in build_services(tmp_path, {}).settings.lines("")}
    assert (again["browser"], again["details"], again["debug"]) == ("shown live", "on", "off")


def test_one_model_is_changed_without_touching_the_others(tmp_path: Path) -> None:
    services = build_services(tmp_path, {})
    services.providers.set_routes("actor", ["nim:a"])
    services.providers.set_routes("planner", ["nim:p"])
    services.settings.use_model("chat", "groq", "quick")
    routes = services.providers.routes()
    assert routes["chat"] == ["groq:quick"]
    assert (routes["actor"], routes["planner"]) == (["nim:a"], ["nim:p"])
    services.settings.use_model("chat")  # back to the planner's model
    assert services.providers.routes()["chat"] == []


def test_only_a_real_change_asks_for_a_restart(tmp_path: Path) -> None:
    services = build_services(tmp_path, {}, keys=MemoryKeyStore({"nim": "nvapi-first-key-0001"}))
    before = services.settings.stamp("")
    assert services.settings.stamp("") == before
    services.chat.save_key("nim", "nvapi-second-key-0002")  # same provider, another key
    changed = services.settings.stamp("")
    assert changed != before
    services.settings.switch("browser", True)
    assert services.settings.stamp("") != changed


@pytest.mark.parametrize(
    ("said", "means"),
    [
        ("settings", "/settings"),
        ("change your settings", "/settings"),
        ("go to settings mode", "/settings"),
        ("open sentinel settings", "/settings"),
        ("open the settings page", ""),  # a page of the site under test
        ("open settings", ""),
    ],
)
def test_settings_in_words(said: str, means: str) -> None:
    assert plain_command(said) == means


def test_the_slash_list_starts_with_settings() -> None:
    assert command_hints()[0][0] == "/settings"
