"""How a reply can be laid out: a short sentence, a box or a table, as plain data (ADR-050).

The chat service fills these; an interface draws them its own way or ignores them and
shows the reply's text, which always says the same.
"""

from __future__ import annotations

from collections.abc import Callable
from enum import StrEnum

from pydantic import BaseModel


class Tone(StrEnum):
    """What a word means, so that a colour is never chosen in a service."""

    PLAIN = "plain"
    GOOD = "good"
    WARN = "warn"
    BAD = "bad"
    QUIET = "quiet"


class Cell(BaseModel):
    text: str
    tone: Tone = Tone.PLAIN
    note: str = ""  # a second, quieter line
    rating: bool = False  # how bad or how important, not how something went


class Fact(BaseModel):
    """One line of a box: a name and its value."""

    name: str
    value: Cell
    whole: bool = False  # a file path: never broken over two lines


class Part(BaseModel):
    """Rows of a table under a heading of their own, such as one page of a module."""

    module: str
    page: str
    counts: list[Cell] = []
    rows: list[list[Cell]] = []


class View(BaseModel):
    text: str  # the part of the reply's text this stands for
    title: str = ""  # a box with this title, holding ``counts`` and ``facts``
    counts: list[Cell] = []
    facts: list[Fact] = []
    lead: str = ""  # said above the table
    columns: list[str] = []
    rows: list[list[Cell]] = []
    parts: list[Part] = []  # the same columns, in parts instead of ``rows``
    wide: int = 0  # the column that takes the room that is left
    after: str = ""  # said under the table
    first_only: bool = False  # the box already names the first option: leave out the list

    def around(self, reply: str) -> tuple[str, str] | None:
        """The rest of ``reply`` before and after this part; None when it is not in there,
        and then the reply is shown as text."""
        if not self.text:
            return None
        before, found, after = reply.partition(self.text)
        return (before.strip(), after.strip()) if found else None

    def cleaned(self, clean: Callable[[str], str]) -> View:
        def cell(c: Cell) -> Cell:
            return c.model_copy(update={"text": clean(c.text), "note": clean(c.note)})

        return self.model_copy(
            update={
                "text": clean(self.text),
                "counts": [cell(c) for c in self.counts],
                "facts": [f.model_copy(update={"value": cell(f.value)}) for f in self.facts],
                "rows": [[cell(c) for c in row] for row in self.rows],
                "parts": [
                    Part(
                        module=clean(p.module),
                        page=clean(p.page),
                        counts=p.counts,
                        rows=[[cell(c) for c in row] for row in p.rows],
                    )
                    for p in self.parts
                ],
            }
        )


class Standing(BaseModel):
    """Where the chat stands, for a status bar."""

    project: str = ""
    site: str = ""  # "test site", "live site", ...
    role: str = ""
    open_bugs: int = 0
