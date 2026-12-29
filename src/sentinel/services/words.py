"""Plain words for Sentinel's own jobs (plan-qa-brain B1, ADR-037).

Nobody has to remember a /command: a short request in words is matched here, without
the model, to the job it means. What is not matched here goes to the model, which can
still pick a job (the "command" intent). The /commands stay as hidden shortcuts.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import NamedTuple

from sentinel.reporting.bugs import bug_code, bug_number

_ID = r"(?:(?:fd|task)_[0-9a-f]{6,}|bug[\s#-]*\d+)"
_PROVIDER = r"(?P<provider>nvidia|nim|groq|open\s?router)"
_BUGS = r"(?:bugs|findings|defects|issues)"
_ALL = (
    rf"(?:them(?:\s+all)?|(?:all\s+)?(?:of\s+)?(?:the\s+|these\s+|those\s+|my\s+)?(?:open\s+)?"
    rf"{_BUGS})"
)
_CASES = r"TC-\d+(?:\s*(?:,|and|&|\s)\s*TC-\d+)*"


def _one(pattern: str) -> re.Pattern[str]:
    return re.compile(
        rf"^\s*(?:please\s+|pls\s+|can\s+you\s+|could\s+you\s+)?{pattern}[\s.!]*$", re.I
    )


# (pattern, command). A command may use the groups of its pattern: {id}, {cases}.
_ROUTES: list[tuple[re.Pattern[str], str]] = [
    (
        _one(r"(?:help|what\s+can\s+you\s+do\??|how\s+do\s+i\s+use\s+(?:you|this|sentinel)\??)"),
        "/help",
    ),
    (
        _one(
            r"(?:(?:start|open|begin)\s+)?(?:a\s+)?(?:new|fresh)\s+(?:chat|conversation)|"
            r"(?:clear|end)\s+(?:the|this)\s+(?:chat|conversation)"
        ),
        "/new",
    ),
    (_one(r"(?:bye|goodbye|exit|quit|close\s+sentinel|i'?m\s+done)"), "/exit"),
    (
        _one(
            r"(?:what|which|list|show)(?:\s+me)?\s+(?:are\s+)?(?:my\s+|the\s+)?projects"
            r"(?:\s+do\s+i\s+have)?\??"
        ),
        "/projects",
    ),
    (_one(r"(?:start|open)\s+the\s+(?:practice|demo|built-?in)\s+site"), "/demo"),
    (
        _one(
            r"(?:what\s+ran\s+(?:lately|recently|today)|(?:show\s+)?(?:the\s+)?recent\s+runs|"
            r"how\s+did\s+the\s+last\s+run\s+go|last\s+runs?|status)\??"
        ),
        "/status",
    ),
    (
        _one(rf"(?P<id>{_ID})\s+is\s+(?:real|a\s+(?:real\s+)?bug|confirmed|right|correct)"),
        "/verify {id}",
    ),
    (
        _one(rf"(?P<id>{_ID})\s+is\s+(?:not\s+a\s+bug|not\s+real|wrong|a\s+false\s+alarm|fine)"),
        "/reject {id}",
    ),
    (
        _one(rf"(?:re-?check|check|test|try|verify|confirm)\s+(?P<id>{_ID})(?:\s+again)?"),
        "/recheck {id}",
    ),
    (  # "verify them are they bug"
        _one(
            rf"(?:(?:re-?check|verify|confirm)\s+{_ALL}(?:\s+again)?|"
            rf"check\s+(?:all\s+(?:of\s+)?(?:the\s+)?{_BUGS}|the\s+{_BUGS}\s+again))"
            r"(?:\s*,?\s*(?:if\s+)?(?:are\s+they|they\s+are)(?:\s+(?:really|real|actual))*"
            r"(?:\s+bugs?)?)?\??|"
            r"(?:check|see|verify)\s+(?:if|whether)\s+(?:they|these|those)\s+are"
            r"(?:\s+(?:really|real|actual))*(?:\s+bugs?)?\??|"
            r"are\s+(?:they|these|those)\s+(?:real|really|actual)(?:\s+bugs?)?\??"
        ),
        "/recheck all",
    ),
    (
        re.compile(
            r"^\s*(?:please\s+|pls\s+|can\s+you\s+|could\s+you\s+|now\s+)*fix\s+"
            rf"(?:(?:all|the|these|those|my|of|open)\s+)*(?:bugs?|{_BUGS}|{_ID})\b",
            re.IGNORECASE,
        ),
        "/fix",
    ),
    (
        _one(rf"(?P<id>{_ID})\s+is\s+(?:the\s+)?same\s+(?:bug\s+)?as\s+(?P<other>{_ID})"),
        "/same {id} {other}",
    ),
    (
        _one(
            rf"(?:(?:make|set|mark|rate)\s+)?(?P<id>{_ID})\s+(?:(?:is|as|to)\s+)?(?:only\s+)?"
            r"(?P<level>critical|high|medium|low)(?:\s+(?:severity|priority))?"
        ),
        "/severity {id} {level}",
    ),
    (
        _one(
            r"(?:what\s+(?:did\s+you\s+note|(?:have\s+you|you(?:'?ve|\s+have))\s+noted)"
            r"(?:\s+(?:down|so\s+far))*|(?:show|list|read)(?:\s+me)?\s+(?:the|your|my|our)\s+notes|"
            r"what\s+are\s+(?:the|your|my|our)\s+notes)\??"
        ),
        "/notes",
    ),
    (_one(r"(?:forget|remove|delete|drop)\s+note\s+#?(?P<note>\d+)"), "/notes forget {note}"),
    (
        _one(r"(?:forget|remove|delete|clear)\s+(?:all\s+(?:of\s+)?)?(?:the|your|my|our)\s+notes"),
        "/notes forget all",
    ),
    (_one(r"what\s+(?:did|have)\s+we\s+agreed?(?:\s+on)?\??"), "/agreed"),
    (
        _one(r"forget\s+(?:what\s+we\s+agreed(?:\s+on)?|our\s+agreements?)"),
        "/agreed forget",
    ),
    (
        _one(
            r"(?:what|which|show|list)(?:\s+me)?\s+(?:the\s+)?(?:bugs|findings|defects|issues)"
            r"(?:\s+(?:did\s+you\s+find|have\s+you\s+found|found|are\s+open))?"
            r"(?:\s+(?:by|in|with|sorted\s+by)\s+(?:order\s+of\s+)?(?:severity|priority)"
            r"(?:\s+order)?)?\??"
        ),
        "/findings",
    ),
    (
        _one(r"(?:make|build|create|give\s+me|show\s+me)\s+(?:the\s+|a\s+)?(?:run\s+)?report"),
        "/report",
    ),
    (
        _one(
            r"(?:make|build|give\s+me|show\s+me|open)?\s*(?:the\s+)?(?:project\s+)?summary"
            r"(?:\s+page)?"
        ),
        "/summary",
    ),
    (_one(r"(?:show|list|what\s+are)(?:\s+me)?\s+(?:the\s+|my\s+)?(?:test\s+)?cases\??"), "/cases"),
    (
        _one(
            r"(?:show|list)(?:\s+me)?\s+(?:(?:the|all|every|all\s+the)\s+)?steps?"
            r"(?:\s+of\s+(?:(?:the|all|every|all\s+the)\s+)?(?:test\s+)?cases?)?\??"
        ),
        "/cases steps",
    ),
    (
        _one(
            r"approve\s+(?:them(?:\s+all)?|all|everything|all\s+(?:the\s+)?(?:test\s+)?cases|the\s+cases)"
        ),
        "/approve all",
    ),
    (_one(rf"approve\s+(?P<cases>{_CASES})"), "/approve {cases}"),
    (_one(r"run\s+(?:all\s+(?:the\s+)?(?:test\s+)?cases|everything|all\s+of\s+them)"), "/runall"),
    (_one(rf"(?:run|re-?run)\s+(?P<cases>{_CASES})"), "/runcases {cases}"),
    (
        _one(
            r"(?:what|which)\s+(?:workflows\s+)?(?:have\s+you|did\s+you)\s+(?:learn(?:ed|t)?|"
            r"write\s+down|written(?:\s+down)?)\??|(?:show\s+)?(?:me\s+)?(?:the\s+)?workflows"
        ),
        "/workflows",
    ),
    (
        _one(r"what\s+(?:should\s+i|to|do\s+i)\s+test\s+(?:next|now)\??|(?:any\s+)?suggestions\??"),
        "/suggest",
    ),
    (
        _one(
            r"(?:which|what)\s+models\s+(?:are\s+you\s+using|do\s+you\s+use)\??|"
            r"(?:show\s+)?(?:the\s+)?models"
        ),
        "/models",
    ),
    (
        _one(rf"(?:remove|delete|forget)\s+(?:the\s+|my\s+)?{_PROVIDER}\s+(?:api\s+)?key"),
        "/keys remove {provider}",
    ),
    (
        _one(
            r"(?:add|save|set(?:\s+up)?|setup|change|update|enter|replace)\s+"
            rf"(?:(?:the|my|a|an|new|another)\s+)*{_PROVIDER}\s+(?:api\s+)?keys?"
        ),
        "/keys {provider}",
    ),
    (
        _one(
            r"(?:add|save|set(?:\s+up)?|setup|change|update|enter)\s+"
            r"(?:(?:the|my|a|an|new|another)\s+)*api\s+keys?"
        ),
        "/keys add",
    ),
    (
        _one(
            r"(?:which|what|show|list)(?:\s+me)?\s+(?:the\s+|my\s+)?(?:api\s+)?keys"
            r"(?:\s+(?:are\s+(?:set\s+up|saved|there)|do\s+(?:i|you)\s+have))?\??"
        ),
        "/keys",
    ),
    (_one(r"(?:turn\s+on|start)\s+(?:the\s+)?(?:detailed|debug)\s+logs?(?:ging)?"), "/debug on"),
    (_one(r"(?:turn\s+off|stop)\s+(?:the\s+)?(?:detailed|debug)\s+logs?(?:ging)?"), "/debug off"),
    (  # not "open settings": that can be a page of the site under test
        _one(
            r"(?:settings(?:\s+mode)?|(?:open|show|change|go\s+to|switch\s+to)(?:\s+me)?\s+"
            r"(?:(?:the\s+)?settings\s+mode|(?:your|sentinel(?:'?s)?)\s+settings))"
        ),
        "/settings",
    ),
    (_one(r"open\s+(?:the\s+|your\s+)?logs?\s+folder"), "/logs open"),
    (_one(r"(?:show|open)\s+(?:me\s+)?(?:the\s+|your\s+)?logs?"), "/logs"),
    (_one(r"(?:show|turn\s+on)\s+(?:the\s+)?technical\s+(?:details|view)"), "/details on"),
    (_one(r"(?:hide|turn\s+off)\s+(?:the\s+)?technical\s+(?:details|view)"), "/details off"),
    (
        _one(
            r"(?:continue|resume|go\s+on|carry\s+on)\s+(?:the\s+)?(?:autopilot|autonomous|"
            r"hands-?off)(?:\s+run)?"
        ),
        "/auto resume",
    ),
]

# Sentinel's own Android phone, or another device (ADR-048).
_OWN_PHONE = (
    r"(?:the\s+|your\s+(?:own\s+)?|sentinel(?:'?s)?\s+(?:own\s+)?)?(?:(?:built-?\s?in|android)\s+)*"
    r"(?:phone|emulator)"
)
_ROUTES.extend(
    [
        (
            _one(
                rf"(?:use|switch\s+to|set\s*up|install|open|start|go\s+back\s+to)\s+{_OWN_PHONE}(?:\s+again)?"
            ),
            "/phone built-in",
        ),
        (
            _one(
                r"(?:use|switch\s+to|test\s+on)\s+my\s+(?:own\s+|real\s+|android\s+)*"
                r"(?:phone|mobile|device)(?:\s+instead)?"
            ),
            "/phone phone",
        ),
        (
            _one(r"(?:use|switch\s+to|go\s+back\s+to)\s+blue\s?stacks?(?:\s+instead)?"),
            "/phone bluestacks",
        ),
        (_one(rf"show(?:\s+me)?\s+{_OWN_PHONE}(?:\s+window)?"), "/phone show"),
        (_one(rf"(?:hide|don'?t\s+show)\s+{_OWN_PHONE}(?:\s+window)?"), "/phone hide"),
        (_one(rf"(?:close|stop|turn\s+off)\s+{_OWN_PHONE}"), "/phone close"),
        (
            _one(
                r"(?:start\s+(?:with|on)\s+|use\s+|give\s+me\s+)?a\s+(?:fresh|clean|new)\s+"
                rf"(?:android\s+)?(?:phone|emulator)|(?:reset|wipe|clean)\s+{_OWN_PHONE}"
            ),
            "/phone fresh",
        ),
        (_one(rf"(?:remove|delete|uninstall)\s+{_OWN_PHONE}"), "/phone remove"),
    ]
)

_ROUTES.append(
    (
        _one(
            r"(?:what\s+can\s+you\s+(?:control|reach|see|use|access)"
            r"(?:\s+(?:here|now|right\s+now))?|where\s+are\s+(?:we|you)"
            r"|what(?:'s|\s+is)\s+(?:set\s+up|connected|available)"
            r"|what\s+do\s+you\s+have\s+access\s+to|(?:your\s+)?surroundings)\??"
        ),
        "/around",
    )
)

_OPEN = re.compile(
    r"^\s*(?:open|switch\s+to|go\s+to|use)\s+(?:the\s+)?(?:project\s+)?(?P<name>[\w.\- ]+?)"
    r"(?:\s+project)?[\s.!]*$",
    re.IGNORECASE,
)


# The person's own test framework (ADR-051): said with one of these words, so "run the
# smoke suite" stays Sentinel's own suite.
_OWN = r"(?:automation|automated|selenium|testng|framework)"
_CONNECT = re.compile(
    rf"^\s*(?:please\s+)?(?:(?:connect|use|add|link)\s+(?:to\s+)?|here\s+is\s+)?"
    rf"(?:my\s+|the\s+|our\s+)?(?:\w+\s+)?{_OWN}(?:\s+(?:test\s+)?(?:framework|project|folder|tests?))?"
    r"(?:\s+(?:is|at|in|from|here|folder)|\s*:)*\s+"
    r"(?P<path>\"[^\"]+\"|'[^']+'|(?:[A-Za-z]:[\\/]|~?/|\\\\).+?)\s*$",
    re.IGNORECASE,
)
_RUN_OWN = re.compile(
    r"^\s*(?:please\s+|can\s+you\s+|now\s+)?(?:re-?run|run|start|execute)\s+(?P<what>.+)$", re.I
)
_OWN_FILLER = re.compile(
    rf"\b(?:my|the|our|all|of|in|from|with|again|please|only|just|tests?|suites?|cases|{_OWN[3:-1]})\b",
    re.IGNORECASE,
)
_OWN_RESULTS = _one(
    rf"(?:how\s+did\s+(?:the\s+|my\s+)?(?:last\s+)?{_OWN}(?:\s+(?:tests?|run|suite))?\s+go|"
    rf"(?:show|what\s+(?:are|were))(?:\s+me)?\s+(?:the\s+|my\s+)?(?:last\s+)?{_OWN}(?:\s+(?:tests?|run))?"
    r"\s+results?)\??"
)
_OWN_SUITES = _one(
    rf"(?:what|which|show|list)(?:\s+me)?\s+(?:the\s+|my\s+)?(?:{_OWN}\s+)?(?:suites|tests)"
    rf"(?:\s+(?:does|are\s+in|in|of))?(?:\s+(?:the|my)\s+{_OWN}(?:\s+(?:have|has))?)?\??"
)


def _own_framework(text: str) -> str:
    """The /automation command a sentence about the person's own framework means, or ""."""
    if m := _CONNECT.match(text):
        return f"/automation connect {m.group('path')}"
    if not re.search(rf"\b{_OWN}\b", text, re.IGNORECASE):
        return ""
    if _OWN_RESULTS.match(text):
        return "/automation results"
    if _OWN_SUITES.match(text):
        return "/automation"
    m = _RUN_OWN.match(text)
    if not m or len(text.split()) > 14 or re.search(r"[,;\n]|\b(?:then|and)\b", text):
        return ""
    what, _, role = re.sub(r"\s+as\s+", "\n", m.group("what"), flags=re.I).partition("\n")
    suite = "-".join(_OWN_FILLER.sub(" ", what).strip(" .!?").split())
    who = _OWN_FILLER.sub(" ", role).strip(" .!?") if role else ""
    if not suite:
        return "/automation"  # which one? shows the suites
    return f"/automation run {suite}" + (f" as {' '.join(who.split())}" if who else "")


