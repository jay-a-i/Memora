import logging
import os
import re
import shutil
import zipfile

import docx
import pymupdf
import pymupdf4llm

from core import settings
from core.errors import SafeError

logger = logging.getLogger(__name__)


def _format_bytes(value: int) -> str:
    if value >= 1024 * 1024:
        return f"{value / (1024 * 1024):.1f} MB".replace(".0 MB", " MB")
    if value >= 1024:
        return f"{value / 1024:.0f} KB"
    return f"{value} bytes"


def _validate_docx_archive(file_path: str) -> None:
    """Reject a DOCX zip bomb from metadata before python-docx expands it.

    Central-directory sizes are trustworthy for this purpose: a lying header
    still has to produce the bytes to fool the parser, and the entry count and
    ratio checks bound the work. No entry is extracted here.
    """
    with zipfile.ZipFile(file_path) as archive:
        entries = archive.infolist()

    if len(entries) > settings.MAX_DOCX_ENTRIES:
        raise SafeError(
            "The Word document contains "
            f"{len(entries)} archive entries, exceeding the "
            f"{settings.MAX_DOCX_ENTRIES}-entry limit."
        )

    uncompressed = sum(entry.file_size for entry in entries)
    compressed = sum(entry.compress_size for entry in entries)

    if uncompressed > settings.MAX_DOCX_UNCOMPRESSED_BYTES:
        raise SafeError(
            "The Word document expands to "
            f"{_format_bytes(uncompressed)}, exceeding the "
            f"{_format_bytes(settings.MAX_DOCX_UNCOMPRESSED_BYTES)} limit."
        )

    if compressed > 0 and uncompressed / compressed > settings.MAX_DOCX_COMPRESSION_RATIO:
        raise SafeError(
            "The Word document has a compression ratio of "
            f"{uncompressed / compressed:.0f}:1, exceeding the "
            f"{settings.MAX_DOCX_COMPRESSION_RATIO}:1 limit."
        )


def _doc_to_md(
    file_path: str,
    *,
    output_md: str,
    image_dir: str,
    batch_size: int = 50,
    extract_images: bool | None = None,
) -> dict[str, str] | None:
    """Converts a PDF file into Markdown format in memory-efficient page batches.

    Args:
        file_path (str): Path to the source PDF file.
        output_md (str): Target file path for the output Markdown text. Required
            so two concurrent attempts cannot share a default output.
        image_dir (str): Directory for extracted images. Required for the same
            reason; the function deletes anything already at this path.
        batch_size (int, optional): Number of PDF pages to process per batch to manage
            RAM usage. Defaults to 50.
        extract_images (bool, optional): Write embedded images to disk. Defaults to
            EXTRACT_IMAGES. Images are not ingested, so this is off by default;
            enabling it only fills disk with files that are deleted after upload.

    Returns:
        Dict[str, str]: A dictionary containing file paths for 'output_md' and 'image_dir' if successful; otherwise None.
    """
    if extract_images is None:
        extract_images = settings.EXTRACT_IMAGES

    if os.path.exists(output_md):
        os.remove(output_md)
    if os.path.exists(image_dir):
        shutil.rmtree(image_dir)

    try:
        with pymupdf.open(file_path) as doc:
            if doc.is_encrypted and not doc.authenticate(""):
                logger.error("PDF is encrypted and cannot be opened: %s", file_path)
                return None

            total_pages = len(doc)
            if total_pages == 0:
                logger.error("PDF has no pages: %s", file_path)
                return None

            if total_pages > settings.MAX_PDF_PAGES:
                raise SafeError(
                    f"The PDF has {total_pages} pages, exceeding the "
                    f"{settings.MAX_PDF_PAGES}-page limit."
                )

            with open(output_md, "w", encoding="utf-8") as f:
                for i in range(0, total_pages, batch_size):
                    end_page = min(i + batch_size, total_pages)
                    pages_to_extract = list(range(i, end_page))

                    md_batch = pymupdf4llm.to_markdown(
                        doc,
                        pages=pages_to_extract,
                        write_images=extract_images,
                        image_path=image_dir if extract_images else None,
                        force_ocr=False,
                    )
                    f.write(md_batch + "\n\n")
                    logger.info("Converted pages %s-%s", i, end_page - 1)

        return {"output_md": output_md, "image_dir": image_dir}

    except SafeError:
        # A limit rejection carries authored, client-safe text. Do not collapse
        # it into the generic conversion failure below.
        _remove_partial_output(output_md)
        raise
    except Exception:
        logger.exception("Input File to Markdown conversion failed for %s", file_path)
        _remove_partial_output(output_md)
        return None


