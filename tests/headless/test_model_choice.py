"""ADR-054: Sentinel finds, tests and picks its models; quick work gets the fast one,
demanding work the powerful one."""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from sentinel.core.errors import ProviderError
from sentinel.llm import FakeLLM, LLMClient, Message, ModelRoute, ToolSchema
from sentinel.llm.autopick import Candidate, pick, shortlist
from sentinel.llm.client import Completion
from sentinel.llm.router import RouteHealth, Router
from sentinel.llm.stats import ModelStats
from sentinel.ports import ProgressSink, RecordingProgressSink
from sentinel.services.documents import DocumentService
from sentinel.services.effort import demanding
from sentinel.services.providers import ProviderService
from sentinel.workspace.catalog import CatalogStore
from sentinel.workspace.keys import MemoryKeyStore
from sentinel.workspace.settings import Settings, SettingsStore
from tests.headless.test_paste_and_do import _shop
from tests.headless.test_roles_and_guide import _build, _Yes
from tests.headless.test_services import _good_answers

OFFERED = {
    "nim": [
        "lab/huge-1-500b-a50b", "lab/middle-120b-a12b", "lab/light-30b-a3b", "lab/tiny-4b",
        "lab/embed-300b", "lab/content-safety-900b", "lab/chatty-flash", "lab/speech-tts-80b",
    ],
    "groq": ["fast/quick-70b", "whisper-large"],
    "openrouter": ["paid/giant-900b", "free/open-90b:free"],
}  # fmt: skip
KEYS = {"NVIDIA_API_KEY": "k", "GROQ_API_KEY": "g"}
NOW = datetime.now(UTC).isoformat()


def _measured(p: ProviderService, spec: str, seconds: float, score: float = 100.0) -> None:
    p.health.stats.record_exam(spec, score, NOW, seconds)


def test_only_models_that_can_talk_are_tried() -> None:
    found = shortlist("nim", OFFERED["nim"])
    assert found[0] == "nim:lab/huge-1-500b-a50b" and "nim:lab/light-30b-a3b" in found
    assert not [s for s in found if "embed" in s or "safety" in s or "tts" in s or "tiny" in s]
    assert shortlist("nim", ["only-7b"]) == ["nim:only-7b"]  # better than nothing
    sizes = {"x-4-1t-a52b": (1000, 52), "x-e4b": (120, 40), "x-1.5-32b": (32, 32)}
    for name, (size, weight) in sizes.items():
        c = Candidate(spec=f"nim:lab/{name}")
        assert (c.size, c.weight) == (size, weight), name


def test_before_any_test_the_names_decide(tmp_path: Path) -> None:
    found = [Candidate(spec=s) for s in shortlist("nim", OFFERED["nim"])]
    picks = pick(found, {})
    assert picks["planner"] == ["nim:lab/huge-1-500b-a50b"]
    assert picks["actor"] == ["nim:lab/middle-120b-a12b"]  # able, and quick enough for steps
    assert picks["chat"] == ["nim:lab/light-30b-a3b"]
    stats = ModelStats()
    stats.record_exam("nim:slow", 90, NOW, 8.0)  # known to be slow: given its time
    assert stats.wait_for("nim:slow", 6.0) == 12.0 and stats.wait_for("nim:new", 6.0) == 6.0


def test_measured_models_get_the_work_that_fits_them() -> None:
    big = Candidate(spec="nim:big-500b", tier=1, seconds=9.0)
    able = Candidate(spec="nim:able-120b", tier=1, seconds=3.0)
    fast = Candidate(spec="nim:fast-30b", tier=2, seconds=0.8)
    weak = Candidate(spec="nim:weak-20b", tier=4, seconds=0.2)
    new = Candidate(spec="nim:new-900b")
    picks = pick([weak, new, fast, able, big], {})
    assert (picks["planner"], picks["actor"], picks["chat"]) == (
        ["nim:big-500b"], ["nim:able-120b"], ["nim:fast-30b"],
    )  # fmt: skip
    assert picks["backup"] == ["nim:new-900b", "nim:weak-20b"]
    clever = fast.model_copy(update={"tier": 1})  # small: passes the test, not for long runs
    assert pick([clever, able, big], {})["actor"] == ["nim:able-120b"]
    # A powerful model that keeps failing, or takes ages, is not the first choice.
    for bad in ({"fail_rate": 0.5, "calls": 20}, {"seconds": 45.0}):
        assert pick([big.model_copy(update=bad), able], {})["planner"] == ["nim:able-120b"]
    assert pick([], {}) == {}


