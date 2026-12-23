"""ADR-046: while the person types, Sentinel guesses the rest and fixes the spelling."""

from __future__ import annotations

from pathlib import Path

import pytest

from sentinel.history.cases import CaseStore, Priority
from sentinel.llm import FakeLLM
from sentinel.ports import RecordingProgressSink
from sentinel.reporting.findings import FindingStore, Severity
from sentinel.services.chat import browser_choice
from sentinel.services.typeahead import JOBS, TypeAhead
from sentinel.services.words import plain_command, plan_command, recommend_command
from sentinel.workspace.keys import MemoryKeyStore
from sentinel.workspace.knowledge import KnowledgeStore, Workflow
from sentinel.workspace.profiles import ProjectStore
from tests.headless.test_paste_and_do import _shop
from tests.headless.test_roles_and_guide import _build, _Yes

AHEAD = TypeAhead(
    phrases=["check the site as Tenant", "check the site as Society Manager", *JOBS],
    names=["Bills", "Notices", "Complaints", "Tenant", "Society Manager", "Admin"],
    known=["generation", "total"],
)


@pytest.mark.parametrize(
    ("typed", "rest"),
    [
        ("verify", " them"),
        ("what bugs", " did you find"),
        ("What Bugs d", "id you find"),
        ("check the site as so", "ciety Manager"),
        ("open the bi", "lls page"),  # a phrase made from a page name
        ("please look at the compl", "aints"),  # the name alone, inside any sentence
        ("v", ""),  # too little to guess from
        ("", ""),
        ("verify them", ""),
        ("zzz", ""),
        ("https://sho", ""),
    ],
)
def test_the_rest_of_the_line_is_guessed(typed: str, rest: str) -> None:
    ahead = TypeAhead(phrases=[*AHEAD.phrases, "open the Bills page"], names=AHEAD.names, known=[])
    assert ahead.rest(typed) == rest


@pytest.mark.parametrize(
    ("typed", "fixed"),
    [
        ("chek the bils page as tennant", "check the Bills page as Tenant"),
        ("why does it preform test", "why does it perform test"),
        ("verfiy them", "verify them"),
        ("log in as society manger", "log in as Society Manager"),
        ("sugest what to tets next", "suggest what to test next"),
        ("teh bills page", "the bills page"),
    ],
)
def test_misspelled_words_are_fixed(typed: str, fixed: str) -> None:
    assert AHEAD.fixed(typed) == fixed


@pytest.mark.parametrize(
    "typed",
    [
        "check the bills page as tenant",
        "bill generation for A-101 is slow today",
        "I think the total looks wrong because of the discount",
        "the resident could not raise a new complaint this morning",
        "open https://shop.test/chek",
        'type "chek" in the search box',
        "check the bi",  # still being typed
        "/recheck BUG-01",
        "login as demo@shop.test password is chek1234",
        "",
    ],
)
def test_good_words_data_and_logins_are_left_alone(typed: str) -> None:
    assert AHEAD.fixed(typed) == ""


def test_nothing_is_guessed_on_a_line_with_a_password() -> None:
    assert AHEAD.rest("use user demo@shop.test password Secret-99 and check the site as te") == ""


def test_every_job_offered_is_understood_without_the_model() -> None:
    for job in JOBS:
        said = plain_command(job) or plan_command(job) or recommend_command(job)
        assert said or browser_choice(job) or "login" in job, job


def test_the_guesses_come_from_this_project(tmp_path: Path) -> None:
    _shop(tmp_path)
    project = ProjectStore(tmp_path).open("shop")
    KnowledgeStore(project.db).save_workflow(Workflow(module="Parking slots", steps=["a"]))
    FindingStore(project.db).add(
        task_id="t", title="Total is wrong", severity=Severity.HIGH, description="", expected="",
        actual="", url="", evidence_ids=[],
    )  # fmt: skip
    CaseStore(project.db).add(
        title="Bill total", area="Bills", priority=Priority.HIGH, steps=["x"], expected="y"
    )
    project.close()
    chat = _build(tmp_path, FakeLLM([]), MemoryKeyStore(), [])
    chat.save_login("shop", "t@shop.test", "fake-pass-1", "Tenant")
    session = chat.start("shop")
    ahead = chat.type_ahead(session)
    assert ahead.rest("open the park") == "ing slots page"
    assert ahead.rest("check BUG") == "-01 again"
    assert ahead.rest("run TC") == "-01"
    assert ahead.rest("check the site as t") == "enant"
    assert ahead.starters  # something to pick before a word is typed


def test_what_was_typed_before_comes_back_but_never_a_login(tmp_path: Path) -> None:
    _shop(tmp_path)
    chat = _build(tmp_path, FakeLLM(["Sure.", "Sure.", "Sure."]), MemoryKeyStore(), [])
    session = chat.start("shop")
    for text in (
        "tell me about parking rules",
        "tel me abuot parkng",
        "tell me with user demo@shop.test password Secret-99",
    ):
        chat.turn(session, text, approvals=_Yes(), sink=RecordingProgressSink())
    ahead = chat.type_ahead(session)
    assert ahead.rest("tell me") == " about parking rules"
    assert "Secret-99" not in str(ahead) and "hidden password" not in str(ahead)


def test_before_a_site_is_open_it_still_helps(tmp_path: Path) -> None:
    _shop(tmp_path)
    chat = _build(tmp_path, FakeLLM([]), MemoryKeyStore(), [])
    session = chat.start()
    assert chat.type_ahead(session).rest("open sh") == "op"


def test_help_names_only_settings_as_commands(tmp_path: Path) -> None:
    _shop(tmp_path)
    chat = _build(tmp_path, FakeLLM([]), MemoryKeyStore(), [])
    session = chat.start("shop")

    def say(text: str) -> str:
        return chat.turn(session, text, approvals=_Yes(), sink=RecordingProgressSink()).text

    settings = say("/help commands")
    assert "/login" in settings and "/models" in settings
    assert "/status" not in settings and "/findings" not in settings
    assert say("/status") == "No runs yet."  # an old one typed from habit still works


def test_a_key_pasted_in_the_chat_is_saved_and_never_kept(tmp_path: Path) -> None:
    from sentinel.services import build_services

    _shop(tmp_path)
    keys = MemoryKeyStore()
    chat = build_services(tmp_path, {}, keys=keys).chat
    session = chat.start("shop")
    reply = chat.turn(
        session, "my groq key is gsk_abcdefgh12345678", approvals=_Yes(),
        sink=RecordingProgressSink(),
    )  # fmt: skip
    assert reply.text == "Saved the API key for Groq."
    assert keys.values == {"groq": "gsk_abcdefgh12345678"}
    kept = str(chat.start("shop", resume=True).history)
    assert "[hidden API key]" in kept and "gsk_" not in kept
    listed = chat.turn(session, "which API keys are set up?", approvals=_Yes(),
                       sink=RecordingProgressSink()).text  # fmt: skip
    assert "Groq: saved" in listed and "OpenRouter: no key yet" in listed and "gsk_" not in listed


@pytest.mark.parametrize(
    ("said", "command"),
    [
        ("add an API key", "/keys add"),
        ("add my new groq api key", "/keys groq"),
        ("change the NVIDIA key", "/keys NVIDIA"),
        ("remove the open router key", "/keys remove open router"),
        ("which keys do I have?", "/keys"),
        ("press the enter key", ""),
    ],
)
def test_keys_are_set_up_in_words(said: str, command: str) -> None:
    assert plain_command(said) == command
