"""The site guide (ADR-033): what each part of the site is, why it is there, how it is
used and whom it is for, written from what Sentinel learned (stored records only)."""

from __future__ import annotations

from pathlib import Path

from jinja2 import Environment, PackageLoader, select_autoescape
from pydantic import BaseModel


class PageSeen(BaseModel):
    path: str
    title: str
    ok: bool


class AccessRow(BaseModel):
    path: str
    title: str
    cells: dict[str, str]  # role -> "opens", "error" or "not seen"


class GuideEntry(BaseModel):
    module: str
    url: str = ""
    purpose: str = ""  # why
    steps: list[str] = []  # how
    fields: list[str] = []
    actions: list[str] = []
    tabs: list[str] = []
    rules: list[str] = []
    roles: list[str] = []  # whom
    screenshot: str = ""  # file name next to the guide


class SiteGuide(BaseModel):
    project: str
    generated_at: str
    entries: list[GuideEntry]
    roles: list[str] = []
    access: list[AccessRow] = []


def render_guide(guide: SiteGuide, out_dir: Path, shots: dict[str, bytes]) -> Path:
    """Write site-guide.html and its screenshots (file name -> bytes) into ``out_dir``."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, data in shots.items():
        (out_dir / name).write_bytes(data)
    env = Environment(
        loader=PackageLoader("sentinel.reporting", "templates"),
        autoescape=select_autoescape(["html", "j2"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    html = env.get_template("site_guide.html.j2").render(g=guide)
    path = out_dir / "site-guide.html"
    path.write_text(html, encoding="utf-8")
    return path
