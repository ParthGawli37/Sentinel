"""What does the person, a tester, want done? (ADR-056)

The fast chat model picks between talking and working. When it only talks although the
message was an order ("learn everything about this site"), a second, short question goes
to the powerful model. The plainest order of all, to learn the whole app, needs no model.
"""

from __future__ import annotations

import re

from sentinel.services.typeahead import spelled_right

# What testers say, and the job it means. Used by the chat prompt and by READ_PROMPT.
QA_TERMS = """- learn, study, understand, explore, get to know the app or a module: "explore".
  The area is spelled as in the app's menu: name the pages their words mean ("accounts" may
  be the money pages); empty for the whole app.
- write, make or prepare test cases or scenarios (positive, negative, edge): "qa".
- test, check, try or validate a page, feature or flow now: "task". The instruction says
  what to do and what must be true: the main flow first, then wrong, empty and limit
  values when they ask for negative, boundary or full testing.
- test a whole module properly, work with several separate parts, "make a plan to test X",
  "how would you test X here": "plan". It is talked over before anything runs.
- smoke test, "is the build OK", "does it work": "investigate" (look-only, main pages).
- sanity test: "task" on just the area they name, after a change.
- regression, "run everything again": "command" /runall when there are test cases;
  "run TC-02" is /runcases TC-02.
- retest, verify a fix, "is it fixed": "recheck" with the bug's code, or "all".
- exploratory or ad hoc testing of an area, "find bugs in X": "task" that works through
  that area looking for defects.
- role or access testing ("what can a tenant open"): "investigate" with that "role".
- write a bug report from what they tell, how severe a bug is, what to test first from a list
  of changes, what to retest or leave out, questions on a requirement, a daily status, values
  to try, code or a script, a query, a command, an error to explain, a message: these are
  words, so talk. Give the finished text at once, never a job."""

READ_PROMPT = """You read one message that a software tester typed to Sentinel, a QA agent that
works in a real browser. Decide what they want DONE. Reply with ONE JSON object only.

{terms}

The objects:
{{"type": "explore", "area": "module names, or empty for the whole app", "role": ""}}
{{"type": "qa", "area": "what to write test cases for"}}
{{"type": "task", "instruction": "the steps and what must be true", "role": ""}}
{{"type": "plan", "title": "the goal", "steps": ["2 to 5 parts, each checked on its own"],
  "leave_out": "", "assume": "", "role": ""}}
{{"type": "investigate", "role": ""}}
{{"type": "recheck", "finding": "BUG-01 or all"}}
{{"type": "command", "command": "/runall"}} (or /runcases TC-.., /findings, /cases,
  /workflows, /report, /summary, /guide, /export excel, /testplan)
{{"type": "talk"}} when they want words, not work: a question, an opinion, a fact they
  tell you, or an order that cannot be started without one missing detail.

Rules: the work is what their words say, never more. An order to do something in the app
is never "talk" because records about it exist: they want it done now. Put a role in
"role" only when they name one, spelled as in the list. Understand bad spelling.

App: {project}
Saved roles: {roles}
Who uses the app: {people}
Menu of the app: {menu}
Test cases saved: {cases}
Open bugs: {bugs}
Just before this message:
{before}

The message: {text}"""

