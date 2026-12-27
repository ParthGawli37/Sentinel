"""Writes an answer so that it is easy to read (ADR-055): word by word as the model writes
it, in lines of a fixed width, with clear parts.

The model is asked to write short parts with a heading or bullets when there is much to
say. It does not always do that, so a long run of sentences is split here too: a new part
starts at a sentence, never inside one, and no word is left out or changed.
"""

from __future__ import annotations

import re

from rich.console import Console
from rich.text import Text

from sentinel.interfaces.cli.look import GOOD, width

LONG = 200  # a paragraph this long ends at the next full stop
SOME = 80  # shorter than this, a paragraph is not split at all
_MARK = re.compile(r"^(?:[-*•]|\d{1,2}[.)])$")
_ENDS = re.compile(r"[.!?][\"')\]]*$")
_SHORT_FORMS = re.compile(r"(?:^|\()(?:e\.g|i\.e|etc|vs|no|approx|mr|mrs|dr)\.$", re.IGNORECASE)
_ASKS = re.compile(r"^(?:What|Which|Who|Where|When|How|Shall|Should|Do|Does|Would|Want|Is|Are)$")
_PIECES = re.compile(r"\n|[^\s]+")
_FENCE = re.compile(r"(?:(?<=\n)|\A)[ \t]*```[^\n]*(?P<end>\n)?")
INDENT = "  "


class AnswerWriter:
    def __init__(self, console: Console, column: int = 0) -> None:
        self._console = console
        self._room = width(console)
        self._column = column  # where the first word goes, after "sentinel >"
        self._fresh = True  # nothing on this line yet: no space before the next word
        self._rest = ""  # a word that may not be complete yet
        self._held: list[str] = []  # the start of a sentence: maybe a label ("Roles:")
        self._new_line = True  # the model started a line
        self._new_sentence = True
        self._blank = False  # it left a line empty
        self._length = 0  # characters in this paragraph
        self._after = ""  # what was written last: "", "text", "item" or "heading"
        self._hang = INDENT  # where the next line of this part starts
        self._opening = True  # the first paragraph: the answer itself, kept short
        self._labelled = False  # this paragraph starts with a label
        self._bold = False
        self._code = False  # between two lines of three backticks
        self._title = False  # inside "## a heading"

    def feed(self, text: str) -> None:
        self._rest += text
        while self._rest:
            if self._code:  # whole lines, exactly as written, so that they can be copied
                line, ended, rest = self._rest.partition("\n")
                if not ended:
                    return
                self._rest = rest
                self._code_line(line)
                continue
            fence = _FENCE.search(self._rest)
            cut = max(self._rest.rfind(" "), self._rest.rfind("\n")) + 1
            before = self._rest[: fence.start() if fence else cut]
            self._words(before)
            if fence is None or not fence.group("end"):  # the rest of its line is to come
                self._rest = self._rest[len(before) :]
                return
            self._rest = self._rest[fence.end() :]
            self._line_end()
            self._code = True

    def _words(self, text: str) -> None:
        for piece in _PIECES.findall(text):
            self._line_end() if piece == "\n" else self._word(piece)

    def _code_line(self, line: str) -> None:
        if line.strip().startswith("```"):
            self._code, self._new_line, self._new_sentence = False, True, True
            self._after, self._length, self._blank = "text", LONG, True
            return
        self._console.print("\n", end="")
        self._console.print(Text(line), end="", highlight=False, soft_wrap=True)
        self._fresh = False

    def end(self) -> None:
        self.feed("\n")
        self._console.print()

    # -- what the pieces mean --------------------------------------------------------
    def _line_end(self) -> None:
        if self._held:
            if self._title or self._held[-1].endswith(":"):  # a line that is only "Roles:"
                self._heading(" ".join(self._held).rstrip(":"))
            else:
                self._sentence()
        elif self._new_line:
            self._blank = self._after != ""
        self._new_line = self._new_sentence = True
        self._title = self._bold = False

    def _word(self, word: str) -> None:
        if self._new_line and not self._held:
            if _MARK.match(word) and not self._title:
                self._item(word)
                return
            if set(word) == {"#"}:
                self._title = True
                return
        if self._title:
            self._held.append(word)
            return
        if self._held and self._held[-1].endswith(":"):  # "Roles: the login is ..."
            self._sentence(label=len(self._held) <= 4)
        if not self._new_sentence:
            self._write(word)
            self._new_sentence = _ended(word)
            return
        self._held.append(word)
        most = 8 if self._new_line else 4
        if not word.endswith(":") and (_ended(word) or len(self._held) >= most):
            self._sentence()

    def _heading(self, words: str) -> None:
        self._held, self._hang = [], INDENT
        if self._after:
            self._break(blank=True)
        self._put(words.replace("**", ""), f"bold {GOOD}")
        self._after, self._length, self._blank = "heading", 0, False

    def _item(self, mark: str) -> None:
        self._hang = INDENT
        if self._after:
            self._break(blank=self._after == "text" and self._blank)
        elif self._column:
            self._break(blank=False)
        self._put("-" if mark in "*•" else mark)
        self._hang = INDENT + " " * (len(mark) + 1)
        self._after, self._length, self._blank = "item", 0, False
        self._new_line, self._new_sentence = False, True

    def _sentence(self, *, label: bool = False) -> None:
        """Write the held start of a sentence, on a new line or part where one is due."""
        held, self._held = self._held, []
        first = held[0].replace("**", "")
        if self._new_line:
            self._hang = INDENT
            if self._after:
                long = self._after == "text" and self._length > SOME
                self._break(
                    blank=self._after == "item" or (self._after == "text" and (self._blank or long))
                )
            self._after, self._length = "text", 0
        elif self._after == "text" and (
            self._length > (SOME if self._opening else LONG)
            or (self._labelled and (label or _ASKS.match(first)))
            or (self._length > SOME and (label or _ASKS.match(first)))
        ):
            self._break(blank=True)
            self._length, self._opening = 0, False
        starts = self._length == 0
        self._labelled = label if starts else self._labelled
        self._new_line = self._blank = False
        for n, word in enumerate(held):
            self._write(word, "bold" if label and starts else "")
            self._new_sentence = n == len(held) - 1 and not label and _ended(word)

    # -- the screen ------------------------------------------------------------------
    def _write(self, word: str, style: str = "") -> None:
        if word.startswith("**"):
            self._bold, word = True, word[2:]
        closes = "**" in word
        word = word.replace("**", "")
        self._put(word, "bold" if self._bold else style)
        self._length += len(word) + 1
        if closes:
            self._bold = False

    def _put(self, word: str, style: str = "") -> None:
        text = Text(word, style=style)
        if not self._fresh:
            if self._column + 1 + text.cell_len > self._room:
                self._break(blank=False)
            else:
                self._console.print(" ", end="")
                self._column += 1
        self._console.print(text, end="", highlight=False, soft_wrap=True)
        self._column += text.cell_len
        self._fresh = False

    def _break(self, *, blank: bool) -> None:
        self._console.print("\n\n" if blank else "\n", end="")
        self._console.print(self._hang, end="", highlight=False, soft_wrap=True)
        self._column, self._fresh = len(self._hang), True


def _ended(word: str) -> bool:
    return bool(_ENDS.search(word)) and not _SHORT_FORMS.search(word)
