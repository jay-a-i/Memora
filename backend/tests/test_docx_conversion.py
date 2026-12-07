"""Tests for DOCX to Markdown conversion in backend/services/doc_to_md.py."""

from __future__ import annotations

from pathlib import Path

from docx import Document

from services.doc_to_md import _docx_to_md


def _save_docx(document: Document, path: Path) -> str:
    """A DOCX fixture must be a real saved archive before conversion."""
    document.save(path)
    return str(path)


def test_docx_ordering_headings_lists_and_tables(tmp_path: Path):
    """Headings, lists and tables keep their document order."""
    doc = Document()
    doc.add_paragraph("Introduction", style="Heading 1")
    doc.add_paragraph("This is an intro.")
    doc.add_paragraph("First item", style="List Bullet")
    doc.add_paragraph("Second item", style="List Bullet")
    doc.add_paragraph("First numbered", style="List Number")
    doc.add_paragraph("Second numbered", style="List Number")

    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "A1"
    table.cell(0, 1).text = "B1"
    table.cell(1, 0).text = "A2"
    table.cell(1, 1).text = "B2"

    doc.add_paragraph("End of document.")

    doc_path = _save_docx(doc, tmp_path / "ordered.docx")
    output_path = tmp_path / "ordered.md"

    result = _docx_to_md(doc_path, output_md=str(output_path))

    assert result is not None
    assert result["output_md"] == str(output_path)
    md = output_path.read_text(encoding="utf-8")

    assert "# Introduction" in md
    assert "This is an intro." in md
    assert "- First item" in md
    assert "- Second item" in md
    assert "1. First numbered" in md
    assert "1. Second numbered" in md
    assert "| A1 | B1 |" in md
    assert "| A2 | B2 |" in md
    assert "End of document." in md

    # The table must appear after the list and before the final paragraph.
    assert md.index("- Second item") < md.index("| A1 | B1 |") < md.index("End of document.")


def test_docx_empty_document_returns_none(tmp_path: Path):
    """A saved but empty DOCX has no extractable text."""
    doc_path = _save_docx(Document(), tmp_path / "empty.docx")
    output_path = tmp_path / "empty.md"

    result = _docx_to_md(doc_path, output_md=str(output_path))

    assert result is None
    assert not output_path.exists()


def test_docx_paragraph_without_text_is_omitted(tmp_path: Path):
    doc = Document()
    doc.add_paragraph("   ", style="Normal")
    doc.add_paragraph("Hello")

    doc_path = _save_docx(doc, tmp_path / "blank-paragraph.docx")
    output_path = tmp_path / "blank-paragraph.md"

    result = _docx_to_md(doc_path, output_md=str(output_path))

    assert result is not None
    md = output_path.read_text(encoding="utf-8")
    assert "Hello" in md
    assert "   " not in md


def test_docx_table_escapes_pipe_characters(tmp_path: Path):
    doc = Document()
    table = doc.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "a | b"

    doc_path = _save_docx(doc, tmp_path / "pipe.docx")
    output_path = tmp_path / "pipe.md"

    result = _docx_to_md(doc_path, output_md=str(output_path))

    assert result is not None
    md = output_path.read_text(encoding="utf-8")
    assert "a \\| b" in md


def test_docx_heading_levels(tmp_path: Path):
    doc = Document()
    for level in range(1, 7):
        paragraph = doc.add_paragraph(f"Heading {level}")
        paragraph.style = doc.styles[f"Heading {level}"]

    doc_path = _save_docx(doc, tmp_path / "headings.docx")
    output_path = tmp_path / "headings.md"

    result = _docx_to_md(doc_path, output_md=str(output_path))

    assert result is not None
    md = output_path.read_text(encoding="utf-8")
    for level in range(1, 7):
        assert f"{'#' * level} Heading {level}" in md


def test_docx_list_levels(tmp_path: Path):
    doc = Document()
    doc.add_paragraph("Item 1", style="List Bullet")
    doc.add_paragraph("Item 2", style="List Bullet")

    doc_path = _save_docx(doc, tmp_path / "lists.docx")
    output_path = tmp_path / "lists.md"

    result = _docx_to_md(doc_path, output_md=str(output_path))

    assert result is not None
    md = output_path.read_text(encoding="utf-8")
    assert "- Item 1" in md
    assert "- Item 2" in md


def test_docx_conversion_failure_cleans_up_partial_output(tmp_path: Path):
    """A failed conversion must not leave a partial Markdown file behind."""
    invalid_docx = tmp_path / "not-a-docx.docx"
    invalid_docx.write_text("this is not a zip archive", encoding="utf-8")
    output_path = tmp_path / "failed.md"
    output_path.write_text("stale partial output", encoding="utf-8")

    result = _docx_to_md(str(invalid_docx), output_md=str(output_path))

    assert result is None
    assert not output_path.exists()