_LEAD = re.compile(
    r"^\W*(?:(?:ok(?:ay)?|hey|hi|hello|sentinel|now|then|so|and|also|first|please|pls|plz|kindly|"
    r"just|go\s+ahead(?:\s+and)?|go\s+and|(?:can|could|will|would)\s+(?:you|u)|let'?s|let\s+us|"
    r"you\s+(?:should|must|need\s+to|have\s+to)|we\s+(?:should|must|need\s+to|have\s+to)|"
    r"i\s+(?:want|need|would\s+like|'?d\s+like)(?:\s+(?:you|u))?(?:\s+to)?|"
    r"start(?:\s+(?:to|with|by))?|begin(?:\s+(?:to|with|by))?|try\s+to|help\s+me(?:\s+to)?)\b\W*)+",
    re.IGNORECASE,
)
_ASKED_POLITELY = re.compile(r"\b(?:can|could|will|would)\s+(?:you|u)\b", re.IGNORECASE)
_WORK = re.compile(
    r"^(?:re-?)?(?:test|check|verify|validat|confirm|learn|explor|stud[yi]|understand|discover|"
    r"get\s+to\s+know|find|look|search|hunt|cover|run|execut|perform|do\b|doing|carry\s+out|"
    r"writ|creat|generat|prepar|mak|build|design|draft|try|go\s+(?:through|over|to|and)|"
    r"walk\s+through|analy[sz]|review|inspect|investigat|audit|examin|map|scan|crawl|navigat|"
    r"visit|open|break|automat|figure\s+out|start|use)\w*\b",
    re.IGNORECASE,
)
_KIND_OF_TEST = re.compile(
    r"\b(?:smoke|sanity|regression|negative|positive|boundary|exploratory|functional|ad-?\s?hoc|"
    r"end[\s-]to[\s-]end|e2e|ui|usability|compatibility|integration|system|full|complete)\s+"
    r"(?:tests?|testing|checks?|pass|round)\b",
    re.IGNORECASE,
)
_ASKS = re.compile(
    r"^\W*(?:what|which|who|whom|whose|when|where|why|how|is|are|was|were|does|do\s+(?:you|we|i)|"
    r"did|do\s+not|don'?t|never|stop|has|have|should|shall|tell|explain|describe|define|difference)\b",
    re.IGNORECASE,
)


def is_order(text: str) -> bool:
    """Whether a message tells Sentinel to do some work, however it is spelled. A wrong
    yes only costs a second look; it never starts anything."""
    if text.startswith("/"):
        return False
    said = " ".join(spelled_right(text).split())
    if _ASKS.match(said) or (said.endswith("?") and not _ASKED_POLITELY.search(said)):
        return False
    rest = _LEAD.sub("", said)
    return bool(_WORK.match(rest) or _KIND_OF_TEST.search(rest)) and not _ASKS.match(rest)


_USERS = r"(?:customers?|users?|clients?|user\s+groups?|kinds?\s+of\s+(?:people|users?))"
_PEOPLE = re.compile(
    rf"\b(?:we|it|app|site|product)\s+(?:have|has|serves?)\s+(?:\w+\s+){{0,3}}{_USERS}\s*"
    rf"(?:[,:;-]|\bare\b)|\b(?:our|main|final|end|real|the)\s+(?:\w+\s+)?{_USERS}\s+are\b"
    r"|\b(?:app|site|product|it|this)\s+is\s+used\s+by\b",
    re.IGNORECASE,
)


def people_said(text: str) -> str:
    """The message when it tells who uses the app ("we have two customers, the residents
    and the society staff"), else ""."""
    said = " ".join(text.split())
    if said.startswith("/") or said.endswith("?") or not _PEOPLE.search(said):
        return ""
    return re.sub(r"\s+([,.;:])", r"\1", said)


_LEARN = re.compile(
    r"^(?:learn|stud(?:y|ying)|explore?|exploring|learning|understand|discover|get\s+to\s+know|"
    r"figure\s+out|map)\b",
    re.IGNORECASE,
)
_WHOLE = re.compile(
    r"\b(?:everything|site|website|app|application|software|system|portal|platform|menus?|"
    r"modules|pages|(?:every|each|all)\s+(?:the\s+)?(?:single\s+)?(?:features?|roles?|screens?))\b",
    re.IGNORECASE,
)
# Every word an order to learn the whole app is made of; any other word narrows or adds to it.
_LEARN_WORDS = frozenset(
    re.findall(
        r"\w+",
        """
learn learning study studying explore exploring understand discover get to know figure out map
everything every thing all about this that the our my a an it its site website web app
application software system portal platform whole full entire complete completely fully properly
deeply detail details in of on and or how what works work working is does do done people person
user users customer customers they use uses used using page pages module modules menu menus
single every role roles when why purpose
feature features screen screens section sections tab tabs navigation each part parts from start
end by yourself own your for me as well also with to flow flows workflow workflows first now
please
""",
    )
)


def learn_all(text: str) -> bool:
    """An order to learn the whole app: "learn every thing about this site how it works and
    how people use this". Anything narrower ("learn the Bills module") is not."""
    if text.startswith("/") or not is_order(text):
        return False
    rest = _LEAD.sub("", " ".join(spelled_right(text).lower().split()))
    rest = re.sub(r"\bevery\s+thing\b", "everything", rest)
    words = re.findall(r"[a-z]+", rest)
    return bool(_LEARN.match(rest) and _WHOLE.search(rest)) and _LEARN_WORDS.issuperset(words)
