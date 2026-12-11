"""Parser limits reject oversized or bomb-like documents before parsing."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from core import settings
from core.errors import SafeError
from services import doc_to_md


class FakePdf:
    def __init__(self, pages: int) -> None:
        self.pages = pages
        self.is_encrypted = False

    def __len__(self) -> int:
        return self.pages

    def authenticate(self, password: str) -> bool:
        return True

    def __enter__(self) -> FakePdf:
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


def _zip(path: Path, entries: dict[str, bytes]) -> str:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return str(path)


def test_pdf_page_limit_is_checked_before_conversion(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "MAX_PDF_PAGES", 2)
    monkeypatch.setattr(doc_to_md.pymupdf, "open", lambda path: FakePdf(3))
    monkeypatch.setattr(
        doc_to_md.pymupdf4llm,
        "to_markdown",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must not convert")),
    )
    output = tmp_path / "out.md"

    with pytest.raises(SafeError) as raised:
        doc_to_md._doc_to_md(
            "report.pdf",
            output_md=str(output),
            image_dir=str(tmp_path / "images"),
        )

    assert "3 pages" in str(raised.value)
    assert "2-page limit" in str(raised.value)
    assert not output.exists()


def test_pdf_conversion_requires_explicit_output_paths():
    with pytest.raises(TypeError):
        doc_to_md._doc_to_md("report.pdf")  # type: ignore[call-arg]


def test_docx_entry_limit_is_checked_before_parsing(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "MAX_DOCX_ENTRIES", 1)
    path = _zip(
        tmp_path / "many.docx",
        {
            "word/document.xml": b"<document/>",
            "word/styles.xml": b"<styles/>",
        },
    )
    output = tmp_path / "out.md"

    with pytest.raises(SafeError) as raised:
        doc_to_md._docx_to_md(path, output_md=str(output))

    assert "2 archive entries" in str(raised.value)
    assert "1-entry limit" in str(raised.value)
    assert not output.exists()


def test_docx_uncompressed_size_limit_is_checked_before_parsing(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "MAX_DOCX_UNCOMPRESSED_BYTES", 100)
    path = _zip(tmp_path / "large.docx", {"word/document.xml": b"x" * 1000})
    output = tmp_path / "out.md"

    with pytest.raises(SafeError) as raised:
        doc_to_md._docx_to_md(path, output_md=str(output))

    assert "expands to" in str(raised.value)
    assert "100 bytes" in str(raised.value)
    assert not output.exists()


def test_docx_compression_ratio_limit_is_checked_before_parsing(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "MAX_DOCX_COMPRESSION_RATIO", 2)
    path = _zip(tmp_path / "bomb.docx", {"word/document.xml": b"a" * 100_000})
    output = tmp_path / "out.md"

    with pytest.raises(SafeError) as raised:
        doc_to_md._docx_to_md(path, output_md=str(output))

    assert "compression ratio" in str(raised.value)
    assert "2:1 limit" in str(raised.value)
    assert not output.exists()


def test_docx_conversion_requires_an_explicit_output_path():
    with pytest.raises(TypeError):
        doc_to_md._docx_to_md("report.docx")  # type: ignore[call-arg]