def _remove_partial_output(path: str) -> None:
    """Best-effort cleanup so a failed conversion leaves no partial file."""
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        logger.warning("Could not remove partial conversion output %s", path, exc_info=True)


def _docx_to_md(
    file_path: str,
    *,
    output_md: str,
) -> dict[str, str] | None:
    """Converts a .docx file to Markdown, preserving headings, lists and order.

    A .docx is a ZIP archive, so reading it as text would embed compressed
    binary noise. This walks the document body in order so paragraphs and
    tables keep their original positions, and maps common Word paragraph
    styles onto Markdown headings and list items.

    Args:
        file_path (str): Path to the source .docx file.
        output_md (str): Target path for the Markdown output. Required so two
            concurrent attempts cannot share a default output.

    Returns:
        Dict[str, str] | None: {'output_md': path} on success, else None.
    """
    try:
        _validate_docx_archive(file_path)
        document = docx.Document(file_path)

        blocks: list[str] = []
        for block in document.iter_inner_content():
            if isinstance(block, docx.table.Table):
                table = _docx_table_to_markdown(block)
                if table:
                    blocks.append(table)
                continue

            paragraph = _docx_paragraph_to_markdown(block)
            if paragraph:
                blocks.append(paragraph)

        markdown = "\n\n".join(blocks).strip()

        if not markdown:
            logger.error("No extractable text in %s", file_path)
            return None

        with open(output_md, "w", encoding="utf-8") as f:
            f.write(markdown + "\n")

        return {"output_md": output_md}

    except SafeError:
        _remove_partial_output(output_md)
        raise
    except Exception:
        logger.exception("Input File to Markdown conversion failed for %s", file_path)
        _remove_partial_output(output_md)
        return None


def _docx_style_name(paragraph) -> str:
    style = getattr(paragraph, "style", None)
    if style is None:
        return ""
    # Word exposes both the human-readable name and a stable style id.
    return " ".join(
        value
        for value in (
            getattr(style, "name", None),
            getattr(style, "style_id", None),
        )
        if value
    ).lower()


def _docx_list_level(style: str, prefix: str) -> int:
    """Extract the trailing level from styles like ``List Bullet 2``."""
    match = re.search(rf"{re.escape(prefix)}\s*(\d+)", style)
    if match:
        return max(1, int(match.group(1)))
    return 1


_BULLET_STYLE = re.compile(r"list\s*bullet", re.IGNORECASE)
_NUMBER_STYLE = re.compile(r"list\s*number", re.IGNORECASE)


def _docx_paragraph_to_markdown(paragraph) -> str:
    text = paragraph.text.strip()
    if not text:
        return ""

    style = _docx_style_name(paragraph)

    heading = re.match(r".*?heading\s*([1-6])\b", style)
    if heading:
        return f"{'#' * int(heading.group(1))} {text}"

    bullet = _BULLET_STYLE.search(style)
    if bullet:
        level = _docx_list_level(style[bullet.start() :], "list bullet")
        return f"{'  ' * (level - 1)}- {text}"

    numbered = _NUMBER_STYLE.search(style)
    if numbered:
        level = _docx_list_level(style[numbered.start() :], "list number")
        return f"{'  ' * (level - 1)}1. {text}"

    return text


def _docx_table_to_markdown(table) -> str:
    rows = [
        [cell.text.strip().replace("|", "\\|").replace("\n", " ") for cell in row.cells]
        for row in table.rows
    ]
    if not rows:
        return ""

    width = max(len(row) for row in rows)
    rows = [row + [""] * (width - len(row)) for row in rows]

    lines = [
        "| " + " | ".join(rows[0]) + " |",
        "| " + " | ".join("---" for _ in range(width)) + " |",
    ]
    lines.extend("| " + " | ".join(row) + " |" for row in rows[1:])
    return "\n".join(lines)
