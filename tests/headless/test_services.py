from pathlib import Path

import pytest

from sentinel.core.errors import ConfigError
from sentinel.llm import FakeLLM, ModelRoute
from sentinel.policy import EnvClass
from sentinel.services import build_services


def test_projects_service(tmp_path: Path) -> None:
    s = build_services(tmp_path, {})
    s.projects.create("shop", url="https://shop.test", env=EnvClass.LOCAL)
    s.projects.add_target("shop", name="api", url="https://api.shop.test", env=EnvClass.STAGING)
    s.projects.add_target("shop", name="api", url="https://api2.shop.test", env=EnvClass.STAGING)
    p = s.projects.get("shop")
    assert [t.name for t in p.targets] == ["default", "api"]
    assert p.targets[1].url == "https://api2.shop.test"
    assert [x.name for x in s.projects.list()] == ["shop"]


def test_provider_status_routes_and_secrets(tmp_path: Path) -> None:
    s = build_services(tmp_path, {"NVIDIA_API_KEY": "nvapi-abcdefghijk"})
    status = {p.name: p.configured for p in s.providers.status()}
    assert status == {"nim": True, "groq": False, "openrouter": False, "ollama": True}
    assert s.providers.secrets() == ["nvapi-abcdefghijk"]
    assert s.providers.routes() == {"planner": [], "actor": []}
    with pytest.raises(ConfigError, match="No model is set up"):
        s.providers.router("actor")
    with pytest.raises(ConfigError, match="Unknown role"):
        s.providers.set_routes("boss", ["nim:m"])
    s.providers.set_routes("actor", ["groq:g", "nim:n"])
    router = s.providers.router("planner")  # falls back to the actor chain
    assert router is not None
    seen: list[str] = []

    def factory(route: ModelRoute) -> FakeLLM:
        seen.append(str(route))
        return FakeLLM(["hi"])

    s.providers.router("actor", factory=factory)
    assert seen == ["groq:g", "nim:n"]


def test_router_without_any_key(tmp_path: Path) -> None:
    s = build_services(tmp_path, {})
    s.providers.set_routes("actor", ["groq:g"])
    with pytest.raises(ConfigError, match="GROQ_API_KEY"):
        s.providers.router("actor")
    with pytest.raises(ConfigError, match="Set GROQ_API_KEY"):
        s.providers.list_models("groq")


def test_device_service_and_android_toolkit(tmp_path: Path) -> None:
    from sentinel.adapters.android import AdbClient
    from sentinel.services import DeviceService
    from tests.android.fake_adb import FakeAdb

    assert DeviceService(AdbClient(adb="adb", run=FakeAdb())).list()[0].serial == "emulator-5554"
    s = build_services(tmp_path, {})
    s.projects.create("mob")
    s.projects.add_target("mob", name="app", url="android://com.x", env=EnvClass.LOCAL)
    from sentinel.workspace import ProjectStore

    project = ProjectStore(tmp_path).open("mob")
    kit = s.tasks._tools(project)  # type: ignore[attr-defined]
    names = [t.name for t in kit.specs]
    assert names[0] == "android_install" and "browser_open" in names
    kit.close()
    project.close()


def test_unknown_models_are_flagged(tmp_path: Path) -> None:
    from sentinel.core.errors import ProviderError

    s = build_services(tmp_path, {})

    def lister(provider: str) -> list[str]:
        if provider == "groq":
            raise ProviderError("offline")
        return ["nvidia/real"]

    specs = ["nim:nvidia/real", "nim:nvidia/typo", "groq:anything"]
    assert s.providers.unknown_models(specs, lister=lister) == ["nim:nvidia/typo"]
    assert s.providers.unknown_models(["nim:nvidia/typo"]) == []  # no key: skipped
