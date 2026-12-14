import asyncio
import glob
import logging
import os
import shutil
import threading
import time
import uuid
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager, suppress

from sqlalchemy import delete, func, or_, select, update

from core import (
    NON_RETRYABLE_CATEGORIES,
    SafeError,
    classify_database_error,
    client_message,
    settings,
)
from db import AsyncSessionLocal, Document, DocumentChunk
from schemas import DocumentStatus

from .chunking import chunk_text
from .credits import get_balance, settle_usage
from .doc_to_md import _doc_to_md, _docx_to_md
from .embedding import embed_documents
from .pricing import embedding_cost_units

logger = logging.getLogger(__name__)

# A row interrupted by a crash or a lost database connection is recovered by
# the recovery loop. The retry needs the original upload, which is removed by
# the pipeline after it finishes; if the file is gone, re-upload is the only
# safe option.
INGESTION_INTERRUPTED_MESSAGE = (
    "Ingestion was interrupted before it finished. Please upload the file again."
)
MISSING_SOURCE_MESSAGE = (
    "The original upload is no longer available. Please upload the file again."
)

RECOVERY_BATCH_SIZE = 20

# Detached cleanups and shielded status writes are kept here so the event loop
# cannot garbage-collect them while they wait for a worker thread or a database
# round trip to finish.
_CLEANUP_TASKS: set[asyncio.Task] = set()
_BACKGROUND_TASKS: set[asyncio.Task] = set()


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


def _resolve_worker_future(
    loop: asyncio.AbstractEventLoop,
    future: asyncio.Future,
    *,
    result=None,
    error: BaseException | None = None,
) -> None:
    """Delivers a worker result to the event loop, or logs a late failure."""

    def resolve() -> None:
        if future.done():
            # The awaiting task was cancelled. Its thread may still fail; do
            # not lose that exception silently.
            if error is not None:
                logger.error(
                    "Blocking ingestion worker failed after cancellation",
                    exc_info=(type(error), error, error.__traceback__),
                )
            return

        if error is not None:
            future.set_exception(error)
        else:
            future.set_result(result)

    try:
        loop.call_soon_threadsafe(resolve)
    except RuntimeError:
        # The loop is already closed. The awaiting task is gone, but a real
        # worker failure should still be visible in the log.
        if error is not None:
            logger.error(
                "Blocking ingestion worker failed after event-loop shutdown",
                exc_info=(type(error), error, error.__traceback__),
            )


class _BlockingWorker:
    """A daemon-thread operation plus a signal that the thread has finished.

    Cancelling the awaiting task does not stop the thread. The event lets the
    deferred cleanup path wait until the thread can no longer be touching the
    temporary files it was given. The thread is a daemon so a conversion that
    outlives the shutdown timeout cannot keep the process alive; the document
    lease remains recoverable.
    """

    __slots__ = ("task", "finished")

    def __init__(self, task: asyncio.Future, finished: threading.Event) -> None:
        self.task = task
        self.finished = finished

    @classmethod
    def start(cls, func, *args, **kwargs) -> "_BlockingWorker":
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        finished = threading.Event()

        def run():
            try:
                result = func(*args, **kwargs)
            except BaseException as error:
                _resolve_worker_future(loop, future, error=error)
            else:
                _resolve_worker_future(loop, future, result=result)
            finally:
                finished.set()

        thread = threading.Thread(
            target=run,
            name="memora-ingestion",
            daemon=True,
        )
        thread.start()
        return cls(future, finished)


class _CleanupPlan:
    """What a detached cleanup may remove, and when that is known to be safe.

    Attempt-specific conversion output can always be removed once the worker
    thread finishes. The shared upload is removed only after the latest
    authoritative document state says it is no longer needed.
    """

    __slots__ = ("decided", "source_decision", "source_path", "temp_paths", "workers")

    def __init__(
        self,
        *,
        temp_paths: list[str],
        source_path: str,
        workers: list[threading.Event],
        source_decision: Callable[[], Awaitable[bool]],
    ) -> None:
        self.temp_paths = temp_paths
        self.source_path = source_path
        self.workers = workers
        self.source_decision = source_decision
        self.decided = asyncio.Event()


def _track_background(task: asyncio.Task) -> None:
    """Keeps a shielded task alive and logs failures that nobody awaits."""
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_background_done)


def _background_done(task: asyncio.Task) -> None:
    _BACKGROUND_TASKS.discard(task)
    if task.cancelled():
        return
    error = task.exception()
    if error is not None:
        logger.error(
            "Background ingestion task failed",
            exc_info=(type(error), error, error.__traceback__),
        )


def _cleanup_done(task: asyncio.Task) -> None:
    _CLEANUP_TASKS.discard(task)
    if task.cancelled():
        return
    error = task.exception()
    if error is not None:
        logger.error(
            "Detached ingestion cleanup failed",
            exc_info=(type(error), error, error.__traceback__),
        )


