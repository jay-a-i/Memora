import asyncio
import logging
import os
import re
from pathlib import Path

logger = logging.getLogger(__name__)


# Path separators and traversal sequences are stripped rather than escaped, so
# a filename like "../../etc/passwd" cannot escape the upload directory.
_UNSAFE_CHARS = re.compile(r"[^A-Za-z0-9._-]+")

MAX_FILENAME_LEN = 200

# One bounded read/write unit. This is not a second upload limit; the limit is
# still settings.MAX_UPLOAD_BYTES. It only keeps the application buffer small.
UPLOAD_READ_CHUNK_SIZE = 1024 * 1024


class UploadTooLargeError(Exception):
    """The streamed upload exceeded the configured maximum size."""

    def __init__(self, max_bytes: int) -> None:
        self.max_bytes = max_bytes
        super().__init__(f"Upload exceeds the {max_bytes}-byte limit.")


def _safe_filename(filename: str) -> str:
    """
    Reduces a client-supplied filename to a harmless basename.

    The length cap is applied to the stem only. Truncating the whole name could
    cut off the extension, and ingestion re-derives the format from the stored
    name — so a long filename would be accepted by the endpoint and then fail
    ingestion with "Unsupported file format".
    """
    name = Path(filename or "upload").name  # drops any directory component
    name = _UNSAFE_CHARS.sub("_", name).lstrip(".") or "upload"

    if len(name) <= MAX_FILENAME_LEN:
        return name

    stem, ext = os.path.splitext(name)
    # Keep room for the dot plus a short extension such as ".markdown".
    if len(ext) > 16:
        ext = ""
    keep = MAX_FILENAME_LEN - len(ext)
    return f"{stem[:keep]}{ext}"


def _discard_partial_upload(file_path: str) -> None:
    """
    Removes a temp file left behind by a failed upload.

    The path is derived from the request, so it is inside the upload directory
    by construction; the unresolved case is when the write itself failed and
    left nothing, which is why the existence check comes first.
    """
    try:
        if os.path.exists(file_path):
            os.remove(file_path)
    except OSError:
        logger.warning("Could not remove partial upload %s", file_path, exc_info=True)


def clamp_page(limit: int, offset: int, maximum: int) -> tuple[int, int]:
    """
    Bounds a limit/offset pair.

    `limit` needs a lower bound as well as an upper one: `LIMIT -1` is a SQL
    error, so a negative limit would surface as a 500 rather than a 4xx.
    """
    return max(1, min(limit, maximum)), max(offset, 0)


async def _persist_upload_stream(
    upload,
    upload_dir: str,
    file_path: str,
    max_bytes: int,
) -> int:
    """Streams an UploadFile to disk without buffering the whole file.

    Each bounded chunk is written before the next read. The size limit is
    enforced against the running total, so an oversized upload is rejected
    before its excess bytes are written. Any failure or cancellation removes
    the partial destination file before the exception is re-raised.

    ``open``, ``write`` and directory creation are blocking filesystem calls,
    so they run in worker threads; only the upload read stays on the event
    loop. Writes are awaited one at a time, preserving the previous ordering.
    """
    await asyncio.to_thread(os.makedirs, upload_dir, exist_ok=True)
    total = 0
    destination = None

    try:
        destination = await asyncio.to_thread(open, file_path, "wb")
        while True:
            chunk = await upload.read(UPLOAD_READ_CHUNK_SIZE)
            if not chunk:
                break

            total += len(chunk)
            if total > max_bytes:
                raise UploadTooLargeError(max_bytes)

            await asyncio.to_thread(destination.write, chunk)
    except BaseException:
        # CancelledError is a BaseException; the partial file must not survive
        # a cancelled request either. Closing first lets Windows unlink it.
        if destination is not None:
            try:
                await asyncio.to_thread(destination.close)
            except Exception:
                logger.warning("Could not close partial upload %s", file_path, exc_info=True)
        await asyncio.to_thread(_discard_partial_upload, file_path)
        raise
    else:
        # ``destination`` is never None on this path: open succeeded before
        # the read loop ran.
        await asyncio.to_thread(destination.close)

    return total