def test_models_are_found_at_launch_without_any_setting(tmp_path: Path) -> None:
    providers = ProviderService(tmp_path, {**KEYS, "OPENROUTER_API_KEY": "o"})
    asked: list[str] = []

    def lister(name: str) -> list[str]:
        asked.append(name)
        return OFFERED[name]

    assert providers.discover(lister=lister)
    routes = providers.routes()
    assert routes["planner"] == ["nim:lab/huge-1-500b-a50b"]
    assert routes["chat"] == ["nim:lab/light-30b-a3b"]
    assert sorted(asked) == ["groq", "nim"]  # OpenRouter is not used without being chosen
    providers.discover(lister=lister)
    assert len(asked) == 2  # once a day is enough
    # Another key: its models are found at the next launch. A provider that is away is skipped.
    only = ProviderService(tmp_path / "o", {"OPENROUTER_API_KEY": "o"})
    assert only.discover(lister=lister)
    assert only.routes()["planner"] == ["openrouter:free/open-90b:free"]  # never a paid one

    def away(_name: str) -> list[str]:
        raise ProviderError("no internet")

    assert not ProviderService(tmp_path / "x", KEYS).discover(lister=away)
    assert providers.discover(force=True, lister=away)  # what was found before still counts
    assert providers.routes() == routes


def test_the_old_settings_are_only_a_starting_point(tmp_path: Path) -> None:
    old = {"planner": ["nim:lab/middle-120b-a12b"], "chat": ["nim:gone-model"]}
    SettingsStore(tmp_path).save(Settings(roles=old))  # saved before Sentinel picked models
    providers = ProviderService(tmp_path, KEYS)
    assert providers.routes()["planner"] == old["planner"]  # nothing found yet
    providers.discover(lister=OFFERED.__getitem__)
    assert providers.routes()["planner"] == old["planner"]  # not tested yet: what he used
    assert providers.routes()["chat"] != ["nim:gone-model"]  # the provider dropped it
    for spec in providers.untested():
        _measured(providers, spec, 2.0)
    picks = providers.pick_models()
    assert picks["planner"] == ["nim:lab/huge-1-500b-a50b"]  # tested: now the best one


def test_a_model_set_by_hand_stays_until_it_is_given_back(tmp_path: Path) -> None:
    providers = ProviderService(tmp_path, KEYS)
    providers.discover(lister=OFFERED.__getitem__)
    auto = providers.routes()
    providers.set_routes("planner", ["groq:mine"])
    providers.discover(force=True, lister=OFFERED.__getitem__)
    assert providers.routes()["planner"] == ["groq:mine"] and providers.by_hand() == ["planner"]
    assert providers.routes()["chat"] == auto["chat"]
    providers.pick_for_me()
    providers.discover(lister=OFFERED.__getitem__)
    assert providers.by_hand() == [] and providers.routes()["planner"] == auto["planner"]


def test_models_are_tested_then_picked_and_a_silent_one_is_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Down:
        calls = 0

        def complete(self, messages: list[Message], tools: list[ToolSchema]) -> Completion:
            Down.calls += 1
            raise ProviderError("not for your account")

    def client(route: ModelRoute, *_: object, **__: object) -> object:
        bad = "huge" in route.model
        return Down() if bad else FakeLLM(_good_answers())  # type: ignore[arg-type]

    providers = ProviderService(tmp_path, KEYS)
    monkeypatch.setattr(providers, "_client", client)
    monkeypatch.setattr(providers, "list_models", OFFERED.__getitem__)
    assert providers.prepare()
    assert "huge" in providers.routes()["planner"][0]
    providers.tune()
    assert providers.routes()["planner"] == ["nim:lab/middle-120b-a12b"]
    assert Down.calls == 2  # not asked all seven questions
    assert providers.untested() == []
    # A day later the silent one is asked again; after a week all are.
    catalog = CatalogStore(tmp_path).load()
    old = (datetime.now(UTC) - timedelta(days=8)).isoformat()
    catalog.silent = dict.fromkeys(catalog.silent, old)
    CatalogStore(tmp_path).save(catalog)
    assert providers.untested() == ["nim:lab/huge-1-500b-a50b"]
    providers.health.stats.record_exam("nim:lab/middle-120b-a12b", 100, old, 1.0)
    assert "nim:lab/middle-120b-a12b" in providers.untested()