async def _wait_for_worker(finished: threading.Event) -> None:
    """Waits for a worker without creating another executor thread.

    A polling wait is cancellable, so shutdown can stop the cleanup task even
    if the conversion thread is still running.
    """
    while not finished.is_set():
        await asyncio.sleep(0.05)


async def _run_detached_cleanup(plan: _CleanupPlan) -> None:
    """Waits for the worker and the ownership decision, then removes files."""
    for finished in plan.workers:
        await _wait_for_worker(finished)
    await plan.decided.wait()

    try:
        remove_source = await plan.source_decision()
    except asyncio.CancelledError:
        raise
    except Exception:
        # A database that cannot confirm ownership must never cause deletion.
        logger.warning(
            "Could not determine cleanup ownership for %s",
            plan.source_path,
            exc_info=True,
        )
        remove_source = False

    paths = list(plan.temp_paths)
    if remove_source:
        paths.append(plan.source_path)
    # Deletion can be slow on network filesystems; keep it off the event loop.
    await asyncio.to_thread(ProcessFile._cleanup, paths)


def _defer_cleanup(plan: _CleanupPlan) -> None:
    """Schedules cleanup after cancellation without blocking the canceller."""
    task = asyncio.create_task(_run_detached_cleanup(plan))
    _CLEANUP_TASKS.add(task)
    task.add_done_callback(_cleanup_done)


async def wait_for_cleanup_tasks(timeout: float | None = None) -> bool:
    """Waits for deferred cleanup and status writes.

    Returns ``True`` when every tracked task finished, or ``False`` when the
    optional timeout expired. The caller decides whether to cancel outstanding
    tasks; tests use the no-timeout form.
    """
    loop = asyncio.get_running_loop()
    deadline = None if timeout is None else loop.time() + timeout

    while _CLEANUP_TASKS or _BACKGROUND_TASKS:
        tasks = list(_CLEANUP_TASKS | _BACKGROUND_TASKS)
        if deadline is None:
            await asyncio.gather(*tasks, return_exceptions=True)
            continue

        remaining = deadline - loop.time()
        if remaining <= 0:
            return False

        done, _ = await asyncio.wait(tasks, timeout=remaining)
        for task in done:
            if not task.cancelled():
                # Observe the exception; the done callback also logs it.
                task.exception()

    return True


async def shutdown_cleanup_tasks(timeout: float) -> None:
    """Finishes detached ingestion work before database resources are closed.

    Tasks that do not finish within the timeout are cancelled. A cancelled
    cleanup task never deletes a file it has not already proven safe, and a
    cancelled status write leaves the document lease recoverable.
    """
    try:
        if await wait_for_cleanup_tasks(timeout):
            return
    except asyncio.CancelledError:
        raise
    except Exception:
        # Shutdown must still make progress; cancel what remains below.
        logger.exception("Failed while waiting for ingestion tasks during shutdown")

    pending = list(_CLEANUP_TASKS | _BACKGROUND_TASKS)
    if not pending:
        return

    logger.warning(
        "Shutdown timeout after %.1fs: cancelling %d outstanding ingestion task(s)",
        timeout,
        len(pending),
    )
    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)


