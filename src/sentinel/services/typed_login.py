"""Logins typed straight into the chat (ADR-041).

A test login the person types is there to be used: it goes to the OS keyring and the task
goes on. The password itself is swapped for a marker before the text reaches the model,
the history, the logs or the reports (rule 8). Talking about passwords is only talk.
"""

from __future__ import annotations

import re

HIDDEN = "[hidden password, use browser_login]"

_PASSWORD_WORD = r"\b(?:pass(?:word|wd|code)?|pwd|pin)\b"  # noqa: S105 (a pattern)
_PASSWORD = re.compile(
    _PASSWORD_WORD + r"(?:\s*(?P<mark>->|=>|[:=\-])\s*(?P<marked>\S+)"
    r"|\s+is\s+(?P<said>\S+)|(?P<near>(?:\s+\S+){1,4}))",
    re.IGNORECASE,
)
# "wrong password abc123": test data to type, not a login of the person's.
_TEST_DATA = re.compile(
    r"\b(?:wrong|invalid|incorrect|bad|fake|dummy|random|weak|sample|example|another|any)"
    r"\s+(?:\w+\s+)?$",
    re.IGNORECASE,
)
# Plain words that follow "password" when people talk about passwords.
_TALK = re.compile(
    r"^(?:\w+(?:ed|ing|able|ible|ory|ly)|set|kept|there|here|correct|wrong|right|okay|not|"
    r"the|enough|empty|blank|short|long|weak|strong|valid|invalid|incorrect|reset|"
    r"case-sensitive|shown|also|only|always|never|important|must|should|does|error|field|"
    r"test|check|with|what|when|same|different|good|fine|broken|optional|plain|plaintext|"
    r"text|mandatory|down|still|just|very|really|less|more|than|like|part|secure|safe|"
    r"\d{1,3}(?:-\d+)?)$",
    re.IGNORECASE,
)
_NOT_SECRET = re.compile(r"^(?:[A-Za-z]{1,3}-?\d+|(?:fd|task|ev)_\w+|https?:.*)$", re.IGNORECASE)
_USER = re.compile(
    r"\b(?:uid|user\s*-?\s*(?:name|id)?|login\s*-?\s*id|e-?mail|mobile|phone|id)"
    r"(?:\s*[:=\-]\s*|\s+is\s+|\s+)(?P<user>[^\s,;]+)",
    re.IGNORECASE,
)
_EMAIL = re.compile(r"[^\s:=,;]+@[\w-]+\.[\w.-]*\w")
_AFTER_EMAIL = re.compile(r"^\s*(?:/|,|and)?\s*(\S+)")  # "someone@x.test / the-password"
_FILLER = re.compile(
    r"\b(?:use|this|that|these|here|save|add|set|store|for|as|the|an?|my|role|log(?:in|ged)?|"
    r"account|credentials?|is|are|it|its|with|and|please|pls|me|you|in|to|of|on|so|ok|okay|"
    r"hey|uid|user|name|id|e-?mail|mobile|phone|new|test|now|password|pwd|pass|pin)\b",
    re.IGNORECASE,
)


def _bare(word: str) -> str:
    return word.strip(",.;:'\"()")


def _looks_secret(word: str) -> bool:
    """Letters mixed with digits or symbols: not an everyday word."""
    word = _bare(word)
    if len(word) < 4 or _NOT_SECRET.match(word) or HIDDEN.startswith(word):
        return False
    return bool(re.search(r"[A-Za-z]", word) and re.search(r"[\d@#$%^&*_!]", word))


def find_password(text: str) -> str:
    """The password a message gives away, or '' when it only talks about passwords
    ("the right password is enough", "password must be 8 characters")."""
    for m in _PASSWORD.finditer(text):
        if _TEST_DATA.search(text[: m.start()]):
            continue
        if near := m.group("near"):
            words = near.split()
            if _bare(words[0]).isdigit() and len(_bare(words[0])) >= 4:
                return _bare(words[0])
            if got := next((w for w in words if _looks_secret(w)), ""):
                return _bare(got)
            continue
        value = _bare(m.group("marked") or m.group("said") or "")
        if len(value) < 4 or value.startswith("[") or _TALK.match(value):
            continue
        # A plain word counts when it is marked ("password: sunshine") or ends the message
        # ("my password is sunshine").
        ends = not text[m.end() :].strip(" .!") and "?" not in text
        if _looks_secret(value) or value.isdigit() or m.group("mark") in (":", "=") or ends:
            return value
    for m in _EMAIL.finditer(text):
        after = _AFTER_EMAIL.match(text[m.end() :])
        if after and _looks_secret(after.group(1)) and not _EMAIL.search(after.group(1)):
            return _bare(after.group(1))
    return ""


def find_user(text: str) -> str:
    """The user name in a message with a login: after its label, or an email address."""
    if m := _EMAIL.search(text):
        return m.group(0)
    for m in _USER.finditer(text):
        user = _bare(m.group("user"))
        labelled = re.search(r"[:=\-]\s*$|\bis\s+$", text[m.start() : m.start("user")])
        if len(user) >= 3 and (labelled or re.search(r"\d", user)):
            return user
    return ""


def hide(text: str, passwords: list[str]) -> str:
    """The message with every password swapped for a marker the agent understands."""
    for pw in sorted({p for p in passwords if len(p) >= 4}, key=len, reverse=True):
        text = text.replace(pw, HIDDEN)
    return text


def mask_typed_password(text: str) -> str:
    """The line as it may stay on screen: the password as one * per character."""
    pw = find_password(text)
    return text.replace(pw, "*" * len(pw)) if pw else text


def asks_for_more(hidden: str, user: str, role: str) -> bool:
    """Is there something to do in the message besides the login itself?"""
    rest = hidden.replace(HIDDEN, " ")
    for part in (user, *role.split()):
        if part:
            rest = re.sub(rf"(?<!\w){re.escape(part)}(?!\w)", " ", rest, flags=re.IGNORECASE)
    return len(re.findall(r"[A-Za-z]{2,}", _FILLER.sub(" ", rest))) >= 2