# "write the test plan", also with the facts in the same breath ("... for Bills, Meera approves").
_PLAN = re.compile(
    r"^\W*(?:(?:ok(?:ay)?|now|then|please|pls|can\s+you|could\s+you|i\s+(?:want|need)(?:\s+you)?(?:\s+to)?|"
    r"let'?s|just)\W+)*(?:(?:write|make|create|prepare|generate|draft|build|do|give\s+me|update|"
    r"redo|rewrite)\s+)?(?:(?:me|up|the|a|an|our|my|new|full|proper|professional)\s+)*"
    r"test\s*-?\s*plan\b(?!\s+(?:page|module|menu|screen|button|tab|form|feature|field))",
    re.IGNORECASE,
)
_PLAN_VERB = re.compile(
    r"\b(?:write|make|create|prepare|generate|draft|build|give|update|redo|rewrite|want|need)\b",
    re.IGNORECASE,
)
# "Test plan for the site": the name of the document alone is an order for it too.
_PLAN_NAME = re.compile(
    r"^\W*(?:(?:ok(?:ay)?|now|please|the|a|full|new)\s+)*test\s*-?\s*plan(?:\s+(?:document|doc|please|now))*"
    r"(?:\s+(?:for|of|on)\s+(?!(?:.*\s)?(?:is|are|was|were|has|looks?)\b)[\w\s'&-]{1,60})?\s*[.!]*$",
    re.IGNORECASE,
)
_PLAN_NOW = re.compile(
    r"^\W*just\b|\bwithout\s+(?:asking|(?:any\s+)?questions)\b|\bno\s+questions\b", re.IGNORECASE
)
_WRITE_IT = re.compile(
    r"^\W*(?:(?:ok(?:ay)?|please|no)\W+)*(?:just\s+write\s+(?:it|the\s+(?:test\s+)?plan))\W*"
    r"(?:now|anyway)?\W*$",
    re.IGNORECASE,
)


