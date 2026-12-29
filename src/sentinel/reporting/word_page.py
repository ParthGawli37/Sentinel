"""The house style of Sentinel's Word templates: page, title, tables (ADR-017, ADR-052)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast

NAVY, LIGHT = "1F3864", "D9E2F3"


class WordPage:
    """A new Word document in the house style, built from top to bottom."""

    def __init__(self, *, landscape: bool) -> None:
        from docx import Document
        from docx.enum.section import WD_ORIENT
        from docx.shared import Cm, Pt, RGBColor

        self.doc = Document()
        section = self.doc.sections[0]
        if landscape:
            section.orientation = WD_ORIENT.LANDSCAPE
            section.page_width, section.page_height = section.page_height, section.page_width
        for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
            setattr(section, side, Cm(1.8))
        normal = self.doc.styles["Normal"]
        normal.font.name = "Calibri"  # type: ignore[attr-defined]
        normal.font.size = Pt(10)  # type: ignore[attr-defined]
        for level in (1, 2):
            style = self.doc.styles[f"Heading {level}"]
            style.font.color.rgb = RGBColor.from_string(NAVY)  # type: ignore[attr-defined]

    def title(self, title: str, subtitle: str, meta: str) -> None:
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Pt, RGBColor

        for _ in range(4):
            self.doc.add_paragraph()
        for text, size, bold in ((title, 26, True), (subtitle, 16, True), (meta, 11, False)):
            line = self.doc.add_paragraph()
            line.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run = line.add_run(text)
            run.bold, run.font.size = bold, Pt(size)
            if size == 26:
                run.font.color.rgb = RGBColor.from_string(NAVY)
        self.doc.add_page_break()

    def heading(self, text: str, level: int = 1) -> None:
        self.doc.add_heading(text, level=level)

    def text(self, text: str) -> None:
        self.doc.add_paragraph(text)

    def bullets(self, *lines: str) -> None:
        for line in lines:
            self.doc.add_paragraph(line, style="List Bullet")

    def grid(self, headers: list[str], template: list[str] | None, widths: list[float]) -> Any:
        """A table with a coloured header; ``template`` is the row that repeats."""
        from docx.oxml.ns import qn
        from docx.shared import Pt, RGBColor

        table = self.doc.add_table(rows=1, cols=len(headers))
        table.style = "Table Grid"
        for i, text in enumerate(headers):
            cell = table.rows[0].cells[i]
            cell.text = ""
            run = cell.paragraphs[0].add_run(text)
            run.bold = True
            run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
            run.font.size = Pt(9)
            _shade(cell, NAVY)
        # repeat the header row on every page
        tr_pr: Any = table.rows[0]._tr.get_or_add_trPr()  # pyright: ignore[reportPrivateUsage]
        header = _element("w:tblHeader")
        header.set(qn("w:val"), "true")
        tr_pr.append(header)
        if template is not None:
            cells = table.add_row().cells
            for i, text in enumerate(template):
                cells[i].text = ""
                run = cells[i].paragraphs[0].add_run(text)
                run.font.size = Pt(9)
        _set_widths(table, widths)
        return table

    def key_values(self, rows: list[tuple[str, str]], widths: tuple[float, float]) -> None:
        table = self.doc.add_table(rows=0, cols=2)
        table.style = "Table Grid"
        for key, value in rows:
            cells = table.add_row().cells
            cells[0].text = ""
            run = cells[0].paragraphs[0].add_run(key)
            run.bold = True
            _shade(cells[0], LIGHT)
            cells[1].text = value
        _set_widths(table, widths)

    def save(self, path: Path, footer: str) -> Path:
        from docx.enum.text import WD_ALIGN_PARAGRAPH

        line = self.doc.sections[0].footer.paragraphs[0]
        line.text = footer
        line.alignment = WD_ALIGN_PARAGRAPH.CENTER
        path.parent.mkdir(parents=True, exist_ok=True)
        self.doc.save(str(path))
        return path


def _set_widths(table: Any, widths: Sequence[float]) -> None:
    """On the columns and on each cell: Word reads one, other programs the other."""
    from docx.shared import Cm

    table.autofit = False
    for i, width in enumerate(widths):
        table.columns[i].width = Cm(width)
        for row in table.rows:
            row.cells[i].width = Cm(width)


def _element(name: str) -> Any:
    from docx import oxml

    return cast(Any, oxml).OxmlElement(name)


def _shade(cell: Any, color: str) -> None:
    from docx.oxml.ns import qn

    props = cell._tc.get_or_add_tcPr()
    fill = _element("w:shd")
    fill.set(qn("w:val"), "clear")
    fill.set(qn("w:color"), "auto")
    fill.set(qn("w:fill"), color)
    props.append(fill)
