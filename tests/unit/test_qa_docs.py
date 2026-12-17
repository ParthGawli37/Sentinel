"""Template-based QA documents (ADR-017): the saved layout stays, only the data changes."""

from __future__ import annotations

from pathlib import Path

from docx import Document
from openpyxl import load_workbook

from sentinel.reporting.qa_docs import QaDocData, fill_excel, fill_word, templates


def _data() -> QaDocData:
    return QaDocData(
        fields={"project": "shop", "doc_id": "QA-SHOP-20261216", "version": "1.0"},
        tables={
            "tc": [
                {"id": "TC-01", "ts": "TS-01", "steps": "1. Open\n2. Click", "status": "Pass"},
                {"id": "TC-02", "ts": "TS-01", "steps": "1. Open", "status": "Fail"},
            ],
            "ts": [{"id": "TS-01", "module": "Cart"}],
        },
    )


def test_templates_are_made_once_and_customisations_are_kept(tmp_path: Path) -> None:
    excel, word = templates(tmp_path / "templates")
    assert excel.exists() and word.exists()

    # A team restyles the saved templates: Sentinel must keep their wording.
    wb = load_workbook(excel)
    wb["Cover"]["B2"] = "ACME QA pack for {{project}}"
    wb.save(excel)
    doc = Document(str(word))
    doc.paragraphs[0].text = "ACME test document"
    doc.save(str(word))
    assert templates(tmp_path / "templates") == (excel, word)  # not overwritten

    out = fill_excel(excel, tmp_path / "out.xlsx", _data())
    filled = load_workbook(out)
    assert filled["Cover"]["B2"].value == "ACME QA pack for shop"
    cases = filled["Test Cases"]
    assert [cases.cell(row=r, column=1).value for r in (5, 6, 7)] == ["TC-01", "TC-02", None]
    assert cases["I5"].value == "1. Open\n2. Click"
    assert filled["Defects"]["A5"].value is None  # empty list: template row cleared
    assert filled["Test Scenarios"]["B5"].value == "Cart"

    out_doc = Document(str(fill_word(word, tmp_path / "out.docx", _data())))
    assert out_doc.paragraphs[0].text == "ACME test document"
    texts = [c.text for t in out_doc.tables for row in t.rows for c in row.cells]
    assert "TC-02" in texts and "1. Open\n2. Click" in texts
    assert not any("{{" in text for text in texts)