def plan_command(text: str) -> str:
    """The /testplan a message asks for, or "" when it asks for something else."""
    text = text.strip()
    if _WRITE_IT.match(text):
        return "/testplan now"
    if _PLAN_NAME.match(text):
        return "/testplan"
    m = _PLAN.match(text)
    if not m or not _PLAN_VERB.search(m.group(0)) or re.search(r"\bthen\b", text[m.end() :]):
        return ""  # with more to do after it, the model reads the whole message
    if text.endswith("?") and not re.match(r"^\W*(?:can|could)\s+you\b", text, re.IGNORECASE):
        return ""
    return "/testplan now" if _PLAN_NOW.search(text) else "/testplan"


# "what features should we add or improve?", "recommend new features for Bills" (ADR-053).
_FEATURE = r"(?:features?|improvements?|enhancements?|functionalit(?:y|ies))"
_RECOMMEND = re.compile(
    rf"\b(?:what|which)\s+(?:\w+\s+){{0,2}}{_FEATURE}\b.*\b(?:add|added|improved?|need(?:ed)?|"
    r"missing|recommend|suggest|build|update)\b"
    rf"|\b(?:recommend|suggest|propose)\s+(?:\w+\s+){{0,4}}{_FEATURE}\b"
    r"|\bwhat\s+(?:should|can|could|would)\s+(?:we|i|they|you|be)\s+(?:\w+\s+)?(?:add(?:ed)?|improved?)\b"
    r"|\b(?:analy[sz]e|review|study)\s+(?:the|this|my|our)\s+(?:app|software|site|website|product)\b"
    rf".*\b(?:recommend|suggest|improve|{_FEATURE})\b"
    r"|^\W*(?:(?:any|some|new|more|please|give\s+me|show\s+me|list|i\s+(?:want|need)|do\s+you\s+have)\s+)*"
    rf"(?:(?:ideas?|suggestions?|recommendations?)\s+(?:for|to|on|of)\s+(?:\w+\s+){{0,3}}"
    rf"(?:{_FEATURE}|improve|add)|(?:new\s+)?feature\s+(?:ideas?|suggestions?|recommendations?))\b"
    r"|\bhow\s+(?:can|could|should|do|would)\s+(?:we|i|they|you)\s+(?:improve|make\s+.*\bbetter)\b"
    rf"|\blist\s+(?:of\s+)?(?:the\s+|new\s+)?{_FEATURE}\s+(?:we\s+(?:should|can|could)|to)\s+(?:add|improve)\b"
    r"|\bwhat(?:'s|\s+is)\s+missing\s+(?:in|from)\s+(?:the|this|my|our)\s+"
    r"(?:app|software|site|website|product)\b",
    re.IGNORECASE | re.DOTALL,
)
_ABOUT_TESTS = re.compile(r"\b(?:tests?|testing|cases?|plan|suites?|bugs?)\b", re.IGNORECASE)


