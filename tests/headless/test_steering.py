"""ADR-061: stop, go on, correct and answer while the work is going on, and a chat that
is still there after the window was closed."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from sentinel.llm import FakeLLM, LLMClient
from sentinel.llm.fake import call
from sentinel.llm.types import Completion, Message, ToolSchema
from sentinel.ports import ApprovalDecision, ApprovalRequest, RecordingProgressSink
from sentinel.runtime.cancellation import CancellationToken
from sentinel.services.chat import ChatReply, ChatService, ChatSession
from sentinel.services.steer import change_list, goes_on, says_stop, yes_or_no
from sentinel.workspace.keys import MemoryKeyStore
from tests.headless.test_paste_and_do import _shop
from tests.headless.test_roles_and_guide import SITE, _build

# A change list as a developer sends it, pasted from a terminal that broke its lines.
READY = """check this Deposit page is ready on staging. Please check it once.

Done:
1. While posting a payment, you can enter the deposit. The receipt is op
tional.
2. Example: bill 50,000, received 45,000, deposit 5,000.
3. The ledger shows "Deposit" as a separate line.
4. New tab in Bank > Deposits.

Payments without a deposit work the same as before."""


class _Person:
    """Someone at the screen: scripted answers to the OK box and to questions."""

    def __init__(self, *answers: tuple[bool, str], says: str = "") -> None:
        self.answers = list(answers)
        self.asked: list[ApprovalRequest] = []
        self.questions: list[str] = []
        self._says = says

    def request(self, request: ApprovalRequest) -> ApprovalDecision:
        self.asked.append(request)
        yes, request.added = self.answers.pop(0) if self.answers else (True, "")
        return ApprovalDecision.ALLOW if yes else ApprovalDecision.DENY

    def ask(self, question: str) -> str | None:
        self.questions.append(question)
        return self._says or None


class _Talk:
    def __init__(self, home: Path, *replies: object, llm: LLMClient | None = None) -> None:
        self.fake = FakeLLM(list(replies))  # type: ignore[arg-type]
        self.chat: ChatService = _build(home, llm or self.fake, MemoryKeyStore(), [])
        self.session: ChatSession = self.chat.reopen("shop")
        self.person = _Person()
        self.sink = RecordingProgressSink()

    def say(self, text: str, cancel: CancellationToken | None = None) -> ChatReply:
        return self.chat.turn(
            self.session, text, approvals=self.person, sink=self.sink, cancel=cancel
        )

    def sent(self, n: int) -> str:
        return "\n".join(m.content for m in self.fake.requests[n])


def _task(what: str) -> str:
    return json.dumps({"type": "task", "instruction": what})


OPEN = call("browser_open", url=f"{SITE}/orders")
DONE = call("finish", summary="Fine.", passed=True)


class _During(FakeLLM):
    """Calls ``then`` when the model is asked for the ``n``-th time."""

    def __init__(self, replies: list[object], n: int, then: object) -> None:
        super().__init__(replies)  # type: ignore[arg-type]
        self._n, self._then = n, then

    def complete(self, messages: list[Message], tools: list[ToolSchema]) -> Completion:
        if len(self.requests) + 1 == self._n:
            self._then()  # type: ignore[operator]
        return super().complete(messages, tools)


def test_words_with_a_yes_go_into_the_work(tmp_path: Path) -> None:
    _shop(tmp_path)
    talk = _Talk(tmp_path, _task("Check the deposits"), "plan", DONE, "Next.")
    talk.person = _Person((True, "select a society while doing"))
    talk.say("check the deposits tab for me")
    assert "The person added" in talk.sent(1) and "select a society while doing" in talk.sent(1)
    assert "select a society while doing" in talk.sent(2)


def test_words_with_a_no_change_the_box_and_it_asks_again(tmp_path: Path) -> None:
    _shop(tmp_path)
    talk = _Talk(tmp_path, _task("Check the deposits"), "plan", DONE, "Next.")
    talk.person = _Person((False, "use the QA society"), (True, ""))
    talk.say("check the deposits tab for me")
    assert "Your change: use the QA society" in talk.person.asked[1].detail
    assert "use the QA society" in talk.sent(1)


def test_what_is_typed_during_a_run_steers_the_next_step(tmp_path: Path) -> None:
    _shop(tmp_path)
    token = CancellationToken()
    talk: _Talk

    def type_it() -> None:
        assert talk.chat.overhear(talk.session, "pick the QA society first", token) == ""

    llm = _During([_task("Check orders"), "plan", OPEN, "Will do.", DONE, "Next."], 3, type_it)
    talk = _Talk(tmp_path, llm=llm)
    reply = talk.say("check the orders for me", token)
    assert "passed" in reply.text and not token.cancelled
    first, second = llm.requests[3], llm.requests[4]
    assert first[-1].role == "user" and "The person says: pick the QA society" in first[-1].content
    assert "Not run" in first[-2].content  # the step it had in mind was held back
    assert second  # it went on in the same run
    kinds = [(e.kind, e.message) for e in talk.sink.events]
    assert ("task.steered", "pick the QA society first") in kinds
    assert ("task.says", "Will do.") in kinds
    assert token.unheard() == []


def test_stop_is_at_once_and_continue_goes_on_with_the_correction(tmp_path: Path) -> None:
    _shop(tmp_path)
    token, hang = CancellationToken(), threading.Event()

    def stop() -> None:
        token.cancel("stopped by a person (Esc)")
        hang.wait(5)  # a slow model: nobody waits for it

    llm = _During([_task("Check the deposits"), "plan", OPEN], 4, stop)
    talk = _Talk(tmp_path, llm=llm)
    reply = talk.say("check the deposits tab for me", token)
    assert not hang.is_set()
    assert reply.text.startswith("Stopped. 1 step done") and '"continue"' in reply.text
    hang.set()

    # The window is closed and opened again: same chat, same work.
    later = _Talk(tmp_path, "plan", DONE, "Next.")
    hello = later.chat.welcome(later.session)
    assert "stopped" in hello.text and later.session.id == talk.session.id
    later.say("when you fetch the report switch the societies, continue the autopilot run")
    assert not later.person.asked  # the person said go on: no second yes
    sent = later.sent(0)
    assert "You go on with work that was stopped" in sent and "Check the deposits" in sent
    assert "switch the societies" in sent and "/orders" in sent
    assert later.session.work is None
    assert "Nothing was stopped" in later.say("/continue").text


def test_stopping_while_it_thinks_leaves_a_working_chat(tmp_path: Path) -> None:
    _shop(tmp_path)
    token = CancellationToken()
    talk = _Talk(tmp_path, llm=_During(["late"], 1, token.cancel))
    assert "What should I do instead?" in talk.say("what is this page for?", token).text
    talk.chat = _build(tmp_path, FakeLLM(["It lists orders."]), MemoryKeyStore(), [])
    assert "lists orders" in talk.say("what is this page for?").text


def test_it_asks_the_person_and_uses_the_answer(tmp_path: Path) -> None:
    _shop(tmp_path)
    ask = call("ask_person", question="Which society should I use?")
    talk = _Talk(tmp_path, _task("Check the deposits"), "plan", ask, DONE, "Next.")
    talk.person = _Person(says="Green Park")
    talk.say("check the deposits tab for me")
    assert talk.person.questions == ["Which society should I use?"]
    assert "The person answered: Green Park" in talk.sent(3)


def test_a_run_knows_the_chat_and_a_reopened_chat_goes_on(tmp_path: Path) -> None:
    _shop(tmp_path)
    first = _Talk(tmp_path, "Understood.")
    first.say("the onboarding bugs are only on staging, give them little attention")

    talk = _Talk(tmp_path, _task("Check the deposits"), "plan", DONE, "Next.")
    assert talk.session.id == first.session.id
    assert [m.role for m in talk.session.history] == ["user", "sentinel"]
    talk.say("check the deposits tab for me")
    assert "only on staging" in talk.sent(0) and "only on staging" in talk.sent(1)

    talk = _Talk(tmp_path, "Yes: they are only on staging.")
    assert "New chat" in talk.say("start a new chat").text
    talk.say("what did I tell you about onboarding?")
    assert "From the chats before this one" in talk.sent(0) and "only on staging" in talk.sent(0)
    assert ChatService.reopen(talk.chat).project == "shop"  # the last site opens by itself


def test_a_change_list_becomes_one_check_for_each_point(tmp_path: Path) -> None:
    _shop(tmp_path)
    parts = [x for _ in range(4) for x in ("plan", DONE)]
    talk = _Talk(tmp_path, *parts, "Next.")
    plan = talk.say(READY)
    assert not talk.fake.requests  # no model needed to see every point
    assert '3. Check that this is true: The ledger shows "Deposit"' in plan.text
    assert "4. Check that this is true: New tab in Bank" in plan.text
    reply = talk.say("yes , select a society while doing")
    assert "4 of 4 parts done" in reply.text and not talk.person.asked
    assert all("select a society while doing" in talk.sent(n) for n in (0, 2, 4, 6))


def test_logins_and_settings_typed_during_a_run_are_not_sent_along(tmp_path: Path) -> None:
    _shop(tmp_path)
    talk, token = _Talk(tmp_path), CancellationToken()
    said = talk.chat.overhear(talk.session, "username: qa1 password: Secret#123", token)
    assert "Esc" in said and not token.waiting(0)
    assert "Settings wait" in talk.chat.overhear(talk.session, "/keys", token)
    assert "kept" in talk.chat.overhear(talk.session, "stop please", token) and token.cancelled


@pytest.mark.parametrize(
    ("text", "more"),
    [
        ("continue", ""),
        ("continue the autopilot run", ""),
        ("ok go on from where you stopped", ""),
        ("continue but only for Green Park", "only for Green Park"),
        ("use another society and then continue", "use another society"),
        ("click Continue", None),
        ("check the page does not continue", None),
        ("does it continue?", None),
        ("test the login page", None),
    ],
)
def test_goes_on(text: str, more: str | None) -> None:
    assert goes_on(text) == more


def test_small_readings() -> None:
    assert yes_or_no("yes") == (True, "") and yes_or_no("nope, thanks") == (False, "")
    assert says_stop("wait a minute") and not says_stop("wait for the table to load")
    assert change_list("please test:\n1. Open Bills\n2. Click Add\n3. Save it") is None
    assert change_list("three ideas:\n1. red\n2. green\n3. blue") is None
    got = change_list(READY)
    assert got is not None and len(got[1]) == 4 and got[1][0].endswith("op tional.")
