"""Sentinel's logo: the robot face, the thin SENTINEL wordmark and their colours.

Drawn as pixels, two per character cell, using only the full and half blocks that every
Windows console font has. Kept apart from the screen layout
so the art can change alone (ADR-050)."""

from __future__ import annotations

from rich.console import Console
from rich.text import Text

COLOURS = {
    "L": "#7df0a8",  # light on the crest
    "G": "#12b85f",  # armour
    "D": "#0e8046",  # armour in shade
    "X": "#0b5531",  # armour in deep shade
    "B": "#f0d59a",  # face plate
    "b": "#d9b26a",  # face plate in shade
    "S": "#8a6431",  # shadow under the nose
    "H": "#ffc2a8",  # glow in the eyes
    "R": "#ff2a1f",  # eyes, and the cut in the I
    "W": "#f1f6f2",  # wordmark
}

FACE = """
..........LLLGDDD..........
.......GG.LLLGDDD.XX.......
......GGG.LLLGDDD.XXX......
.....GGGG.LLLGDDD.XXXX.....
....GGGGG.LLLGDDD.XXXXX....
....GGGG.G.LLGDD.D.XXXX....
...GGGG.GGG.LGD.DDD.XXXX...
...GGG.GGGGG.G.DDDDD.XXX...
...G.GGGGGGGG.DDDDDDDD.X...
...GGGGGGGGGG.DDDDDDDDDD...
...GGGGGGGGGG.DDDDDDDDDD...
.D.G.XXXXGGGG.DDDDXXXX.D.X.
DD.G......XGGGDDX......D.XX
DD.G..RR...XGGDX...RR..D.XX
DD.G..RHR...GGD...RHR..D.XX
DD.GB.RRR..BBbbb..RRR.bD.XX
DD.GBB....BBBbbbb....bbD.XX
.D.GBBBBBBBBBbbbbbbbbbbD.X.
...GGBBBBBBBBbbbbbbbbbDD...
....GGBBBBBSSSSSbbbbbDD....
.....GBBBBBBBbbbbbbbbD.....
.....GBBB.........bbbD.....
......GGBBBBBbbbbbbDD......
.......GGBBBBbbbbbDD.......
........GGGGGDDDDDD........
..........GGGDDDD..........
"""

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
    """The face beside the wordmark; the wordmark alone in a narrow window."""
    face, word = render(FACE), render(WORDMARK)
    if width < face[0].cell_len + word[0].cell_len + 6:
        return word if width > word[0].cell_len else [Text("S E N T I N E L", "bold")]
    top = (len(face) - len(word)) // 2 + 1
    return [
        Text(" ") + f + (Text("    ") + word[i - top] if 0 <= i - top < len(word) else Text())
        for i, f in enumerate(face)
    ]


def show(console: Console) -> None:
    if not console.encoding.lower().startswith("utf"):  # a file that cannot hold blocks
        console.print("S E N T I N E L", style="bold")
        return
    for line in logo(console.width):
        console.print(line, no_wrap=True)