def recommend_command(text: str) -> str:
    """ "/recommend ..." when the person asks what to add or improve in the app, else ""."""
    text = " ".join(text.split())
    if text.startswith("/") or _ABOUT_TESTS.search(text) or not _RECOMMEND.search(text):
        return ""
    return f"/recommend {text}"


class IdeaOrder(NamedTuple):
    do: str  # "drop", "only", "keep", "back", "show" or "change"
    numbers: list[int]
    said: str  # the clause, in the person's words


_REC = r"(?:(?:rec|recommendation|number|no\.?|idea)[\s#-]*)?0*\d{1,3}"
_RECS = rf"(?:{_REC}(?:\s*(?:,|and|&|,\s*and)\s*{_REC})*)"
_NEXT = r"(?:drop|remove|keep|bring\s+back|change|for\s+(?:rec|\d)|in\s+rec|rec[\s#-]*\d)"
_CLAUSE = re.compile(
    rf"\s*(?:[;\n]|\.\s+|,?\s*\b(?:and|then)\s+(?={_NEXT})|,\s*(?={_NEXT}))\s*", re.I
)
_ORDERS = [
    ("only", re.compile(rf"^(?:keep\s+only|only\s+keep|only)\s+(?P<n>{_RECS})$", re.I)),
    ("keep", re.compile(rf"^keep\s+(?P<n>{_RECS})$", re.I)),
    ("drop", re.compile(rf"^(?:drop|remove|delete|skip|forget)\s+(?P<n>{_RECS})$", re.I)),
    ("back", re.compile(rf"^bring\s+back\s+(?P<n>{_RECS})$", re.I)),
    (
        "show",
        re.compile(
            rf"^(?:show(?:\s+me)?|explain|why|(?:tell\s+me\s+)?(?:more\s+)?about|details\s+of)\s+"
            rf"(?P<n>{_REC})$",
            re.I,
        ),
    ),
    (
        "change",
        re.compile(
            rf"^(?:(?:for|in|change|update)\s+(?P<n>{_REC})|make\s+(?P<m>{_REC})(?=\s+(?:only|high|"
            r"medium|low))|(?P<r>rec[\s#-]*\d{1,3}))\s*[,:]?\s+\S.*$",
            re.I,
        ),
    ),
]