def test_quick_replies_do_not_wait_for_a_slow_model(tmp_path: Path) -> None:
    release = threading.Event()

    class Slow:
        def complete(self, messages: list[Message], tools: list[ToolSchema]) -> Completion:
            release.wait(5)
            return FakeLLM(["late"]).complete(messages, tools)

    stats = ModelStats()
    for _ in range(6):
        stats.record("slow", 12.0)  # usually slow: other work would wait 18 s for it
    router = Router(
        [("slow", Slow()), ("next", FakeLLM(["here"]))],
        health=RouteHealth(stats=stats), patience=0.05,
    )  # fmt: skip
    answer = router.complete([Message(role="user", content="hi")], [])
    release.set()
    assert answer.message.content == "here"

    providers = ProviderService(tmp_path, KEYS)
    providers.set_routes("planner", ["nim:big"])
    providers.set_routes("actor", ["nim:able"])
    providers.set_routes("chat", ["nim:fast"])
    providers.set_routes("backup", ["groq:spare"])
    for spec, secs in (("nim:big", 9), ("nim:able", 3), ("nim:fast", 1), ("groq:spare", 2)):
        _measured(providers, spec, secs)
    assert providers.chain("chat") == ["nim:fast", "groq:spare", "nim:able", "nim:big"]


@pytest.mark.parametrize(
    ("said", "hard"),
    [
        ("hi", False),
        ("what failed in the last run?", False),
        ("test the login page", False),
        ("why does it take time", False),
        ("compare the last two runs and tell me what got worse", True),
        ("what is the root cause of BUG-02?", True),
        ("think it through: which module is risky?", True),
        ("review my test plan", True),
        ("explain the billing flow in detail", True),
        ("word " * 130, True),
    ],
)
def test_what_counts_as_demanding(said: str, hard: bool) -> None:
    assert demanding(said) is hard


def test_the_chat_takes_the_powerful_model_only_for_a_hard_question(tmp_path: Path) -> None:
    _shop(tmp_path)
    quick = '{"type": "answer", "text": "Quick."}'
    deep = '{"type": "answer", "text": "Thought through."}'
    chat = _build(tmp_path, FakeLLM([quick]), MemoryKeyStore(), [])
    chat._thinker = _gives(FakeLLM([deep]))  # type: ignore[attr-defined]
    session = chat.start("shop")
    sink = RecordingProgressSink()
    easy = chat.turn(session, "is the cart any good?", approvals=_Yes(), sink=sink)
    assert "Quick." in easy.text and not [e for e in sink.events if e.kind == "chat.thinking"]
    hard = chat.turn(
        session, "compare the cart with the checkout, pros and cons", approvals=_Yes(), sink=sink
    )
    assert "Thought through." in hard.text
    assert [e for e in sink.events if e.kind == "chat.thinking"]


def test_the_fast_model_reads_the_talk_and_the_powerful_one_helps_out(tmp_path: Path) -> None:
    _shop(tmp_path)
    chat = _build(tmp_path, FakeLLM(['{"type": "answer", "text": "Noted."}']), MemoryKeyStore(), [])
    session = chat.start("shop")
    said = "The Bills module is in scope for this release"
    chat.turn(session, said, approvals=_Yes(), sink=RecordingProgressSink())
    fast, strong = FakeLLM(["I cannot do that"]), FakeLLM(['{"notes": []}'])
    docs = DocumentService(
        tmp_path,
        llm=_gives(strong),
        reader=_gives(fast),
        qa=chat._qa,  # type: ignore[attr-defined]
    )
    found, whole = docs.catch_up("shop", RecordingProgressSink())
    assert found == [] and whole
    assert len(fast.requests) == 1 and len(strong.requests) == 1


def _gives(llm: LLMClient) -> Callable[[ProgressSink], LLMClient]:
    return lambda _sink: llm
