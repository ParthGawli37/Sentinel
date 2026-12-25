"""Sentinel's logo: the art and how it is laid out. Its colours are in ``look`` (ADR-050)."""

from __future__ import annotations

from rich.console import Console

from sentinel.interfaces.cli.look import LOGO_EYE, LOGO_FACE, LOGO_WORD

LOGO = r"""
 ███████ ███████ ███    ██ ████████ ██ ███    ██ ███████ ██
 ██      ██      ████   ██    ██    ██ ████   ██ ██      ██
 ███████ █████   ██ ██  ██    ██    ██ ██ ██  ██ █████   ██
      ██ ██      ██  ██ ██    ██    ██ ██  ██ ██ ██      ██
 ███████ ███████ ██   ████    ██    ██ ██   ████ ███████ ███████"""

# Sentinel's own guardian face (an original drawing): an armored faceplate with a
# heavy brow, two glowing slit eyes ({eye} marks them) and a grille for a mouth.
FACE = r"""
     ▄▄▄█████████▄▄▄
   ▄██▀▀▀▀▀▀▀▀▀▀▀▀▀██▄
  ██  ▄▄▄▄▄▄▄▄▄▄▄▄▄  ██
██  ██▀▀▀▄▄▄▄▄▄▄▀▀▀██  ██
██  ██ {eye}▀▀▀{eye} ██  ██
██  ██      █      ██  ██
██  ▀█▄    ▐█▌    ▄█▀  ██
 ██   █▄ ▐▌▌▌▌▌▌ ▄█   ██
  ▀█▄  ▀▀▄▄▄▄▄▄▄▀▀  ▄█▀
     ▀▀▀▄▄▄▄▄▄▄▄▄▀▀▀"""
EYE = "▄▄▄▄"


def show(console: Console) -> None:
    """The guardian face beside the word SENTINEL; above it in a narrow window."""
    eye = f"[bold {LOGO_EYE}]{EYE}[/][{LOGO_FACE}]"
    face = [f"[{LOGO_FACE}]{f.replace('{eye}', eye)}[/]" for f in FACE.strip("\n").splitlines()]
    word = [
        f"[bold {c}]{line}[/]"
        for line, c in zip(LOGO.strip("\n").splitlines(), LOGO_WORD, strict=False)
    ]
    plain = FACE.strip("\n").replace("{eye}", EYE).splitlines()
    width = max(len(p) for p in plain) + 2
    if console.width >= width + 4 + max(len(w) for w in LOGO.strip("\n").splitlines()):
        top = (len(face) - len(word)) // 2
        for i, line in enumerate(face):
            pad = " " * (width - len(plain[i]))
            j = i - top
            right = word[j] if 0 <= j < len(word) else ""
            console.print(f"{line}{pad}  {right}", highlight=False)
        return
    for line in face:
        console.print(" " * 20 + line, highlight=False)
    for line in word:
        console.print(line, highlight=False)
