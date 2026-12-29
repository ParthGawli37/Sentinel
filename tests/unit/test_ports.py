import io

import pytest

from sentinel.ports import (
    ApprovalDecision,
    ApprovalPort,
    ApprovalRequest,
    HeadlessApprovalPort,
    HeadlessInputPort,
    InputPort,
    ProgressEvent,
    ProgressSink,
    RecordingProgressSink,
)


def _req(action: str = "click") -> ApprovalRequest:
    return ApprovalRequest(action=action, target="https://example.test", permission="execute")


def test_headless_approval_denies_by_default() -> None:
    port = HeadlessApprovalPort()
    assert port.request(_req()) is ApprovalDecision.DENY
    assert port.requests == [_req()]


def test_headless_approval_allows_when_granted() -> None:
    port = HeadlessApprovalPort(grant=lambda r: r.action == "click")
    assert port.request(_req("click")) is ApprovalDecision.ALLOW
    assert port.request(_req("delete")) is ApprovalDecision.DENY


def test_headless_input_returns_scripted_answer_or_none() -> None:
    port = HeadlessInputPort({"Which env?": "staging"})
    assert port.ask("Which env?") == "staging"
    assert port.ask("Anything else?") is None
    assert port.questions == ["Which env?", "Anything else?"]


def test_recording_sink_keeps_events() -> None:
    sink = RecordingProgressSink()
    sink.publish(ProgressEvent(kind="task.started", message="go"))
    assert [e.kind for e in sink.events] == ["task.started"]


def test_headless_implementations_satisfy_protocols() -> None:
    assert isinstance(HeadlessApprovalPort(), ApprovalPort)
    assert isinstance(HeadlessInputPort(), InputPort)
    assert isinstance(RecordingProgressSink(), ProgressSink)


def test_console_approval_yes_no_and_all(monkeypatch: pytest.MonkeyPatch) -> None:
    from rich.console import Console

    from sentinel.interfaces.cli.ports import ConsoleApprovalPort
    from sentinel.ports import ApprovalDecision, ApprovalRequest

    answers = iter(["n", "y", "a"])
    asked: list[str] = []

    def ask(*_a: object, **_k: object) -> str:
        asked.append("?")
        return next(answers)

    console = Console(file=io.StringIO())
    monkeypatch.setattr(console, "input", ask)
    port = ConsoleApprovalPort(console)

    def req(url: str, permission: str = "execute") -> ApprovalRequest:
        return ApprovalRequest(
            action="browser_click", target=url, permission=permission, reason="r"
        )

    assert port.request(req("https://a.test/x")) is ApprovalDecision.DENY
    assert port.request(req("https://a.test/y")) is ApprovalDecision.ALLOW
    assert port.request(req("https://a.test/z")) is ApprovalDecision.ALLOW  # "a"
    assert port.request(req("https://a.test/other-page")) is ApprovalDecision.ALLOW
    assert len(asked) == 3  # the last one was not asked
    no = ConsoleApprovalPort(Console(file=io.StringIO()), assume_no=True)
    assert no.request(req("https://b.test/")) is ApprovalDecision.DENY


@pytest.mark.parametrize(
    ("typed", "allowed"),
    [("yes", True), ("Yes.", True), ("ok", True), ("go ahead", True), ("always", True),
     ("no", False), ("", False), ("nope", False)],
)  # fmt: skip
def test_the_ok_box_understands_words(
    monkeypatch: pytest.MonkeyPatch, typed: str, allowed: bool
) -> None:
    from rich.console import Console

    from sentinel.interfaces.cli.ports import ConsoleApprovalPort
    from sentinel.ports import ApprovalDecision, ApprovalRequest

    out = io.StringIO()
    console = Console(file=out)
    # Something that is no answer is asked again, never taken as a yes.
    answers = iter(["hmm", typed])
    monkeypatch.setattr(console, "input", lambda *_a, **_k: next(answers))  # type: ignore[misc]
    ask = ApprovalRequest(
        action="browser_click", target="https://a.test/x", permission="execute", reason="r"
    )
    got = ConsoleApprovalPort(console).request(ask)
    assert got is (ApprovalDecision.ALLOW if allowed else ApprovalDecision.DENY)
    assert "Please answer yes or no" in out.getvalue()


def test_step_marks() -> None:
    from datetime import UTC, datetime

    from rich.console import Console

    from sentinel.interfaces.cli.ports import ConsoleProgressSink
    from sentinel.ports import ProgressEvent

    out = io.StringIO()
    sink = ConsoleProgressSink(Console(file=out, width=200))
    for message, ok in (("Done: opened x", False), ("TimeoutError: y", False), ("Done: z", True)):
        sink.publish(
            ProgressEvent(
                kind="step.finished", message=message, data={"ok": ok}, at=datetime.now(UTC)
            )
        )
    text = out.getvalue()
    # Events without an outcome (older senders) still read plainly.
    assert "page shows problems" in text and "failed: TimeoutError: y" in text
    assert text.splitlines()[0].startswith("! page") and "√ Done" in text


@pytest.mark.parametrize(
    ("typed", "allowed", "added"),
    [
        ("yes , select a society while doing", True, "select a society while doing"),
        ("1, but skip the settle part", True, "skip the settle part"),
        ("ok go ahead please", True, ""),
        ("no, use the QA society", False, "use the QA society"),
        ("don't post a payment", False, "don't post a payment"),
        ("go to bills first", False, "go to bills first"),
        ("no thanks", False, ""),
    ],
)
def test_the_ok_box_takes_more_words(
    monkeypatch: pytest.MonkeyPatch, typed: str, allowed: bool, added: str
) -> None:
    """28 Dec: "yes , select a society while doing" was answered with "yes or no"."""
    from rich.console import Console

    from sentinel.interfaces.cli.ports import ConsoleApprovalPort
    from sentinel.ports import ApprovalDecision, ApprovalRequest

    console = Console(file=io.StringIO())
    monkeypatch.setattr(console, "input", lambda *_a, **_k: typed)
    ask = ApprovalRequest(action="task", target="t", permission="review")
    got = ConsoleApprovalPort(console).request(ask)
    assert got is (ApprovalDecision.ALLOW if allowed else ApprovalDecision.DENY)
    assert ask.added == added


def test_ctrl_c_at_a_question_is_a_no(monkeypatch: pytest.MonkeyPatch) -> None:
    from rich.console import Console

    from sentinel.interfaces.cli.ports import ASKING, ConsoleApprovalPort
    from sentinel.ports import ApprovalDecision, ApprovalRequest

    def gone(*_a: object, **_k: object) -> str:
        raise EOFError

    console = Console(file=io.StringIO())
    monkeypatch.setattr(console, "input", gone)
    port = ConsoleApprovalPort(console)
    ask = ApprovalRequest(action="task", target="t", permission="review")
    assert port.request(ask) is ApprovalDecision.DENY
    assert port.ask("Which society?") is None and not ASKING.is_set()
