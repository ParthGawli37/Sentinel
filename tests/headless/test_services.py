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


def test_provider_status_routes_and_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = build_services(tmp_path, {"NVIDIA_API_KEY": "nvapi-abcdefghijk"})
    offers_nothing: list[str] = []  # no live call to look for models (ADR-054)
    monkeypatch.setattr(s.providers, "list_models", lambda _name: offers_nothing)  # pyright: ignore[reportUnknownLambdaType, reportUnknownArgumentType]
    status = {p.name: p.configured for p in s.providers.status()}
    assert status == {"nim": True, "groq": False, "openrouter": False, "ollama": True}
    assert s.providers.secrets() == ["nvapi-abcdefghijk"]
    assert s.providers.routes() == {"planner": [], "actor": [], "backup": [], "chat": []}
    with pytest.raises(ConfigError, match="No model is set up"):
        s.providers.router("actor")
    with pytest.raises(ConfigError, match="Unknown role"):
        s.providers.set_routes("boss", ["nim:m"])
    s.providers.set_routes("actor", ["groq:g", "nim:n"])
    router = s.providers.router("planner")  # falls back to the actor chain
    assert router is not None
    seen: list[str] = []

    def factory(route: ModelRoute, _last: bool) -> FakeLLM:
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


def test_keyring_comes_before_environment(tmp_path: Path) -> None:
    from sentinel.workspace.keys import MemoryKeyStore

    store = MemoryKeyStore({"groq": "gsk-from-keyring"})
    s = build_services(
        tmp_path, {"NVIDIA_API_KEY": "nvapi-env", "GROQ_API_KEY": "gsk-env"}, keys=store
    )
    by_name = {p.name: p for p in s.providers.status()}
    assert by_name["groq"].key_source == "keyring" and by_name["nim"].key_source == "environment"
    assert by_name["ollama"].key_source == "not needed" and by_name["openrouter"].key_source == ""
    assert "gsk-from-keyring" in s.providers.secrets() and "gsk-env" not in s.providers.secrets()
    s.providers.set_key("openrouter", "  sk-or-1  ")
    assert store.values["openrouter"] == "sk-or-1"
    with pytest.raises(ConfigError, match="empty"):
        s.providers.set_key("nim", "   ")
    assert s.providers.remove_key("groq") and "gsk-env" in s.providers.secrets()


def test_keyring_store_without_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    import keyring
    from keyring.backends.fail import Keyring as FailKeyring

    from sentinel.workspace.keys import KeyringStore

    monkeypatch.setattr(keyring, "get_keyring", lambda: FailKeyring())
    keyring.set_keyring(FailKeyring())
    store = KeyringStore()
    assert store.get("nim") is None and store.delete("nim") is False


def test_models_tiers_rank_speed_and_adding_backups(tmp_path: Path) -> None:
    from sentinel.services.providers import ProviderService

    providers = ProviderService(tmp_path, {"NVIDIA_API_KEY": "k"})
    providers.set_routes("planner", ["nim:ultra"])
    providers.set_routes("actor", ["nim:vision"])
    providers.set_routes("backup", ["nim:fast"])
    assert providers.set_routes("backup", ["nim:nano", "nim:fast"], add=True) == [
        "nim:fast", "nim:nano",
    ]  # fmt: skip
    # Without tiers: in the order given.
    assert providers.chain("planner") == ["nim:ultra", "nim:fast", "nim:nano", "nim:vision"]
    providers.set_tier("nim:ultra", 1)
    providers.set_tier("nim:vision", 1)
    providers.set_tier("nim:fast", 3)
    providers.set_tier("nim:nano", 2)
    # Equal or better first, then the weaker ones by tier.
    assert providers.chain("planner") == ["nim:ultra", "nim:vision", "nim:nano", "nim:fast"]
    for seconds in (1.0, 1.2, 1.1, 0.9, 1.3, 1.0):
        providers.health.stats.record("nim:ultra", seconds)
    providers.health.stats.fail("nim:ultra")
    ranked = providers.rank()
    assert [m.route for m in ranked][:2] == ["nim:ultra", "nim:vision"]
    top = ranked[0]
    assert top.roles == ["planner"] and top.samples == 6 and top.p50 == 1.1
    assert round(top.fail_rate, 2) == 0.14
    assert providers.health.stats.wait_for("nim:ultra", 4.0) == 2.0  # 1.3 x 1.5, floor 2
    assert providers.health.stats.wait_for("nim:nano", 4.0) == 4.0  # no timings yet
    # Timings are kept for the next start.
    again = ProviderService(tmp_path, {"NVIDIA_API_KEY": "k"})
    assert again.health.stats.speed("nim:ultra").ok == 6
    providers.set_tier("nim:nano", 0)
    assert all(m.tier is None for m in providers.rank() if m.route == "nim:nano")
    with pytest.raises(ConfigError, match="tier from 1"):
        providers.set_tier("nim:nano", 12)


