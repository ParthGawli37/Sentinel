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


class LocatorRow(BaseModel):
    """How Sentinel finds one element again (ADR-030)."""

    page: str
    element: str
    best: str
    strength: str  # strong / medium / weak
    uses: int = 0
    healed: str = ""
    all: str = ""  # every locator, "key = value" per line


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
    handoffs: list[str] = []  # what happens next, and for whom
    usage: list[str] = []  # when, why and how, one line per role
    screenshot: str = ""  # file name next to the guide
    locators: list[LocatorRow] = []  # the elements Sentinel used on its page


class SiteGuide(BaseModel):
    project: str
    generated_at: str
    entries: list[GuideEntry]
    roles: list[str] = []
    access: list[AccessRow] = []
    locators: list[LocatorRow] = []  # the whole map
    weak: list[LocatorRow] = []  # used, but found only by text or position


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
    if guide.locators:
        write_locators(guide, out_dir / "locators.xlsx")
    return path


LOCATOR_HEADINGS = ("Page", "Element", "Best locator", "Strength", "Times used", "Healed", "All")


def write_locators(guide: SiteGuide, path: Path) -> Path:
    """locators.xlsx: the locator map, and a sheet of the weak ones to ask test ids for."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    book = Workbook()
    book.remove(book.worksheets[0])
    sheets = [("Locators", guide.locators), ("Weak locators", guide.weak)]
    for i, (title, rows) in enumerate(sheets):
        sheet = book.create_sheet(index=i)
        sheet.title = title
        sheet.append(LOCATOR_HEADINGS)
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="1F3A5F")
        for r in rows:
            sheet.append((r.page, r.element, r.best, r.strength, r.uses, r.healed, r.all))
        for col, width in zip("ABCDEFG", (22, 30, 34, 10, 11, 40, 50), strict=True):
            sheet.column_dimensions[col].width = width
        for row in sheet.iter_rows(min_row=2):
            for cell in row:
                cell.alignment = Alignment(wrap_text=True, vertical="top")
        sheet.freeze_panes = "A2"
    path.parent.mkdir(parents=True, exist_ok=True)
    book.save(path)
    return path