def idea_orders(text: str, *, shown: bool) -> list[IdeaOrder]:
    """What to do with the recommendations: "drop 3. for 2, only the owner may do it".
    Empty when any part means something else. ``shown``: the list was on screen, so a bare
    number means a recommendation; otherwise it has to say REC."""
    out: list[IdeaOrder] = []
    for clause in _CLAUSE.split(text.strip().rstrip(".!? ")):
        said = re.sub(r"^(?:please|ok(?:ay)?|and|then|now)\W+", "", clause.strip(" ,"), flags=re.I)
        for do, pattern in _ORDERS:
            if m := pattern.match(said):
                named = next(v for v in m.groupdict().values() if v)
                if not shown and not re.search(r"\brec", named, re.IGNORECASE):
                    return []
                out.append(IdeaOrder(do, [int(n) for n in re.findall(r"\d+", named)], said))
                break
        else:
            return []
    return out


_IDEAS_LIST = _one(
    r"(?:show|list|what\s+are|what\s+were)(?:\s+me)?\s+(?:the\s+|your\s+|my\s+)?(?:feature\s+)?"
    r"(?:recommendations|ideas)\??"
)
_IDEAS_DOC = _one(
    r"(?:now\s+)?(?:(?:write|make|create|save|prepare|give\s+me|generate)\s+)?(?:up\s+)?"
    r"(?:the\s+|a\s+|these\s+|those\s+)?(?:(?:feature\s+)?recommendations?|features?)\s+"
    r"(?:document|doc|report|word\s+file)(?:\s+in\s+word)?|"
    r"(?:write|document|save|export)\s+(?:up\s+)?(?:the\s+|these\s+|those\s+|your\s+)?(?:feature\s+)?"
    r"recommendations(?:\s+(?:in|to|as)\s+(?:a\s+)?(?:word(?:\s+file)?|document))?"
)
_THE_DOC = _one(
    r"(?:ok(?:ay)?\W+)?(?:now\s+)?(?:write|make|create|save|prepare|give\s+me)\s+"
    r"(?:it|them|the|a|this)(?:\s+(?:word\s+)?(?:document|doc|file))?(?:\s+(?:now|in\s+word))?"
)