class ProcessFile:
    def __init__(
        self,
        doc_converter=_doc_to_md,
        chunker=chunk_text,
        embedder=embed_documents,
        *,
        session_factory=AsyncSessionLocal,
        limiter: IngestionLimiter | None = None,
        lease_seconds: int | None = None,
    ):
        self.doc_to_md = doc_converter
        self.chunk_text = chunker
        self.embed_documents = embedder
        self.session_factory = session_factory
        self.limiter = limiter or ingestion_limiter
        self.lease_seconds = lease_seconds or settings.INGEST_LEASE_SECONDS

    async def upload_file(
        self,
        file_path: str,
        document_id: uuid.UUID | str | None = None,
        db_batch_size: int | None = None,
        attempt_id: uuid.UUID | str | None = None,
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
            attempt_id: Identifies the worker that owns this PROCESSING row.
                When supplied, every status/chunk write is fenced on it so an
                old worker cannot overwrite a recovered attempt.

        Returns:
            A human-readable SUCCESS/FAILED status. Background task callers
            ignore it, but it keeps the pipeline directly testable.
        """
        db_batch_size = db_batch_size or settings.INGEST_BATCH_SIZE
        source_path = file_path
        temp_outputs: list[str] = []
        workers: list[_BlockingWorker] = []
        cancelled = False
        attempt = uuid.UUID(str(attempt_id)) if attempt_id is not None else None
        # The shared upload is removed only once this attempt has recorded a
        # terminal status. A stale attempt whose row was recovered must leave
        # the source behind for the new owner. Calls without an attempt id are
        # the legacy direct path and keep their original behaviour.
        remove_source = attempt is None

        try:
            if document_id is None:
                prefix = os.path.basename(file_path).split("_", 1)[0]
                try:
                    document_id = uuid.UUID(prefix)
                except ValueError:
                    return "FAILED: Could not parse document ID from filename."

            document_id = uuid.UUID(str(document_id))

            heartbeat = None
            if attempt is not None:
                heartbeat = asyncio.create_task(
                    self._lease_heartbeat(document_id, attempt)
                )

            try:
                async with self.limiter.slot():
                    result, remove_source = await self._run_pipeline(
                        file_path=file_path,
                        document_id=document_id,
                        attempt_id=attempt,
                        db_batch_size=db_batch_size,
                        temp_outputs=temp_outputs,
                        workers=workers,
                    )
                    return result
            finally:
                if heartbeat is not None:
                    heartbeat.cancel()
                    with suppress(asyncio.CancelledError):
                        await heartbeat

        except asyncio.CancelledError:
            cancelled = True
            logger.info("Ingestion cancelled for document %s", document_id)
            # Schedule this before any further await: a second cancellation
            # must not be able to skip cleanup while a worker still holds the
            # files. The detached task waits for the worker's threading.Event.
            plan = _CleanupPlan(
                temp_paths=list(temp_outputs),
                source_path=source_path,
                workers=[
                    worker.finished for worker in workers if not worker.finished.is_set()
                ],
                source_decision=self._cleanup_source_decision(document_id, attempt),
            )
            _defer_cleanup(plan)

            if document_id is None:
                plan.decided.set()
            else:
                # The status write may outlive this cancelled coroutine. The
                # cleanup decision is made from the database state after this
                # write, not from its boolean result: False can mean deleted,
                # terminal, or owned by a newer attempt.
                mark_task = asyncio.create_task(
                    self._mark_failed(
                        document_id,
                        INGESTION_INTERRUPTED_MESSAGE,
                        attempt_id=attempt,
                    )
                )
                _track_background(mark_task)

                def settle(task: asyncio.Task) -> None:
                    plan.decided.set()

                mark_task.add_done_callback(settle)
                try:
                    await asyncio.shield(mark_task)
                except asyncio.CancelledError:
                    # The task keeps running and is tracked; the detached
                    # cleanup waits for its decision.
                    pass
                except Exception:
                    # The write failed; it is already tracked/logged and the
                    # detached cleanup will query the row before deciding.
                    pass
            raise

        except Exception as e:  # noqa: BLE001
            category = classify_database_error(e)
            transient_database = (
                category is not None and category not in NON_RETRYABLE_CATEGORIES
            )
            if category is not None:
                logger.warning(
                    "Ingestion failed for document %s: database unavailable (%s)",
                    document_id,
                    category,
                    exc_info=True,
                )
            else:
                logger.exception("Ingestion failed for document %s", document_id)

            if transient_database:
                # The heartbeat has stopped, so the lease will expire and the
                # recovery loop will retry this attempt. Marking the row FAILED
                # here would turn a temporary outage into a permanent failure,
                # and deleting the source would make that retry impossible.
                remove_source = False
                return (
                    "FAILED: The database was unavailable; ingestion will be "
                    "retried after its lease expires."
                )

            # The stored message reaches API clients and the LLM through
            # DocumentResponse and metadata_filter, so only the safe summary is
            # persisted; the traceback stays in the log.
            message = client_message(e)
            if document_id:
                owned = await self._mark_failed_best_effort(
                    document_id,
                    message,
                    attempt_id=attempt,
                )
                if attempt is None or owned is True:
                    remove_source = True
                elif owned is False:
                    # Another attempt may be reading the shared upload, or the
                    # row may be terminal/deleted.
                    remove_source = await self._source_removal_allowed(
                        document_id,
                        attempt,
                    )
                else:
                    # The status write itself failed. The row may still be
                    # PROCESSING under this attempt, so keep the source for
                    # lease recovery; a leaked file is safer than a retry that
                    # cannot read its input.
                    remove_source = False
            return f"FAILED: {message}"

        finally:
            # On cancellation the detached cleanup owns these paths. On every
            # other path the awaited workers have already finished, so it is
            # safe to remove them immediately. Conversion output is
            # attempt-specific and can never be read by another attempt.
            if not cancelled:
                paths = list(temp_outputs)
                if remove_source:
                    paths.append(source_path)
                if paths:
                    await asyncio.to_thread(self._cleanup, paths)

    async def _run_pipeline(
        self,
        *,
        file_path: str,
        document_id: uuid.UUID,
        attempt_id: uuid.UUID | None,
        db_batch_size: int,
        temp_outputs: list[str],
        workers: list[_BlockingWorker],
    ) -> tuple[str, bool]:
        """Returns ``(human_result, may_remove_source_upload)``."""
        # Phase 1: read only the metadata needed outside the database phase.
        filename = await self._fetch_filename(document_id, attempt_id)
        if filename is None:
            return (
                (
                    f"FAILED: Document {document_id} was not found or is no longer "
                    "owned by this ingestion attempt."
                ),
                await self._source_removal_allowed(document_id, attempt_id),
            )

        md_path = await self._convert_to_markdown(
            file_path=file_path,
            document_id=document_id,
            attempt_id=attempt_id,
            temp_outputs=temp_outputs,
            workers=workers,
        )

        # No database session is open here. These are the expensive steps.
        chunks = await self._run_blocking(self.chunk_text, md_path, workers=workers)
        if not chunks:
            raise SafeError(
                "No content chunks produced from document. The file may "
                "be empty or contain no extractable text."
            )

        if len(chunks) > settings.MAX_CHUNKS_PER_DOCUMENT:
            raise SafeError(
                f"The document produced {len(chunks)} chunks, exceeding the "
                f"{settings.MAX_CHUNKS_PER_DOCUMENT}-chunk limit."
            )

        chunk_contents = [chunk.page_content for chunk in chunks]

        # Billing is fenced on the attempt id, like every status write: the
        # endpoint always supplies one, while direct legacy calls without an
        # attempt (tests, scripts) are unbilled. The balance is read in a
        # short session and closed before embedding starts, so the expensive
        # phase still runs with no database session open.
        estimated_tokens, cost_units = embedding_cost_units(chunk_contents)
        owner_id: uuid.UUID | None = None
        if attempt_id is not None:
            owner_id = await self._fetch_owner_id(document_id, attempt_id)
            if owner_id is not None:
                balance = await self._fetch_balance(owner_id)
                if balance < cost_units:
                    raise SafeError("Not enough credits to index this document")

        embeddings = await self.embed_documents(chunk_contents)

        if not embeddings or len(embeddings) != len(chunks):
            raise SafeError(
                f"Embedding count mismatch: {len(embeddings)} embeddings "
                f"for {len(chunks)} chunks."
            )

        # Phase 2: a new short session performs the atomic replacement. The
        # document is re-checked here because it may have been deleted while
        # conversion or embedding was running, and ownership is fenced on the
        # attempt id so a recovered worker cannot write stale results.
        stored = await self._replace_chunks(
            document_id=document_id,
            attempt_id=attempt_id,
            filename=filename,
            chunks=chunks,
            embeddings=embeddings,
            db_batch_size=db_batch_size,
        )
        if not stored:
            return (
                (
                    f"FAILED: Document {document_id} was deleted or recovered by a "
                    "newer attempt before ingestion completed; no chunks were stored."
                ),
                await self._source_removal_allowed(document_id, attempt_id),
            )

        # Charge only after the chunks are stored. The ref is deterministic
        # per (document, attempt), so a recovered attempt that re-embeds
        # cannot double-charge; a failed embedding never reaches this point.
        if owner_id is not None:
            await self._settle_ingestion(
                owner_id=owner_id,
                cost_units=cost_units,
                document_id=document_id,
                attempt_id=attempt_id,
                chunk_count=len(chunks),
                estimated_tokens=estimated_tokens,
            )

        logger.info("Ingested document %s: %s chunks", document_id, len(chunks))
        return (
            (
                f"SUCCESS: Document {document_id} processed successfully — "
                f"{len(chunks)} chunks created and embedded."
            ),
            True,
        )

    async def _fetch_filename(
        self,
        document_id: uuid.UUID,
        attempt_id: uuid.UUID | None,
    ) -> str | None:
        """Short read-only session. It is closed before conversion starts."""
        async with self.session_factory() as db_session:
            stmt = select(Document.filename).where(
                Document.id == document_id,
                Document.status == DocumentStatus.PROCESSING.value,
            )
            if attempt_id is not None:
                stmt = stmt.where(Document.ingestion_attempt_id == attempt_id)

            result = await db_session.execute(stmt)
            filename = result.scalar_one_or_none()
            return str(filename) if filename is not None else None

    async def _fetch_owner_id(
        self,
        document_id: uuid.UUID,
        attempt_id: uuid.UUID,
    ) -> uuid.UUID | None:
        """Short read-only session returning the document owner's user id."""
        async with self.session_factory() as db_session:
            stmt = select(Document.user_id).where(
                Document.id == document_id,
                Document.status == DocumentStatus.PROCESSING.value,
                Document.ingestion_attempt_id == attempt_id,
            )
            result = await db_session.execute(stmt)
            owner_id = result.scalar_one_or_none()
            return uuid.UUID(str(owner_id)) if owner_id is not None else None

    async def _fetch_balance(self, owner_id: uuid.UUID) -> int:
        """Short session returning the owner's current credit balance."""
        async with self.session_factory() as db_session:
            return await get_balance(db_session, owner_id)

    async def _settle_ingestion(
        self,
        *,
        owner_id: uuid.UUID,
        cost_units: int,
        document_id: uuid.UUID,
        attempt_id: uuid.UUID | None,
        chunk_count: int,
        estimated_tokens: int,
    ) -> None:
        """Charge the embedding cost once for this (document, attempt)."""
        async with self.session_factory() as db_session:
            charged = await settle_usage(
                db_session,
                owner_id,
                cost_units,
                f"ingest:{document_id}:{attempt_id}",
                meta={
                    "ingest": {
                        "chunks": chunk_count,
                        "estimated_tokens": estimated_tokens,
                    }
                },
            )
        logger.info(
            "Settled ingestion for document %s: %s units charged",
            document_id,
            charged,
        )

    async def _convert_to_markdown(
        self,
        *,
        file_path: str,
        document_id: uuid.UUID,
        attempt_id: uuid.UUID | None,
        temp_outputs: list[str],
        workers: list[_BlockingWorker],
    ) -> str:
        file_ext = os.path.splitext(file_path)[1].lower()
        # Output is namespaced per attempt. A recovered attempt may run while
        # an older worker is still finishing; sharing these paths would let one
        # attempt overwrite or delete the other's conversion output.
        run_key = str(attempt_id) if attempt_id is not None else "local"

        if file_ext == ".pdf":
            base_dir = os.path.dirname(file_path)
            output_md = os.path.join(base_dir, f"{document_id}_{run_key}_converted.md")
            image_dir = os.path.join(base_dir, f"{document_id}_{run_key}_images")
            temp_outputs.extend([output_md, image_dir])

            # PDF conversion is CPU- and disk-bound; running it inline would
            # stall the event loop for every other request.
            conversion_result = await self._run_blocking(
                self.doc_to_md,
                file_path,
                output_md=output_md,
                image_dir=image_dir,
                extract_images=settings.EXTRACT_IMAGES,
                workers=workers,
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
            output_md = os.path.join(base_dir, f"{document_id}_{run_key}_converted.md")
            temp_outputs.append(output_md)

            conversion_result = await self._run_blocking(
                _docx_to_md,
                file_path,
                output_md=output_md,
                workers=workers,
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

    @staticmethod
    async def _run_blocking(func, /, *args, workers: list[_BlockingWorker], **kwargs):
        worker = _BlockingWorker.start(func, *args, **kwargs)
        workers.append(worker)
        return await worker.task

    async def _replace_chunks(
        self,
        *,
        document_id: uuid.UUID,
        attempt_id: uuid.UUID | None,
        filename: str,
        chunks,
        embeddings: list[list[float]],
        db_batch_size: int,
    ) -> bool:
        """Deletes old chunks and stores new ones in one transaction.

        Returns False when the document no longer exists, is no longer
        PROCESSING, or is owned by a newer attempt. Any database error is
        rolled back and re-raised so the caller can mark the document FAILED.
        """
        async with self.session_factory() as db_session:
            try:
                stmt = select(Document).where(
                    Document.id == document_id,
                    Document.status == DocumentStatus.PROCESSING.value,
                )
                if attempt_id is not None:
                    stmt = stmt.where(Document.ingestion_attempt_id == attempt_id)
                stmt = stmt.with_for_update()

                result = await db_session.execute(stmt)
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
                doc.ingestion_attempt_id = None
                doc.ingestion_lease_expires_at = None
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

    async def _lease_heartbeat(self, document_id: uuid.UUID, attempt_id: uuid.UUID) -> None:
        """Renews the lease while the pipeline is alive.

        A failed renewal is logged but not fatal: the pipeline may still
        finish, and its fenced writes will fail safely if another worker has
        already recovered the row.
        """
        interval = max(1.0, self.lease_seconds / 3)
        while True:
            await asyncio.sleep(interval)
            try:
                renewed = await self._renew_lease(document_id, attempt_id)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning(
                    "Could not renew ingestion lease for document %s",
                    document_id,
                    exc_info=True,
                )
                continue

            if not renewed:
                logger.info(
                    "Stopped ingestion heartbeat for document %s: ownership changed",
                    document_id,
                )
                return

    async def _renew_lease(self, document_id: uuid.UUID, attempt_id: uuid.UUID) -> bool:
        async with self.session_factory() as db_session:
            stmt = (
                update(Document)
                .where(
                    Document.id == document_id,
                    Document.status == DocumentStatus.PROCESSING.value,
                    Document.ingestion_attempt_id == attempt_id,
                )
                .values(
                    ingestion_lease_expires_at=func.now()
                    + func.make_interval(0, 0, 0, 0, 0, 0, self.lease_seconds)
                )
            )
            result = await db_session.execute(stmt)
            await db_session.commit()
            return bool(result.rowcount)

    def _cleanup_source_decision(
        self,
        document_id: uuid.UUID | str | None,
        attempt_id: uuid.UUID | None,
    ) -> Callable[[], Awaitable[bool]]:
        """Builds the deferred cleanup decision for a cancelled attempt."""

        async def decide() -> bool:
            if document_id is None:
                return True
            try:
                parsed_id = uuid.UUID(str(document_id))
            except ValueError:
                return True
            return await self._source_removal_allowed(
                parsed_id,
                attempt_id,
                require_terminal=True,
            )

        return decide

    async def _source_removal_allowed(
        self,
        document_id: uuid.UUID,
        attempt_id: uuid.UUID | None,
        *,
        require_terminal: bool = False,
    ) -> bool:
        """Whether no live attempt can still need the shared upload.

        A deleted or terminal row is conclusive. A PROCESSING row is never
        safe for cancellation cleanup: it may still be owned by this attempt
        after a failed status write, or by a newer recovery attempt. The
        non-cancellation failure path can pass ``require_terminal=False``
        because it has already established that this attempt no longer owns
        the row. If the answer cannot be obtained, the source is kept: a
        leaked temporary file is preferable to deleting a file a recovering
        worker is reading.
        """
        try:
            async with self.session_factory() as db_session:
                result = await db_session.execute(
                    select(Document).where(Document.id == document_id)
                )
                document = result.scalar_one_or_none()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning(
                "Could not confirm cleanup safety for document %s",
                document_id,
                exc_info=True,
            )
            return False

        if document is None:
            return True
        if document.status != DocumentStatus.PROCESSING.value:
            return True
        if require_terminal:
            return False
        return (
            attempt_id is not None
            and document.ingestion_attempt_id == attempt_id
        )

    async def _mark_failed_best_effort(
        self,
        document_id: uuid.UUID,
        message: str,
        *,
        attempt_id: uuid.UUID | None = None,
    ) -> bool | None:
        """Records the failure on the document row without hiding the original.

        Returns ``True`` when this attempt still owned the row and made it
        terminal, ``False`` when the row was gone or owned by a newer attempt,
        and ``None`` when the status write itself failed. The distinction
        matters for cleanup: a write failure can leave the row PROCESSING, and
        its recovery still needs the source file.

        ``asyncio.shield`` gives the status update a chance to finish when the
        pipeline itself was cancelled; if a second cancellation wins, the
        shielded task is tracked so it is neither garbage-collected nor silent
        about its eventual failure.
        """
        task = asyncio.create_task(
            self._mark_failed(
                document_id,
                message,
                attempt_id=attempt_id,
            )
        )
        try:
            return bool(await asyncio.shield(task))
        except asyncio.CancelledError:
            _track_background(task)
            raise
        except Exception:
            logger.exception("Could not mark document %s as failed", document_id)
            return None

    async def _mark_failed(
        self,
        document_id: uuid.UUID,
        message: str,
        *,
        attempt_id: uuid.UUID | None = None,
    ) -> bool:
        safe_message = client_message(SafeError(message))[:2000]
        async with self.session_factory() as db_session:
            stmt = update(Document).where(
                Document.id == document_id,
                Document.status == DocumentStatus.PROCESSING.value,
            )
            if attempt_id is not None:
                stmt = stmt.where(Document.ingestion_attempt_id == attempt_id)

            result = await db_session.execute(
                stmt.values(
                    status=DocumentStatus.FAILED.value,
                    error_message=safe_message,
                    ingestion_attempt_id=None,
                    ingestion_lease_expires_at=None,
                )
            )
            await db_session.commit()
            return bool(result.rowcount)

    @staticmethod
    def cleanup_document_files(document_id: uuid.UUID, filename: str) -> None:
        """Best-effort removal of a deleted document's temporary files.

        Called after the database row is gone. A worker that is still reading
        the source keeps doing so on POSIX (unlinking an open file is safe) or
        makes the delete fail harmlessly on Windows; the worker cleans the rest
        when it finishes. The glob only matches this document's UUID prefix.
        """
        base = settings.UPLOAD_DIR
        paths = [os.path.join(base, f"{document_id}_{filename}")]
        paths.extend(glob.glob(os.path.join(base, f"{document_id}_*_converted.md")))
        paths.extend(glob.glob(os.path.join(base, f"{document_id}_*_images")))
        # Pre-attempt-fencing names, for files left by an older deployment.
        paths.extend(
            [
                os.path.join(base, f"{document_id}_converted.md"),
                os.path.join(base, f"{document_id}_images"),
            ]
        )
        ProcessFile._cleanup(paths)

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
                logger.warning(
                    "Could not clean up temporary ingestion path %s",
                    path,
                    exc_info=True,
                )


class StaleIngestionRecovery:
    """Claims expired PROCESSING rows and restarts their ingestion.

    Ownership is a database lease, not an in-memory registry, so any backend
    instance can recover a row after another instance crashes. The claim is a
    single conditional ``UPDATE ... RETURNING``; every later write is fenced on
    the attempt id it generated. A deleted document simply produces no claimed
    row, so recovery cannot resurrect it.

    Limits that remain:

    * ``INGEST_CONCURRENCY`` is per process; multiple instances each get their
      own allowance.
    * If the source upload was already cleaned up, the row is marked FAILED and
      the user must re-upload.
    * A retry restarts the whole pipeline; chunk replacement is atomic, so an
      interrupted attempt cannot leave duplicate chunks.
    """

    def __init__(
        self,
        *,
        session_factory=AsyncSessionLocal,
        processor_factory=ProcessFile,
        upload_dir: str | None = None,
        lease_seconds: int | None = None,
        interval_seconds: int | None = None,
        batch_size: int = RECOVERY_BATCH_SIZE,
    ) -> None:
        self.session_factory = session_factory
        self.processor_factory = processor_factory
        self.upload_dir = upload_dir or settings.UPLOAD_DIR
        self.lease_seconds = lease_seconds or settings.INGEST_LEASE_SECONDS
        self.interval_seconds = (
            interval_seconds or settings.INGEST_RECOVERY_INTERVAL_SECONDS
        )
        self.batch_size = batch_size
        self._loop_task: asyncio.Task | None = None
        self._worker_tasks: set[asyncio.Task] = set()
        self._stopping = False

    async def start(self) -> None:
        """Runs one recovery pass, then polls until ``stop`` is called."""
        if self._loop_task is not None:
            return

        self._stopping = False
        try:
            await self.run_once()
        except asyncio.CancelledError:
            raise
        except Exception:
            # Do not prevent startup because PostgreSQL is temporarily down;
            # readiness already reports that state and the next pass retries.
            logger.exception("Initial stale ingestion recovery pass failed")

        try:
            await self.sweep_orphaned_uploads()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Initial upload orphan sweep failed")

        self._loop_task = asyncio.create_task(self._run_forever())

    async def stop(self) -> None:
        """Stops the recovery loop and every recovered pipeline.

        Safe to call repeatedly. A worker cancelled here leaves its lease in
        place; the next process can recover the row if its status write did not
        finish.
        """
        self._stopping = True

        task = self._loop_task
        self._loop_task = None
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

        # Recovered pipelines are separate tasks. Cancel them before the
        # lifespan disposes the engine; any status write that cannot finish is
        # protected by the row's lease and will be recovered on next start.
        # Loop because a cancellation handler can add another tracked task.
        loop = asyncio.get_running_loop()
        deadline = loop.time() + settings.INGEST_SHUTDOWN_TIMEOUT_SECONDS
        while self._worker_tasks:
            workers = list(self._worker_tasks)
            for worker in workers:
                worker.cancel()

            remaining = deadline - loop.time()
            if remaining <= 0:
                logger.warning(
                    "Recovery shutdown timeout: %d worker(s) still active",
                    len(workers),
                )
                break

            await asyncio.wait(workers, timeout=remaining)

    async def _run_forever(self) -> None:
        while True:
            await asyncio.sleep(self.interval_seconds)
            try:
                await self.run_once()
                await self.sweep_orphaned_uploads()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Stale ingestion recovery pass failed")

    async def run_once(self) -> list[uuid.UUID]:
        """Claims and starts up to ``batch_size`` expired rows.

        Returns the ids that were claimed. Calling it concurrently from several
        processes is safe: row locks plus the attempt-id fence ensure at most
        one worker can eventually store a given attempt.
        """
        if self._stopping:
            return []

        claimed = await self._claim_expired()
        started: list[uuid.UUID] = []
        for document_id, filename, attempt_id in claimed:
            if self._stopping:
                # The claim already renewed the lease. Leaving the row
                # PROCESSING lets the next process recover it.
                break

            source = os.path.join(self.upload_dir, f"{document_id}_{filename}")
            if not os.path.isfile(source):
                logger.warning(
                    "Cannot recover document %s: source upload is missing", document_id
                )
                await self._mark_recovery_failed(
                    document_id,
                    attempt_id,
                    MISSING_SOURCE_MESSAGE,
                )
                started.append(document_id)
                continue

            task = asyncio.create_task(
                self.processor_factory().upload_file(
                    source,
                    document_id=document_id,
                    attempt_id=attempt_id,
                )
            )
            self._worker_tasks.add(task)
            task.add_done_callback(self._worker_done)
            started.append(document_id)

        return started

    async def _claim_expired(self) -> list[tuple[uuid.UUID, str, uuid.UUID]]:
        expired = or_(
            Document.ingestion_lease_expires_at.is_(None),
            Document.ingestion_lease_expires_at < func.now(),
        )
        candidate_ids = (
            select(Document.id)
            .where(
                Document.status == DocumentStatus.PROCESSING.value,
                expired,
            )
            .order_by(Document.created_at)
            .limit(self.batch_size)
            .with_for_update(skip_locked=True)
        )
        stmt = (
            update(Document)
            # Re-check expiry and status in the outer statement. The inner
            # SELECT holds row locks and skips rows another recovery pass
            # locked, but the outer predicate is a second guard against a
            # row whose lease was renewed between the two steps.
            .where(
                Document.id.in_(candidate_ids),
                Document.status == DocumentStatus.PROCESSING.value,
                expired,
            )
            .values(
                ingestion_attempt_id=func.gen_random_uuid(),
                ingestion_lease_expires_at=func.now()
                + func.make_interval(0, 0, 0, 0, 0, 0, self.lease_seconds),
            )
            .returning(
                Document.id,
                Document.filename,
                Document.ingestion_attempt_id,
            )
        )

        async with self.session_factory() as db_session:
            result = await db_session.execute(stmt)
            rows = result.all()
            await db_session.commit()
            return [
                (row[0], str(row[1]), row[2])
                for row in rows
                if row[2] is not None
            ]

    async def sweep_orphaned_uploads(self) -> int:
        """Removes temporary ingestion files with no PROCESSING document row.

        A crash can leave three kinds of files behind: a source written before
        its database row was committed, a source whose row is already
        terminal, and conversion output from an interrupted attempt. The
        source of a ``PROCESSING`` row is deliberately kept because recovery
        needs it.

        Only entries older than ``UPLOAD_ORPHAN_MAX_AGE_SECONDS`` are
        considered, so a file that is being written by an in-flight upload
        (whose row may not be committed yet) is never touched. Every file name
        starts with the document UUID, which is the only part inspected.

        Returns the number of entries removed. A removal failure is logged and
        retried on the next pass.
        """
        if self._stopping:
            return 0

        cutoff = time.time() - settings.UPLOAD_ORPHAN_MAX_AGE_SECONDS

        def _discover() -> dict[uuid.UUID, list[str]]:
            candidates: dict[uuid.UUID, list[str]] = {}
            # The whole scan is filesystem work (isdir, scandir, stat), so run
            # all of it in one worker thread rather than iterating here.
            if not os.path.isdir(self.upload_dir):
                return candidates
            with os.scandir(self.upload_dir) as entries:
                for entry in entries:
                    name = entry.name
                    if len(name) < 38 or name[36] != "_":
                        continue
                    try:
                        document_id = uuid.UUID(name[:36])
                    except ValueError:
                        continue
                    try:
                        if entry.stat(follow_symlinks=False).st_mtime > cutoff:
                            continue
                    except OSError:
                        continue
                    candidates.setdefault(document_id, []).append(entry.path)
            return candidates

        candidates = await asyncio.to_thread(_discover)

        if not candidates:
            return 0

        async with self.session_factory() as db_session:
            result = await db_session.execute(
                select(Document.id).where(
                    Document.id.in_(list(candidates)),
                    Document.status == DocumentStatus.PROCESSING.value,
                )
            )
            active = {row[0] for row in result.all()}

        orphaned = [
            path
            for document_id, paths in candidates.items()
            if document_id not in active
            for path in paths
        ]
        if not orphaned:
            return 0

        await asyncio.to_thread(ProcessFile._cleanup, orphaned)
        logger.info("Removed %d orphaned upload path(s)", len(orphaned))
        return len(orphaned)

    async def _mark_recovery_failed(
        self,
        document_id: uuid.UUID,
        attempt_id: uuid.UUID,
        message: str,
    ) -> None:
        """Marks a claimed row FAILED, but only while this attempt still owns it."""
        safe_message = client_message(SafeError(message))[:2000]
        async with self.session_factory() as db_session:
            stmt = (
                update(Document)
                .where(
                    Document.id == document_id,
                    Document.status == DocumentStatus.PROCESSING.value,
                    Document.ingestion_attempt_id == attempt_id,
                )
                .values(
                    status=DocumentStatus.FAILED.value,
                    error_message=safe_message,
                    ingestion_attempt_id=None,
                    ingestion_lease_expires_at=None,
                )
            )
            await db_session.execute(stmt)
            await db_session.commit()

    def _worker_done(self, task: asyncio.Task) -> None:
        self._worker_tasks.discard(task)
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            logger.error(
                "Recovered ingestion task failed unexpectedly",
                exc_info=(type(error), error, error.__traceback__),
            )
