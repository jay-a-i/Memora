import asyncio
import logging
import os
import shutil
import uuid
from contextlib import asynccontextmanager

from sqlalchemy import delete, select

from core import SafeError, classify_database_error, client_message, settings
from db import AsyncSessionLocal, Document, DocumentChunk
from schemas import DocumentStatus

from .chunking import chunk_text
from .doc_to_md import _doc_to_md, _docx_to_md
from .embedding import embed_documents

logger = logging.getLogger(__name__)


class IngestionLimiter:
    """A per-process cap on simultaneous ingestion pipelines.

    The semaphore is created lazily for the running event loop. A module-level
    ``asyncio.Semaphore`` created at import time can bind to a stale loop and
    then fail in tests or after an event-loop restart, so the loop identity is
    checked before reuse. This is deliberately in-process only; it does not
    coordinate multiple backend instances. Cohere and PostgreSQL are protected
    by keeping the default low and by using short-lived database sessions.
    """

    def __init__(self, limit: int | None = None) -> None:
        self._configured_limit = limit
        self._loop: asyncio.AbstractEventLoop | None = None
        self._semaphore: asyncio.Semaphore | None = None

    @property
    def limit(self) -> int:
        return self._configured_limit or settings.INGEST_CONCURRENCY

    def _semaphore_for_loop(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        if self._loop is not loop or self._semaphore is None:
            self._loop = loop
            self._semaphore = asyncio.Semaphore(self.limit)
        return self._semaphore

    @asynccontextmanager
    async def slot(self):
        """Waits for capacity and always releases it on normal exit or error."""
        semaphore = self._semaphore_for_loop()
        await semaphore.acquire()
        try:
            yield
        finally:
            semaphore.release()


# Shared by every ProcessFile instance in this process.
ingestion_limiter = IngestionLimiter()


class ProcessFile:
    def __init__(
        self,
        doc_converter=_doc_to_md,
        chunker=chunk_text,
        embedder=embed_documents,
        *,
        session_factory=AsyncSessionLocal,
        limiter: IngestionLimiter | None = None,
    ):
        self.doc_to_md = doc_converter
        self.chunk_text = chunker
        self.embed_documents = embedder
        self.session_factory = session_factory
        self.limiter = limiter or ingestion_limiter

    async def upload_file(
        self,
        file_path: str,
        document_id: uuid.UUID | str | None = None,
        db_batch_size: int | None = None,
    ) -> str:
        """Runs conversion, chunking, embedding and storage.

        Database connections are held only while reading the document row and
        while replacing its chunks. PDF conversion, chunking and Cohere calls
        run with no session open, so a slow external call cannot occupy a pool
        connection or a PostgreSQL backend.

        Args:
            file_path: Path to the temporary upload.
            document_id: The document UUID. When omitted it is parsed from the
                ``"{document_id}_{original_filename}"`` upload name.
            db_batch_size: Rows flushed per insert batch. Defaults to
                INGEST_BATCH_SIZE.

        Returns:
            A human-readable SUCCESS/FAILED status. Background task callers
            ignore it, but it keeps the pipeline directly testable.
        """
        db_batch_size = db_batch_size or settings.INGEST_BATCH_SIZE
        temp_files_to_clean = [file_path]

        try:
            if document_id is None:
                prefix = os.path.basename(file_path).split("_", 1)[0]
                try:
                    document_id = uuid.UUID(prefix)
                except ValueError:
                    return "FAILED: Could not parse document ID from filename."

            document_id = uuid.UUID(str(document_id))

            async with self.limiter.slot():
                return await self._run_pipeline(
                    file_path=file_path,
                    document_id=document_id,
                    db_batch_size=db_batch_size,
                    temp_files_to_clean=temp_files_to_clean,
                )

        except asyncio.CancelledError:
            logger.info("Ingestion cancelled for document %s", document_id)
            if document_id:
                await self._mark_failed_best_effort(
                    document_id,
                    "Ingestion was interrupted before it finished. "
                    "Please upload the file again.",
                )
            raise

        except Exception as e:  # noqa: BLE001
            category = classify_database_error(e)
            if category is not None:
                logger.warning(
                    "Ingestion failed for document %s: database unavailable (%s)",
                    document_id,
                    category,
                    exc_info=True,
                )
            else:
                logger.exception("Ingestion failed for document %s", document_id)

            # The stored message reaches API clients and the LLM through
            # DocumentResponse and metadata_filter, so only the safe summary is
            # persisted; the traceback stays in the log.
            message = client_message(e)
            if document_id:
                await self._mark_failed_best_effort(document_id, message)
            return f"FAILED: {message}"

        finally:
            self._cleanup(temp_files_to_clean)

    async def _run_pipeline(
        self,
        *,
        file_path: str,
        document_id: uuid.UUID,
        db_batch_size: int,
        temp_files_to_clean: list[str],
    ) -> str:
        # Phase 1: read only the metadata needed outside the database phase.
        filename = await self._fetch_filename(document_id)
        if filename is None:
            return f"FAILED: Document {document_id} not found in database."

        md_path = await self._convert_to_markdown(
            file_path=file_path,
            document_id=document_id,
            temp_files_to_clean=temp_files_to_clean,
        )

        # No database session is open here. These are the expensive steps.
        chunks = await asyncio.to_thread(self.chunk_text, md_path)
        if not chunks:
            raise SafeError(
                "No content chunks produced from document. The file may "
                "be empty or contain no extractable text."
            )

        chunk_contents = [chunk.page_content for chunk in chunks]
        embeddings = await self.embed_documents(chunk_contents)

        if not embeddings or len(embeddings) != len(chunks):
            raise SafeError(
                f"Embedding count mismatch: {len(embeddings)} embeddings "
                f"for {len(chunks)} chunks."
            )

        # Phase 2: a new short session performs the atomic replacement. The
        # document is re-checked here because it may have been deleted while
        # conversion or embedding was running.
        stored = await self._replace_chunks(
            document_id=document_id,
            filename=filename,
            chunks=chunks,
            embeddings=embeddings,
            db_batch_size=db_batch_size,
        )
        if not stored:
            return (
                f"FAILED: Document {document_id} was deleted before ingestion "
                "completed; no chunks were stored."
            )

        logger.info("Ingested document %s: %s chunks", document_id, len(chunks))
        return (
            f"SUCCESS: Document {document_id} processed successfully — "
            f"{len(chunks)} chunks created and embedded."
        )

    async def _fetch_filename(self, document_id: uuid.UUID) -> str | None:
        """Short read-only session. It is closed before conversion starts."""
        async with self.session_factory() as db_session:
            result = await db_session.execute(
                select(Document.filename).where(Document.id == document_id)
            )
            filename = result.scalar_one_or_none()
            return str(filename) if filename is not None else None

    async def _convert_to_markdown(
        self,
        *,
        file_path: str,
        document_id: uuid.UUID,
        temp_files_to_clean: list[str],
    ) -> str:
        file_ext = os.path.splitext(file_path)[1].lower()

        if file_ext == ".pdf":
            base_dir = os.path.dirname(file_path)
            output_md = os.path.join(base_dir, f"{document_id}_converted.md")
            image_dir = os.path.join(base_dir, f"{document_id}_images")
            temp_files_to_clean.extend([output_md, image_dir])

            # PDF conversion is CPU- and disk-bound; running it inline would
            # stall the event loop for every other request.
            conversion_result = await asyncio.to_thread(
                self.doc_to_md,
                file_path,
                output_md=output_md,
                image_dir=image_dir,
                extract_images=settings.EXTRACT_IMAGES,
            )
            if conversion_result is None:
                raise SafeError(
                    "This PDF could not be converted to text. It may be "
                    "encrypted, damaged, or contain no extractable text."
                )
            return conversion_result["output_md"]

        if file_ext == ".docx":
            # A .docx is a ZIP archive; it must be parsed, not read as text,
            # or the chunks would be compressed binary noise.
            base_dir = os.path.dirname(file_path)
            output_md = os.path.join(base_dir, f"{document_id}_converted.md")
            temp_files_to_clean.append(output_md)

            conversion_result = await asyncio.to_thread(
                _docx_to_md, file_path, output_md=output_md
            )
            if conversion_result is None:
                raise SafeError(
                    "This Word document could not be converted to text. "
                    "It may be damaged or contain no extractable text."
                )
            return conversion_result["output_md"]

        if file_ext in (".txt", ".md"):
            return file_path

        raise SafeError(f"Unsupported file format: {file_ext}")

    async def _replace_chunks(
        self,
        *,
        document_id: uuid.UUID,
        filename: str,
        chunks,
        embeddings: list[list[float]],
        db_batch_size: int,
    ) -> bool:
        """Deletes old chunks and stores new ones in one transaction.

        Returns False when the document no longer exists. Any database error is
        rolled back and re-raised so the caller can mark the document FAILED.
        """
        async with self.session_factory() as db_session:
            try:
                result = await db_session.execute(
                    select(Document).where(Document.id == document_id)
                )
                doc = result.scalar_one_or_none()
                if doc is None:
                    await db_session.rollback()
                    return False

                await db_session.execute(
                    delete(DocumentChunk).where(DocumentChunk.document_id == document_id)
                )

                chunk_records = []
                for idx, (chunk, vector) in enumerate(zip(chunks, embeddings)):
                    chunk_records.append(
                        DocumentChunk(
                            document_id=document_id,
                            content=chunk.page_content,
                            chunk_index=idx,
                            metadata_={
                                "source": filename,
                                **chunk.metadata,
                            },
                            embedding=vector,
                        )
                    )

                for i in range(0, len(chunk_records), db_batch_size):
                    db_session.add_all(chunk_records[i : i + db_batch_size])
                    await db_session.flush()

                # The document is marked COMPLETED only in the same transaction
                # that stores its chunks. If the commit fails, the old chunks
                # and status survive and the failure is visible.
                doc.status = DocumentStatus.COMPLETED.value
                doc.error_message = None
                await db_session.commit()
                return True

            except Exception:
                try:
                    await db_session.rollback()
                except Exception:
                    logger.warning(
                        "Rollback failed while storing chunks for document %s",
                        document_id,
                        exc_info=True,
                    )
                raise

    async def _mark_failed_best_effort(self, document_id: uuid.UUID, message: str) -> None:
        """Records the failure on the document row without hiding the original.

        ``asyncio.shield`` gives the status update a chance to finish when the
        pipeline itself was cancelled; a second cancellation still propagates.
        """
        try:
            await asyncio.shield(self._mark_failed(document_id, message))
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Could not mark document %s as failed", document_id)

    async def _mark_failed(self, document_id: uuid.UUID, message: str) -> None:
        async with self.session_factory() as db_session:
            result = await db_session.execute(
                select(Document).where(Document.id == document_id)
            )
            doc = result.scalar_one_or_none()
            if doc:
                doc.status = DocumentStatus.FAILED.value
                # Re-sanitized here so a caller that reaches this method by
                # another route still cannot persist raw exception text.
                doc.error_message = client_message(SafeError(message))[:2000]
                await db_session.commit()

    @staticmethod
    def _cleanup(paths: list[str]) -> None:
        """Removes uploads and conversion output; safe to call more than once."""
        for path in dict.fromkeys(paths):
            try:
                if os.path.isdir(path):
                    shutil.rmtree(path, ignore_errors=True)
                elif os.path.exists(path):
                    os.remove(path)
            except Exception:
                logger.warning("Could not clean up %s", path, exc_info=True)