def ideas_command(text: str, *, shown: bool) -> str:
    """The /ideas command behind words about the recommendations, or ""."""
    if _IDEAS_LIST.match(text):
        return "/ideas"
    if _IDEAS_DOC.match(text) or (shown and _THE_DOC.match(text)):
        return "/ideas write"
    return f"/ideas {text}" if idea_orders(text, shown=shown) else ""


def plain_command(text: str, projects: Iterable[str] = ()) -> str:
    """The /command a short request in words means, or "" when it means none.
    ``projects``: the saved project names, for "open saucedemo"."""
    text = text.strip()
    if text.startswith("/"):
        return ""
    if len(text) <= 400 and (own := _own_framework(text)):
        return own
    if not text or len(text) > 120:
        return ""
    for pattern, command in _ROUTES:
        if m := pattern.match(text):
            groups = {k: " ".join(re.split(r"\s*(?:,|and|&)\s*|\s+", v)) for k, v in
                      m.groupdict().items() if v}  # fmt: skip
            for name in ("id", "other"):
                if number := bug_number(groups.get(name, "")):
                    groups[name] = bug_code(number)
            return command.format(**groups)
    if (m := _OPEN.match(text)) and (name := m.group("name").strip().lower()):
        for project in projects:
            if project.lower() == name:
                return f"/open {project}"
    return ""