def _good_answers() -> list[object]:
    from sentinel.llm.types import ToolCall

    def call(name: str, args: str) -> ToolCall:
        return ToolCall(id="c", name=name, arguments=args)

    return [
        call("browser_click", '{"element": "e2"}'),
        call("browser_click", '{"element": "e2"}'),
        call("browser_type", '{"element": "e3", "text": "QA"}'),
        call("browser_click", '{"element": "e1"}'),
        call("finish", '{"summary": "confirmed", "passed": true}'),
        "1. Open the login page\n2. Sign in\n3. Check the dashboard",
        '{"type": "answer", "text": "2 failed"}',
    ]


def test_models_rank_themselves_from_the_skills_test(tmp_path: Path) -> None:
    from sentinel.core.errors import ProviderError
    from sentinel.llm.types import Completion, Message, ToolSchema
    from sentinel.services.providers import ProviderService

    class Down:
        def complete(self, messages: list[Message], tools: list[ToolSchema]) -> Completion:
            raise ProviderError("timed out")

    providers = ProviderService(tmp_path, {"NVIDIA_API_KEY": "k"})
    providers.set_routes("planner", ["nim:smart"])
    providers.set_routes("actor", ["nim:weak"])
    providers.set_routes("backup", ["nim:down"])
    assert providers.untested() == ["nim:smart", "nim:weak", "nim:down"]

    def factory(route: ModelRoute, _last: bool) -> object:
        name = str(route)
        if name == "nim:down":
            return Down()
        return FakeLLM(_good_answers() if name == "nim:smart" else ["no idea"] * 7)  # type: ignore[arg-type]

    results = {r.route: r for r in providers.test_models(factory=factory)}  # type: ignore[arg-type]
    assert results["nim:smart"].score == 100.0 and results["nim:smart"].answered == 7
    assert results["nim:weak"].score == 0.0
    assert results["nim:down"].answered == 0 and "timed out" in results["nim:down"].error
    # Measured tiers; an unreachable model keeps no score and stays untested.
    assert providers.tier("nim:smart") == 1 and providers.tier("nim:weak") == 4
    assert providers.tier("nim:down") is None and providers.untested() == ["nim:down"]
    assert providers.chain("actor")[:2] == ["nim:weak", "nim:smart"]  # own first
    assert providers.chain("planner") == ["nim:smart", "nim:down", "nim:weak"]
    ranked = providers.rank()
    assert ranked[0].route == "nim:smart" and ranked[0].tier_source == "measured"
    # A tier set by hand overrides the measured one; 0 goes back to measured.
    providers.set_tier("nim:weak", 1)
    assert providers.tier("nim:weak") == 1
    assert next(m for m in providers.rank() if m.route == "nim:weak").tier_source == "set by you"
    providers.set_tier("nim:weak", 0)
    assert providers.tier("nim:weak") == 4
    with pytest.raises(ConfigError, match="No models"):
        ProviderService(tmp_path / "other", {}).test_models()
