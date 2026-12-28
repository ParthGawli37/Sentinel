"""Stop, go on, correct, answer: working with a person while the work is going on (ADR-061).

What a person says around a piece of work is read here, without a model: whether a "yes"
came with more words, whether "continue" means the work that was stopped, and whether a
message typed during a run stops it.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from pathlib import Path

from pydantic import BaseModel, ValidationError

from sentinel.ports.contracts import (
    ApprovalDecision,
    ApprovalPort,
    ApprovalRequest,
    ProgressEvent,
    ProgressSink,
)
from sentinel.runtime.cancellation import CancellationToken

# -- a yes or a no with more words ------------------------------------------------------
_YES = re.compile(
    r"^\W*(?:1\b(?!\s*\w+\s+more)|yes|yeah|yep|yup|ya|y|ok(?:ay)?|sure|do\s+it|"
    r"go\s+ahead|go(?!\s+(?:to|back|through|into|for)\b)|start(?:\s+it|\s+now)?(?!\s+(?:with|from|at)\b))"
    r"(?=\W|$)(?P<more>.*)$",
    re.IGNORECASE | re.DOTALL,
)
_NO = re.compile(
    r"^\W*(?:2|no|nope|nah|n|cancel|stop)(?=\W|$)(?P<more>.*)$", re.IGNORECASE | re.DOTALL
)
_JOIN = re.compile(r"^(?:\W|\b(?:but|and|also|then|please|pls|plz|just)\b)+", re.IGNORECASE)
_NOTHING_MORE = re.compile(
    r"^\W*(?:(?:yes|yeah|ok(?:ay)?|sure|go|ahead|start|do|it|that|this|now|please|pls|thanks|"
    r"thank|you|no|not|later|don'?t|run|stop|cancel|for|one|time)\b\W*)*$",
    re.IGNORECASE,
)


def yes_or_no(text: str) -> tuple[bool | None, str]:
    """Yes (True), no (False) or neither (None), and what the person said on top of it:
    "yes, select a society while doing" -> (True, "select a society while doing")."""
    text = " ".join(text.split())
    for said, pattern in ((True, _YES), (False, _NO)):
        if m := pattern.match(text):
            more = _JOIN.sub("", m.group("more")).strip()
            return said, "" if _NOTHING_MORE.match(more) else more
    return None, text


# -- go on with what was stopped ----------------------------------------------------------
_GO_ON = (
    r"(?:continue|resume|carry\s+on|keep\s+going|go\s+on|proceed)"
    r"(?:\s+(?:with|from|where|the|that|this|it|you|we|i|your|my|was|were|left|off|stopped|last|"
    r"same|autopilot|hands-?off|run|task|test|testing|work|job|there|here|again|now|please))*"
)
_FIRST = re.compile(
    r"^\W*(?:(?:ok(?:ay)?|yes|now|please|pls|so|then|and|you\s+can)\W+)*" + _GO_ON
    + r"(?=\W|$)(?P<more>.*)$",
    re.IGNORECASE | re.DOTALL,
)  # fmt: skip
_LAST = re.compile(
    r"^(?P<more>.*?)(?:\W+(?:and|then|now|please|so))*\W+" + _GO_ON + r"\W*$",
    re.IGNORECASE | re.DOTALL,
)
# "click continue", "the Continue button": a word on the page, not an order to Sentinel.
_ON_PAGE = re.compile(
    r"\b(?:click|press|tap|hit|push|select|the|a|on|to|not|n't|can't|cannot|don'?t|"
    r"does|did|should|say|says)\W+(?:to\s+)?(?:continue|resume|proceed)\b"
    r"|\b(?:continue|resume|proceed)\s+(?:button|link)\b",
    re.IGNORECASE,
)


def goes_on(text: str) -> str | None:
    """None when the message does not say to go on; else what it says on top ("" for a
    bare "continue"). Only asked while there is stopped work."""
    text = " ".join(text.split())
    if text.startswith("/") or text.endswith("?") or _ON_PAGE.search(text):
        return None
    for pattern in (_FIRST, _LAST):
        if m := pattern.match(text):
            more = _JOIN.sub("", m.group("more")).strip(" ,.;:")
            return "" if _NOTHING_MORE.match(more) else more
    return None


_STOP = re.compile(
    r"^\W*(?:(?:please|pls|ok(?:ay)?|no)\W+)*(?:stop|pause|wait|hold\s+on|cancel|enough|abort)"
    r"(?:\W+(?:it|this|that|now|please|there|here|a\s+(?:minute|moment|second|sec|bit)|the\s+"
    r"(?:run|test|work|task)))*\W*$",
    re.IGNORECASE,
)


def says_stop(text: str) -> bool:
    """ "stop", "wait a moment", "pause the run": typed while Sentinel works."""
    return bool(_STOP.match(text))


_OTHER = re.compile(
    r"^\W*(?:(?:please|pls|ok(?:ay)?|no)\W+)*(?:stop|leave|forget|drop|cancel|abort)\s+"
    r"(?:it|this|that|all|the\s+(?:run|test|work|task|autopilot))"
    r"(?:\s*[,.;:]\s*|\s+(?=(?:and|then|now|instead)\b))"  # not "leave that field empty"
    r"(?:(?:and|then|now|instead|just|please)\b\W*)*(?P<more>\w.*)$",
    re.IGNORECASE | re.DOTALL,
)
_NOT_ASKED = re.compile(
    r"\bnot\s+what\s+i\s+(?:ask|want|said|told|mean)|\bi\s+(?:never|didn'?t|did\s+not)\s+ask"
    r"|\bwrong\s+(?:task|job|work|thing|module|feature)\b",
    re.IGNORECASE,
)


def other_work(text: str) -> str:
    """What to do in place of the running work: "stop this and check Taxes" -> "check
    Taxes"; "that is not what I asked" and a new list of changes to check -> the message
    itself. "" when it only corrects the work ("use the QA society instead")."""
    if change_list(text) is not None:
        return text.strip()
    if m := _OTHER.match(text):
        return m.group("more").strip()
    return text.strip() if _NOT_ASKED.search(text) else ""


# -- what to leave alone -------------------------------------------------------------------
_ASIDE = re.compile(
    r"\b(?:pay\s+(?:very\s+)?(?:little|less|no)\w*(?:\s+attention)?|ignore|"
    r"(?:little|less|low|no)\s+(?:attention|priority|importance|focus)|not\s+important|"
    r"(?:don'?t|do\s+not)\s+(?:worry|care|focus|bother|check|test)|leave\s+out|"
    r"skip|set\s+aside|not\s+now)\b",
    re.IGNORECASE,
)
_PLAIN = re.compile(
    r"^(?:about|after|again|also|attention|because|before|being|below|bug|bugs|cause|check|"
    r"could|developer|error|errors|every|from|have|issue|issues|little|live|main|only|page|"
    r"pages|problem|review|shows|site|sites|staging|test|tests|that|their|them|then|there|"
    r"they|this|those|what|when|where|which|while|will|with|without|without|would|your|"
    r"ignore|skip|less|priority|important|focus|worry|care|bother|leave|now|not|the|and|for|"
    r"are|was|has|ask)$"
)


def _stems(text: str) -> set[str]:
    words = re.findall(r"[a-z]{3,}", text.lower())
    return {w[:6] for w in words if not _PLAIN.match(w)}


def set_aside(said: Sequence[str]) -> Callable[[str], bool]:
    """Whether the person asked to leave a bug or test alone ("the onboarding errors are
    only on staging, pay little attention to that"). ``said``: their messages, oldest
    first; the newest one about a subject counts."""
    talks: list[tuple[set[str], bool]] = []
    for text in said:
        if m := _ASIDE.search(text):
            start = max(text.rfind(c, 0, m.start()) for c in ".!?\n") + 1
            end = re.search(r"[,.;!?\n]|$", text[m.end() :])
            talks.append((_stems(text[start : m.end() + (end.start() if end else 0)]), True))
        else:
            talks.append((_stems(text), False))
    aside_topics = [t for t, aside in talks if aside]

    def aside(item: str) -> bool:
        if not aside_topics:
            return False
        words = _stems(item)
        for topic, out in reversed(talks):
            hit = topic and len(topic & words) >= min(2, len(topic))
            if hit and (out or len(topic) > 1):
                return out
        return False

    return aside


# -- the points of a change list -----------------------------------------------------------
_POINT = re.compile(r"^\s*(?:\d{1,2}[.)]|[-*\u2022])\s+(?P<what>\S.*)$")
_CHECK = re.compile(r"\b(?:check|test|verify|validate|look\s+into|try|ready|review)\b", re.I)
_ORDER = re.compile(
    r"^(?:open|go\s+to|click|tap|press|log\s*-?\s*in|sign\s*-?\s*in|select|pick|choose|type|"
    r"enter|fill|search|navigate|visit|scroll|upload|submit|save)\b",
    re.IGNORECASE,
)


def change_list(text: str) -> tuple[str, list[str]] | None:
    """A message from a developer that lists what was built ("ready on staging, please
    check. Done: 1. ... 7. ..."): its first line and every point, whole. None for anything
    else, also for a list of steps to do ("1. Open Bills 2. Click ...")."""
    points: list[str] = []
    before: list[str] = []
    open_ = False
    for line in text.splitlines():
        if m := _POINT.match(line):
            points.append(m.group("what").strip())
            open_ = True
        elif not line.strip():
            open_ = False
        elif open_:  # a long point goes on in the next line
            points[-1] += " " + line.strip()
        elif not points:
            before.append(line.strip())
    orders = sum(bool(_ORDER.match(p)) for p in points)
    if len(points) < 3 or orders * 2 > len(points):
        return None
    if not _CHECK.search(" ".join(before) or text):
        return None
    lead = " ".join(b for b in before if not re.match(r"^(?:done|changes?|fixed)\W*$", b, re.I))
    return lead or "Check the changes", points


def as_parts(points: Sequence[str], most: int) -> list[str]:
    """One check per point; with more points than parts, neighbours share one."""
    size = -(-len(points) // most)
    groups = [points[i : i + size] for i in range(0, len(points), size)]
    return ["Check that this is true: " + " / ".join(g) for g in groups]


# -- the work itself ------------------------------------------------------------------------
class Work(BaseModel):
    """What Sentinel is doing or was stopped in, so "continue" can go on with it."""

    command: str = ""  # the command that goes on with it; "" for a task
    instruction: str = ""
    role: str = ""
    said: str = ""
    task_id: str = ""
    done: list[str] = []  # what earlier rounds of it did
    changes: list[str] = []  # what the person corrected on the way
    unfinished: bool = False  # it ended by itself without getting there


_WORK = "current-work.json"


def save_work(root: Path, work: Work | None) -> None:
    """Kept in the project's folder, so a closed window loses nothing."""
    if work is None:
        (root / _WORK).unlink(missing_ok=True)
        return
    root.mkdir(parents=True, exist_ok=True)
    (root / _WORK).write_text(work.model_dump_json(indent=1), encoding="utf-8")


def load_work(root: Path) -> Work | None:
    try:
        return Work.model_validate_json((root / _WORK).read_text(encoding="utf-8"))
    except (OSError, ValidationError):
        return None


RESUME_PROMPT = """You go on with work that was stopped. The task:
{task}

Done before the stop (do not do it again unless what the person says now asks for it):
{done}

{changes}The browser starts fresh, the login is kept: go back to where it was, then do what is
left."""


class Listening:
    """An approval port that keeps what the person adds to a yes or a no. Words with a yes
    steer the work; words with a no to a plan change it, and it is asked again."""

    def __init__(
        self, inner: ApprovalPort, cancel: CancellationToken, heard: Callable[[str], str]
    ) -> None:
        """``heard`` keeps the words in the chat and returns them with passwords hidden."""
        self._inner = inner
        self._cancel = cancel
        self._heard = heard

    def request(self, request: ApprovalRequest) -> ApprovalDecision:
        changes: list[str] = []
        detail = request.detail
        while True:
            request = request.model_copy(update={"added": ""})
            answer = self._inner.request(request)
            added = self._heard(request.added) if request.added.strip() else ""
            if added:
                changes.append(added)
            if answer is ApprovalDecision.ALLOW or not added or request.permission != "review":
                break
            request.detail = "\n".join(
                [detail or request.target, *(f"Your change: {c}" for c in changes)]
            )
        if answer is ApprovalDecision.ALLOW or request.permission != "review":
            for change in changes:
                self._cancel.say(change)
        return answer

    @property
    def ask(self) -> Callable[[str], str | None] | None:
        """Ask in the middle of the work; None when nobody is there to answer."""
        inner = getattr(self._inner, "ask", None)
        if inner is None:
            return None

        def ask(question: str) -> str | None:
            answer = inner(question)
            return self._heard(answer) if isinstance(answer, str) and answer.strip() else None

        return ask


class Gate:
    """Lets events through until it is closed: a model that answers after the person
    stopped must not write on the screen."""

    def __init__(self, sink: ProgressSink) -> None:
        self._sink = sink
        self.closed = False

    def publish(self, event: ProgressEvent) -> None:
        if not self.closed:
            self._sink.publish(event)
