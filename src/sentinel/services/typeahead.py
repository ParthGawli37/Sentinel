"""Type-ahead: a guess at the rest of the line, and the spelling put right (ADR-046).

Everything here is local and instant: no model is asked. A guess is only ever offered;
what the person typed is what is sent.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

from sentinel.services.typed_login import find_password

# Things to ask for that work in any project, most useful first. Each one is understood
# without the model (tests/headless/test_type_ahead.py checks it).
JOBS = (
    "what should I test next?",
    "what bugs did you find",
    "verify them",
    "list the bugs by severity",
    "run all the cases",
    "show the test cases",
    "how did the last run go",
    "make the report",
    "what workflows have you learned?",
    "what have you noted?",
    "write the test plan",
    "what features should we add or improve?",
    "show me the browser",
    "hide the browser",
    "use the built-in phone",
    "use my phone",
    "hide the emulator",
    "what projects do I have",
    "save a login",
    "forget the login",
    "which models are you using?",
    "add an API key",
    "which API keys are set up?",
    "what can you control?",
    "what did we agree on?",
    "show me the logs",
    "start the practice site",
    "help",
    "bye",
)

# Words a tester types, spelled right: fixes are looked for here and in the project's names.
_QA_WORDS = """
about accept accepted access account action address again agree agreed alert allow amount android
api key keys provider generation receipt receipts automation member members invoice invoices
answer approve approved attach automatically autopilot background boundary broken browser button
cancel case cases change changed check checked checkbox clear click close column command compare
complete confirm console continue control correct create crash critical dashboard data date delete
description detail details different disabled display download dropdown duplicate edit element
email empty enter error errors everything evidence excel execute expected explain explore export failed
feature field fields file filter filters finish first folder follow form forget found function
generate getting guide high image import incorrect input instead instruction invalid issue issues
keyboard label language last learn learned like link list loading login logout manager mandatory
menu message missing mobile module modules navigation negative network next notification number
open option options order page pages password paste payment perform permission phone picture plan
please popup positive practice print priority problem profile project projects question reason
recheck record records refresh regression reject remember remove repeat replace report reports
request required resident response result results return review right role roles save scenario
scenarios schedule screen screenshot search section security select sentence sentinel settings
severity should show similar simple site sites smoke society something sort spelling staging start
status step steps still stop submit suggest suggestion suite summary switch table teach tell
template tenant test tested testing tests text then these thing things think through today together
total type understand unique understanding whole update upload user username using valid validation value verify version
view wait website what when where which window with without word work workflow workflows working
works write wrong yesterday your
"""

# Other everyday words: never "fixed", because they are fine as they are.
_PLAIN_WORDS = """
able above actually after agent ahead alone along already also although always amend among another
anyone anything apart appear appears around aside asks away back base based basic beat because been
before began begin behind being believe belong below best better between beyond bill bills bring
brings brought build built call called came cannot card care cares carry catch cause certain chance
cheap choice choose class clean clearly colour color come comes coming common company consider cost
could count couple course cover current daily dark days deal decide deep does doing done door doubt
down draw during each early easily easy either else empty encounter enough even evening ever every
everyone everything exact exactly except expect fact fail fails fall false family fast feel feels
felt fetch fill fine five fixed fixes flat floor flow form four free friday friend from front full
further gate gave general gets give given gives goes going gone good great green group grow half
hand handle happen happened happens hard have having head hear heard held hello help here hide hold
home hope hour hours house human idea immediately inside into item items join just keep keeps kept
kind knew know known knows large later least leave leaves left less letter level life light line
little live lives local long longer look looked looking looks lose loss lost love made main make
makes making many mark match matter maybe mean means meant meet member members mind mine minute
monday money month more morning most move moved much must name named near need needs never news nice
night none normal note nothing notice noticed often okay once only onto other others over owner paid
part parts pass passed past people person pick picked piece place plain play point possible
present pretty probably pull push puts quick quickly quite raise raised rather read reads ready
real really receive recent reset rest road room rule rules runs said same says second seem seems
seen self send sends sense sent sequence service seven several shall share short side sign since
size skip slow slowly small some someone sometimes soon sorry sound speak spend spent stand state
stay such sure take taken takes talk team than thank thanks that their them there they third this
those though thought three thus time times told tomorrow took touch towards tree tried true trust
turn turned twice under unit until upon used useful uses usual usually very visit voice waiting
walk want wanted wants warn water ways week weeks well went were while white whole whom whose will
wish within wonder wont worked world worry worth would year years yellow yes yet young flats loud
lead loose noted noise resistant discount late slot slots rate rates date dates sale sales
"""

_SHORT = {"teh": "the", "hte": "the", "adn": "and", "wat": "what", "tem": "them", "shw": "show"}
_TOKEN = re.compile(r"[^\s]+")
_WORD = re.compile(r"^([(\"']?)([A-Za-z]{3,})([).,!?:;\"']*)$")
_QUOTED = re.compile(r"\"[^\"]*\"?|(?<!\w)'[^']*'?|\u201c[^\u201d]*\u201d?")
_LEAST = 2  # letters before a line is guessed
_LEAST_NAME = 3  # letters before a name inside a line is guessed


def _distance(a: str, b: str, most: int) -> int:
    """Letters added, dropped, changed or swapped between two words (stops at ``most``)."""
    if abs(len(a) - len(b)) > most:
        return most + 1
    before: list[int] = []
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        new = [i]
        for j, y in enumerate(b, 1):
            cost = min(row[j] + 1, new[j - 1] + 1, row[j - 1] + (x != y))
            if i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                cost = min(cost, before[j - 2] + 1)
            new.append(cost)
        before, row = row, new
        if min(row) > most:
            return most + 1
    return row[-1]


def _words(texts: Iterable[str]) -> list[str]:
    return [w for t in texts for w in re.findall(r"[A-Za-z]{3,}", t)]


class TypeAhead:
    """``phrases``: whole lines worth offering, best first. ``names``: pages, roles and
    other names of this project, spelled as on screen. ``known``: more text whose words
    are right as they are (bug titles, test cases)."""

    def __init__(
        self,
        phrases: Iterable[str],
        names: Iterable[str],
        known: Iterable[str] = (),
        starters: Sequence[str] = (),
    ) -> None:
        self.phrases = list(dict.fromkeys(phrases))
        self.names = [n for n in dict.fromkeys(names) if n]
        self.starters = list(dict.fromkeys(starters)) or self.phrases[:6]
        self._fixes: dict[str, str] = {}
        for word in _QA_WORDS.split():
            self._fixes.setdefault(word, word)
        for word in _words(self.names):  # the project's own spelling wins ("Bills")
            self._fixes[word.lower()] = word
        self._good = {
            *self._fixes, *_PLAIN_WORDS.split(),
            *(w.lower() for w in _words([*self.phrases, *known])),
        }  # fmt: skip

    def __repr__(self) -> str:
        return f"TypeAhead({self.phrases!r}, {self.names!r})"

    def rest(self, typed: str) -> str:
        """What may come after ``typed``, or ""."""
        line = typed.lstrip()
        if len(line) < _LEAST or line.startswith("/") or "://" in line or find_password(line):
            return ""
        low = line.lower()
        for phrase in self.phrases:
            if phrase.lower().startswith(low):
                return phrase[len(line) :]
        for m in re.finditer(r"(?<![\w-])[A-Za-z]", line):  # the longest tail that is a name
            tail = low[m.start() :]
            if len(tail) < _LEAST_NAME:
                break
            for name in self.names:
                if len(name) > len(tail) and name.lower().startswith(tail):
                    return name[len(tail) :]
        return ""

    def fixed(self, typed: str) -> str:
        """``typed`` with misspelled words put right, or "" when nothing is wrong. Links,
        quoted text, codes and lines with a password are left alone."""
        if typed.lstrip().startswith("/") or find_password(typed):
            return ""
        quoted = [m.span() for m in _QUOTED.finditer(typed)]
        out, at, changed = "", 0, False
        for m in _TOKEN.finditer(typed):
            word = _WORD.match(m.group())
            if not word or any(a <= m.start() < b for a, b in quoted):
                continue
            better = self._better(word[2], unfinished=m.end() == len(typed) and not word[3])
            if better:
                out += typed[at : m.start()] + word[1] + better + word[3]
                at, changed = m.end(), True
        return self._named(out + typed[at:]) if changed else ""

    def _better(self, word: str, *, unfinished: bool) -> str:
        low = word.lower()
        if low in _SHORT:
            return _SHORT[low]
        if low in self._good or len(low) < 4 or self._ending_known(low):
            return ""
        if unfinished and any(w.startswith(low) for w in self._good):
            return ""  # still being typed
        most = 1 if len(low) < 8 else 2
        near = [
            (d, right)
            for right in self._fixes
            if right[0] == low[0] and (d := _distance(low, right, most)) <= most
        ]
        if not near:
            return ""
        best = min(d for d, _ in near)
        hits = [right for d, right in near if d == best]
        # Swapped letters say more than a changed one: "tets" is "test", not "text".
        hits = [h for h in hits if sorted(h) == sorted(low)] or hits
        if len(hits) == 2 and hits[1].rstrip("s") == hits[0].rstrip("s"):
            # One word and its plural ("featurs"): the ending that was typed decides.
            hits = [h for h in hits if h.endswith("s") == low.endswith("s")]
        return self._fixes[hits[0]] if len(hits) == 1 else ""

    def _ending_known(self, low: str) -> bool:
        """An ordinary ending on a known word: "clicking", "filtered", "complaint"."""
        if low + "s" in self._good:
            return True
        for end in ("s", "es", "ed", "d", "ing", "er", "ly"):
            stem = low.removesuffix(end)
            silent = end in ("es", "ed", "ing", "er") and stem + "e" in self._good  # "closing"
            if stem != low and len(stem) >= 3 and (stem in self._good or silent):
                return True
        return False

    def _named(self, line: str) -> str:
        """Names of several words spelled as on screen ("society Manager")."""
        for name in self.names:
            if " " in name:
                line = re.sub(rf"\b{re.escape(name)}\b", lambda _m, n=name: n, line, flags=re.I)
        return line


_SPELLING = TypeAhead(
    JOBS,
    ["recommend suggest improve improvement improvements features ideas test plan write"],
)


def spelled_right(text: str) -> str:
    """``text`` with misspelled everyday testing words put right: to understand a request
    ("wirte a test paln"), never to change what the person said."""
    return _SPELLING.fixed(text + " ").strip() or text
