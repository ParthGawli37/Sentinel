"""ADR-053: recommendations with evidence, never bugs, and the Word document from them."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from docx import Document

from sentinel.history.cases import CaseStore
from sentinel.history.ideas import IdeaStore
from sentinel.llm import FakeLLM
from sentinel.ports import RecordingProgressSink
from sentinel.reporting.findings import FindingStore, Severity
from sentinel.runtime.cancellation import CancellationToken
from sentinel.services.chat import ChatReply, ChatService, ChatSession
from sentinel.services.recommend import RecommendService, other_products
from sentinel.services.research import ResearchService
from sentinel.services.words import idea_orders, ideas_command, recommend_command
from sentinel.workspace.keys import MemoryKeyStore
from sentinel.workspace.knowledge import KnowledgeStore, NavItem, Workflow
from sentinel.workspace.profiles import ProjectStore
from tests.headless.test_paste_and_do import _shop
from tests.headless.test_roles_and_guide import _build, _Yes

ASK = "what features should we add or improve? compare with Acme"
PAGE = "https://acme.example/visitors"


def _idea(**extra: Any) -> dict[str, Any]:
    return {
        "kind": "improve",
        "title": "Filter by flat and month",
        "module": "bills",
        "roles": ["society manager", "Astronaut"],
        "why": "Finding one bill takes 6 steps.",
        "how": ["Pick a flat above the list", "The list shows only its bills", "Pay in 12 parts"],
        "checks": ["Pick a flat with no bills"],
        "priority": "high",
        "priority_why": "The manager opens Bills to do it.",
        "from": ["A1"],
        **extra,
    }


VISITOR = _idea(
    kind="new", title="Pre-approve a guest", module="Visitors", roles=["Resident Owner"],
    why="Acme lets residents pre-approve guests.", how=["Enter the guest's name"],
    priority="medium", priority_why="", **{"from": ["W1"]},
)  # fmt: skip
OWNER = _idea(
    title="Show who is handling it", module="Complaints", why="Residents keep asking the office.",
    roles=[], priority="low", **{"from": ["T1"]},
)  # fmt: skip


def _ideas(*ideas: dict[str, Any]) -> str:
    return json.dumps({"ideas": list(ideas)})


def _chat(home: Path, llm: FakeLLM, found: str | Exception = "", learn: bool = True) -> ChatService:
    _shop(home)
    asked: list[str] = []

    def search(question: str) -> str:
        asked.append(question)
        if isinstance(found, Exception):
            raise found
        return found or f"Acme lets residents pre-approve guests.\nSOURCE: {PAGE}"

    chat = _build(home, llm, MemoryKeyStore(), [])
    chat._recommend = RecommendService(  # pyright: ignore[reportPrivateUsage]
        home,
        llm=lambda _s: llm,
        guide=chat._guide,  # type: ignore[arg-type]  # pyright: ignore[reportPrivateUsage, reportArgumentType]
        research=ResearchService(home, search=search),
    )
    chat.asked = asked  # type: ignore[attr-defined]  # pyright: ignore[reportAttributeAccessIssue]
    if learn:
        p = ProjectStore(home).open("shop")
        k = KnowledgeStore(p.db)
        k.save_workflow(
            Workflow(module="Bills", purpose="Monthly bills", roles=["Society Manager"],
                     steps=[f"step {c}" for c in "abcdef"], actions=["Generate bill"])
        )  # fmt: skip
        k.save_workflow(Workflow(module="Visitors", roles=["Resident Owner"], steps=["Open"],
                                 actions=["Add visitor pass"]))  # fmt: skip
        k.save_workflow(Workflow(module="Complaints", steps=["Open"]))
        k.save_navigation([NavItem(label="Parking")])
        p.close()
    return chat


def _say(chat: ChatService, session: ChatSession, text: str) -> ChatReply:
    return chat.turn(session, text, approvals=_Yes(), sink=RecordingProgressSink())


def _doc(home: Path, name: str = "shop-recommendations.docx") -> str:
    p = ProjectStore(home).open("shop")
    path = p.root / "reports" / name
    p.close()
    doc = Document(str(path))
    text = "\n".join(
        [x.text for x in doc.paragraphs]
        + [c.text for t in doc.tables for r in t.rows for c in r.cells]
    )
    assert "{{" not in text
    return text


def test_ideas_are_listed_changed_dropped_and_written(tmp_path: Path) -> None:
    changed = _idea(**{**VISITOR, "title": "Owner pre-approves guest",
                       "why": "Acme lets residents pre-approve guests."})  # fmt: skip
    llm = FakeLLM(["Noted that.", _ideas(_idea(), VISITOR, OWNER), json.dumps(changed)])
    chat = _chat(tmp_path, llm)
    session = chat.start("shop")
    _say(chat, session, "residents keep asking the office who handles a complaint")
    reply = _say(chat, session, ASK)
    assert "REC-01 (improve) Bills: Filter by flat and month" in reply.text
    assert "REC-02 (new) Visitors: Pre-approve a guest" in reply.text
    assert (
        "I did not see it in the" in reply.text and "check that it is really missing" in reply.text
    )
    assert (
        "ideas, not bugs" in reply.text
        and "Not explored yet, so I can't judge: Parking" in reply.text
    )
    assert "Compared with Acme" in reply.text and not reply.options

    done = _say(chat, session, "drop 3. for 2, only the resident owner should do it")
    assert "Dropped: REC-03" in done.text and "Changed. REC-02" in done.text
    assert "only the resident owner should do it" in done.text  # his words are evidence now

    saved = _say(chat, session, "write the document")
    assert "Saved 2 recommendations, version 1" in saved.text
    text = _doc(tmp_path)
    for there in (
        "REC-01", "bill takes 6 steps.", "Society Manager", "Owner pre-approves guest",
        PAGE, "looked up on", "They are not bugs", "Pick a flat with no bills", "Parking",
        "To be estimated by the developers",
    ):  # fmt: skip
        assert there in text, there
    for gone in ("REC-03", "Astronaut", "12 parts"):  # dropped, or made up by the model
        assert gone not in text, gone


def test_an_idea_needs_evidence(tmp_path: Path) -> None:
    p_bug = "BUG-01"
    llm = FakeLLM(
        [
            _ideas(
                _idea(title="No basis", **{"from": []}),
                _idea(title="Unknown basis", **{"from": ["A99"]}),
                _idea(title="Made up number", why="It saves 40 minutes a day."),
                _idea(title="Made up name", why="Users of Zoho want this in Bills."),
                _idea(title="Fix the total", why="The total is wrong.", **{"from": [p_bug]}),
                _idea(title="Improve a page nobody saw", module="Payroll"),
                _idea(title="Claims it is absent", why="Bills cannot be exported."),
                _idea(kind="new", title="Generate bill", why="Bills are monthly."),
                _idea(title="Good one"),
            )
        ]
    )  # fmt: skip
    chat = _chat(tmp_path, llm)
    p = ProjectStore(tmp_path).open("shop")
    FindingStore(p.db).add(
        task_id="t", title="Total is wrong", severity=Severity.HIGH, description="", expected="",
        actual="", url="", evidence_ids=[],
    )  # fmt: skip
    p.close()
    _say(chat, chat.start("shop"), ASK)
    p = ProjectStore(tmp_path).open("shop")
    titles = [i.title for i in IdeaStore(p.db).list()]
    bugs = FindingStore(p.db).bugs()
    p.close()
    assert titles == ["Good one"]
    assert len(bugs) == 1  # ideas never reach the bug list


def test_a_dropped_idea_does_not_come_back_by_itself(tmp_path: Path) -> None:
    again = _idea(title="Filter bills by flat, month")
    chat = _chat(tmp_path, FakeLLM([_ideas(_idea()), _ideas(again)]))
    session = chat.start("shop")
    _say(chat, session, ASK)
    _say(chat, session, "drop REC-01")
    assert "nothing new" in _say(chat, session, ASK).text
    assert "Back: REC-01" in _say(chat, session, "bring back 1").text
    assert "REC-01" in _say(chat, session, "show the recommendations").text


def test_only_keep_some_and_a_wrong_number(tmp_path: Path) -> None:
    chat = _chat(tmp_path, FakeLLM([_ideas(_idea(), VISITOR)]))
    session = chat.start("shop")
    _say(chat, session, ASK)
    assert _say(chat, session, "keep only 2").text == "Dropped REC-01."
    assert "no recommendation REC-09" in _say(chat, session, "drop 9").text
    full = _say(chat, session, "show REC-02").text
    assert "How to test it" in full and PAGE in full


def test_the_question_to_the_web_never_names_the_app(tmp_path: Path) -> None:
    chat = _chat(tmp_path, FakeLLM([_ideas(_idea())]))
    _say(chat, chat.start("shop"), ASK)
    asked: list[str] = chat.asked  # type: ignore[attr-defined]  # pyright: ignore
    assert len(asked) == 1 and "Acme" in asked[0] and "shop" not in asked[0].lower()


def test_without_the_web_the_app_still_gives_ideas(tmp_path: Path) -> None:
    chat = _chat(tmp_path, FakeLLM([_ideas(_idea(), VISITOR)]), found=RuntimeError("no key"))
    text = _say(chat, chat.start("shop"), ASK).text
    assert "could not compare with other products" in text
    assert "REC-01" in text and "Pre-approve" not in text  # it had only the web behind it


def test_an_unknown_app_is_explored_first(tmp_path: Path) -> None:
    chat = _chat(tmp_path, FakeLLM([]), learn=False)
    reply = _say(chat, chat.start("shop"), ASK)
    assert "not explored" in reply.text and reply.options[0].command == "/explore"
    assert not chat.asked  # type: ignore[attr-defined]  # pyright: ignore


def test_an_area_limits_the_list_and_versions_are_kept(tmp_path: Path) -> None:
    chat = _chat(tmp_path, FakeLLM([_ideas(VISITOR, _idea())]))
    session = chat.start("shop")
    text = _say(chat, session, "suggest some improvements for Bills").text
    assert "Filter by flat" in text and "Pre-approve" not in text
    assert "version 1" in _say(chat, session, "write the recommendations document").text
    assert "version 2" in _say(chat, session, "write the document").text
    assert "First draft" in _doc(tmp_path, "shop-recommendations-v2.docx")


def test_asking_for_ideas_is_no_evidence(tmp_path: Path) -> None:
    llm = FakeLLM([_ideas()])
    chat = _chat(tmp_path, llm)
    session = chat.start("shop")
    _say(chat, session, ASK)
    prompt = str(llm.requests[-1][0].content)
    assert not re.search(r"^T\d", prompt, re.MULTILINE)


def test_service_alone(tmp_path: Path) -> None:
    llm = FakeLLM(["?", _ideas(_idea())])
    chat = _chat(tmp_path, llm)
    advice: Any = chat._recommend  # pyright: ignore[reportPrivateUsage]
    got = advice.analyse("shop", "", RecordingProgressSink(), CancellationToken())
    assert [i.code for i in got.ideas] == ["REC-01"] and got.ideas[0].roles == ["Society Manager"]
    p = ProjectStore(tmp_path).open("shop")
    assert CaseStore(p.db).list() == []
    p.close()


@pytest.mark.parametrize(
    ("text", "yes"),
    [
        (ASK, True),
        ("recommend new features", True),
        ("suggest a few improvements for the bills page", True),
        ("what can be improved?", True),
        ("analyse the software and recommend new features", True),
        ("which features are missing compared to Acme?", True),
        ("what features should we add or improve? drop ideas", True),
        ("give me some new feature ideas", True),
        ("any ideas to improve the site?", True),
        ("ideas for new features", True),
        ("list of features to add", True),
        ("how can we improve the site?", True),
        ("what is missing in the app?", True),
        ("what features should I test?", False),
        ("any ideas why the login failed?", False),
        ("how can we improve the test cases?", False),
        ("what is missing in the bug report?", False),
        ("suggest test cases for bills", False),
        ("what is a feature?", False),
        ("open the features page", False),
        ("add a new feature flag called dark mode", False),
    ],
)
def test_words_that_ask_for_ideas(text: str, yes: bool) -> None:
    assert bool(recommend_command(text)) is yes


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("drop 3", [("drop", [3])]),
        ("drop 1 and 3, keep 2", [("drop", [1, 3]), ("keep", [2])]),
        ("drop 3. for 2, only the owner should do it", [("drop", [3]), ("change", [2])]),
        ("make 2 high priority", [("change", [2])]),
        ("why REC-02?", [("show", [2])]),
        ("make 2 bills for flat A-101", []),
        ("drop the table and open bills", []),
        ("open the bills page", []),
    ],
)
def test_orders_for_the_list(text: str, want: list[tuple[str, list[int]]]) -> None:
    assert [(o.do, o.numbers) for o in idea_orders(text, shown=True)] == want


def test_bare_numbers_mean_nothing_until_the_list_was_shown() -> None:
    assert ideas_command("drop 3", shown=False) == ""
    assert ideas_command("drop REC-03", shown=False)
    assert ideas_command("write the document", shown=False) == ""


@pytest.mark.parametrize(
    ("text", "names"),
    [
        (ASK, ["Acme"]),
        ("compare it with Acme and Big Rival please", ["Acme", "Big Rival"]),
        ("compare with similar apps", []),
        ("make it better", []),
    ],
)
def test_products_named(text: str, names: list[str]) -> None:
    assert other_products(text) == names


@pytest.mark.parametrize("text", [f"{ASK}, drop", "recomend new featurs", "sugest improvments"])
def test_ideas_come_as_a_list_also_when_misspelled(tmp_path: Path, text: str) -> None:
    chat = _chat(tmp_path, FakeLLM([_ideas(_idea())]))
    assert "REC-01 (improve)" in _say(chat, chat.start("shop"), text).text
