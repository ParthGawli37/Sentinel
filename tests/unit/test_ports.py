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
