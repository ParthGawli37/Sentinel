"""Playbooks: short written QA methods that Sentinel follows (ADR-057).

Each one is a Markdown file: a few lines at the top (title, when, gives, think) and the
method itself. ``when`` lists the phrases that call for it. Picking is done by code, so it
costs no model call and only the one or two that fit go into a prompt: small models follow
a short page well and a long book badly. The person's own files in ``<home>/playbooks``
are read too; one with the same file name replaces the built-in one.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from functools import cache
from pathlib import Path

from pydantic import BaseModel

from sentinel.core.errors import NotFoundError

LIBRARY = Path(__file__).parent / "library"
FOLDER = "playbooks"  # the person's own, in Sentinel's home folder
MAX_CHARS = 2600  # longer ones are cut: a method has to stay short to be followed
MAX_PICKS = 2

_HEAD = re.compile(r"\A---\s*\n(?P<head>.*?)\n---\s*(?:\n|\Z)", re.DOTALL)
_GAP = r"\W+(?:\w+\W+){0,2}?"  # "write a small bug" is still "write bug"

IN_CHAT = """

How a senior QA does what the person is asking about (your own playbook). Follow it step by
step. It says how to do it, never what to do: do only what they asked, and choose between
talking and a JSON object as before. If it gives a shape for the answer, that shape and
length win over the 120 words. Do not mention the playbook.
{books}"""

IN_RUN = """How to do this well (your playbook). It says how, not what: stay inside the task
above, and leave out every line that would go beyond it.
{books}"""


class Playbook(BaseModel):
    name: str
    title: str
    when: list[str]
    words_only: bool = False  # it ends in an answer ("write a bug report"), not in a run
    hard: bool = False  # worth the powerful model
    body: str
    own: bool = False  # the person's file

    def score(self, text: str) -> int:
        """How well a message calls for it: the words of every phrase found in it."""
        return sum(len(p.split()) for p in self.when if _pattern(p).search(text))


@cache
def _pattern(phrase: str) -> re.Pattern[str]:
    words = [re.escape(w) for w in phrase.lower().split()]
    return re.compile(r"(?<!\w)" + _GAP.join(f"{w}(?:s|es)?" for w in words) + r"(?!\w)", re.I)


def _read(path: Path, *, own: bool = False) -> Playbook | None:
    """One file, or None when it cannot be read or says nothing."""
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace").strip()
    except OSError:
        return None
    head: dict[str, str] = {}
    if m := _HEAD.match(text):
        for line in m.group("head").splitlines():
            key, _, value = line.partition(":")
            head[key.strip().lower()] = value.strip()
        text = text[m.end() :].strip()
    if not text:
        return None
    said = re.sub(r"[-_\s]+", " ", path.stem).strip()  # the file name, when it has no top
    return Playbook(
        name=path.stem.lower(),
        title=head.get("title") or said.capitalize(),
        when=[p.strip() for p in (head.get("when") or said).split(",") if p.strip()],
        words_only=head.get("gives", "").lower() == "words",
        hard=head.get("think", "").lower() == "hard",
        body=text[:MAX_CHARS],
        own=own,
    )


@cache
def _built_in() -> tuple[Playbook, ...]:
    return tuple(b for p in sorted(LIBRARY.glob("*.md")) if (b := _read(p)))


class Playbooks:
    def __init__(self, home: Path | None = None) -> None:
        self._folder = home / FOLDER if home else None

    def all(self) -> list[Playbook]:
        """The person's own first, then the built-in ones they did not replace."""
        files = sorted(self._folder.glob("*.md")) if self._folder else []
        own = [b for p in files if (b := _read(p, own=True))]
        names = {b.name for b in own}
        return own + [b for b in _built_in() if b.name not in names]

    def pick(self, text: str, limit: int = MAX_PICKS) -> list[Playbook]:
        """The ones a message calls for, best first; none for small talk."""
        scored = [(b.score(text), b) for b in self.all()]
        found = sorted((s for s in scored if s[0]), key=lambda s: (-s[0], not s[1].own))
        return [b for _, b in found[:limit]]

    def named(self, *names: str) -> list[Playbook]:
        by_name = {b.name: b for b in self.all()}
        return [by_name[n] for n in names if n in by_name]

    def titles(self) -> str:
        return "; ".join(b.title for b in self.all())

    def add(self, source: Path) -> Playbook:
        """Keep a copy of the person's file as one of their playbooks."""
        book = _read(source, own=True)
        if book is None or self._folder is None:
            raise NotFoundError(f"I could not read {source}, or it is empty.")
        self._folder.mkdir(parents=True, exist_ok=True)
        text = source.read_text(encoding="utf-8-sig", errors="replace")
        (self._folder / f"{book.name}.md").write_text(text, encoding="utf-8")
        return book


def written(books: Iterable[Playbook]) -> str:
    return "\n\n".join(f"## {b.title}\n{b.body}" for b in books)


def for_chat(books: Sequence[Playbook]) -> str:
    return IN_CHAT.format(books=written(books)) if books else ""


def for_run(books: Sequence[Playbook]) -> str:
    return IN_RUN.format(books=written(books)) if books else ""
