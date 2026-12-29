"""Sentinel's logo in the terminal: the thin SENTINEL wordmark and its colours.

Drawn as pixels, two per character cell, using only the full and half blocks that every
Windows console font has. Kept apart from the screen layout
so the art can change alone (ADR-050)."""

from __future__ import annotations

from rich.console import Console
from rich.text import Text

COLOURS = {
    "R": "#ff2a1f",  # the cut in the I
    "W": "#f1f6f2",  # wordmark
}

WORDMARK = """
.WWWW......WWWWWW....W......W....WWWWWWW....W....WW.....W....WWWWWW....W.....
W....W.....W.........WW.....W.......W.......W......W....W....W.........W.....
W..........W.........W.W....W.......W.......W....W..W...W....W.........W.....
W..........W.........W..W...W.......W............W...W..W....W.........W.....
.WW........WWWWW.....W..W...W.......W.......R....W...W..W....WWWWW.....W.....
...WW......W.........W...W..W.......W.......R....W...W..W....W.........W.....
.....W.....W.........W...W..........W............W....W.W....W.........W.....
.....W.....W.........W....W.........W.......W....W....W.W....W.........W.....
W....W.....W.........W.....W........W.......W....W.....WW....W.........W.....
.WWWW......WWWWWW....W......W.......W.......W....W......W....WWWWWW....WWWWWW
"""


def _pixels(art: str) -> list[str]:
    rows = art.strip("\n").splitlines()
    return [*rows, "." * len(rows[0])] if len(rows) % 2 else rows


def _line(top: str, bottom: str) -> Text:
    line = Text()
    for a, b in zip(top, bottom, strict=True):
        up, down = COLOURS.get(a), COLOURS.get(b)
        if up and down:
            line.append(*(("█", up) if up == down else ("▀", f"{up} on {down}")))
        elif up or down:
            line.append("▀" if up else "▄", up or down)
        else:
            line.append(" ")
    return line


def render(art: str) -> list[Text]:
    rows = _pixels(art)
    return [_line(rows[i], rows[i + 1]) for i in range(0, len(rows), 2)]


def logo(width: int) -> list[Text]:
    """The wordmark, or the plain name in a narrow window."""
    word = render(WORDMARK)
    return word if width > word[0].cell_len else [Text("S E N T I N E L", "bold")]


def show(console: Console) -> None:
    if not console.encoding.lower().startswith("utf"):  # a file that cannot hold blocks
        console.print("S E N T I N E L", style="bold")
        return
    for line in logo(console.width):
        console.print(line, no_wrap=True)
