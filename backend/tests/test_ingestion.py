"""Ingestion lifecycle, atomicity, cleanup and concurrency tests.

These use an in-memory session stand-in. They assert the properties that the
reported outage made important: no database connection is held during PDF
conversion or Cohere embedding, chunk replacement is one transaction, a deleted
document is re-checked before writing, cleanup happens on every path, and the
per-process limiter actually bounds concurrency.

The stand-in evaluates the simple ``WHERE id/status/attempt_id`` predicates the
pipeline uses, so attempt fencing is exercised rather than merely recorded.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import Update
from sqlalchemy.exc import OperationalError
from sqlalchemy.sql import Select
from sqlalchemy.sql.elements import BinaryExpression, BindParameter, BooleanClauseList

from core import _EMBEDDING_HINT, EmbeddingError, settings
from services.ingestion import (
    IngestionLimiter,
    ProcessFile,
    wait_for_cleanup_tasks,
)
from tests.support import FakeResult


def _where_matches(document: SimpleNamespace, statement) -> bool:
    where = getattr(statement, "whereclause", None)
    if where is None:
        return True

    clauses = where.clauses if isinstance(where, BooleanClauseList) else [where]
    for clause in clauses:
        if not isinstance(clause, BinaryExpression):
            continue
        left = clause.left
        right = clause.right
        if not getattr(left, "name", None) or not isinstance(right, BindParameter):
            continue
        actual = getattr(document, left.name, None)
        # The stand-in document is not given every UUID used by each test; the
        # id predicate is only relevant when a test explicitly sets it.
        if left.name == "id" and actual is None:
            continue
        if actual != right.value:
            return False
    return True


def _update_values(statement: Update) -> dict[str, object]:
    values: dict[str, object] = {}
    for column, bind in statement._values.items():
        if isinstance(bind, BindParameter):
            values[column.name] = bind.value
    return values


def _credit_table_of(statement) -> str | None:
    """Credit table name when a statement targets one, else None."""
    table = getattr(statement, "table", None)
    if table is not None and getattr(table, "name", None) in (
        "credit_accounts",
        "credit_ledger",
    ):
        return table.name
    try:
        entity = statement.column_descriptions[0].get("entity")
    except Exception:
        return None
    tablename = getattr(entity, "__tablename__", None)
    return tablename if tablename in ("credit_accounts", "credit_ledger") else None


class StubSession:
    def __init__(self, controller: SessionController) -> None:
        self.controller = controller
        # Sessions used only for credit reads/writes keep their commits and
        # rollbacks out of the event log the ingestion assertions inspect.
        self.credit_session = False

    async def __aenter__(self) -> StubSession:
        self.controller.active_sessions += 1
        self.controller.peak_sessions = max(
            self.controller.peak_sessions,
            self.controller.active_sessions,
        )
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        self.controller.active_sessions -= 1

    async def execute(self, statement, params=None) -> FakeResult:
        if _credit_table_of(statement) is not None:
            self.credit_session = True
            return self.controller.credit_execute(statement)
        if isinstance(statement, Select):
            return self.controller.select(statement)
        if isinstance(statement, Update):
            return self.controller.update(statement)

        self.controller.events.append("delete")
        return FakeResult()

    def add_all(self, objs) -> None:
        self.controller.events.append("add_all")
        self.controller.added.extend(objs)

    async def flush(self) -> None:
        self.controller.events.append("flush")
        if self.controller.fail_flush is not None:
            raise self.controller.fail_flush

    async def commit(self) -> None:
        if self.controller.fail_commit is not None:
            raise self.controller.fail_commit
        if not self.credit_session:
            self.controller.events.append("commit")

    async def rollback(self) -> None:
        if not self.credit_session:
            self.controller.events.append("rollback")


class SessionController:
    """Hands out sessions and mutates one in-memory document."""

    def __init__(self, document: SimpleNamespace | None = None) -> None:
        self.document = document
        self.active_sessions = 0
        self.peak_sessions = 0
        self.sessions_opened = 0
        self.selects = 0
        self.sessions: list[StubSession] = []
        self.added: list[object] = []
        self.events: list[str] = []
        self.updates: list[dict[str, object]] = []
        self.fail_flush: BaseException | None = None
        self.fail_commit: BaseException | None = None
        self.fail_update: BaseException | None = None
        self.fail_select_on: int | None = None
        self.select_error: BaseException | None = None
        self.credit_balance: int = 10_000_000
        self.ledger: list[SimpleNamespace] = []
        self._next_ledger_id = 1

    def factory(self) -> StubSession:
        self.sessions_opened += 1
        session = StubSession(self)
        self.sessions.append(session)
        return session

    def select(self, statement) -> FakeResult:
        self.selects += 1
        if self.fail_select_on == self.selects:
            raise self.select_error or RuntimeError("secondary status read failed")
        if self.document is None or not _where_matches(self.document, statement):
            return FakeResult([])

        description = statement.column_descriptions[0]
        if description.get("name") == "filename":
            return FakeResult([self.document.filename])
        if description.get("name") == "user_id":
            return FakeResult([getattr(self.document, "user_id", None)])
        return FakeResult([self.document])

    def credit_execute(self, statement) -> FakeResult:
        """Simulate the credit tables settle_usage/balance reads write."""
        from sqlalchemy import Insert, Select, Update

        if isinstance(statement, Insert):
            params = statement.compile().params
            if getattr(statement.table, "name", None) == "credit_accounts":
                return FakeResult([1])
            kind, ref = params.get("kind"), params.get("ref")
            if any(e.kind == kind and e.ref == ref for e in self.ledger):
                return FakeResult([])  # (kind, ref) unique conflict
            entry = SimpleNamespace(
                id=self._next_ledger_id,
                user_id=params.get("user_id"),
                kind=kind,
                amount=params.get("amount"),
                balance_after=params.get("balance_after"),
                ref=ref,
                meta_=params.get("meta"),
            )
            self._next_ledger_id += 1
            self.ledger.append(entry)
            return FakeResult([entry.id])

        if isinstance(statement, Update):
            values = _update_values(statement)
            if isinstance(values.get("balance"), int):
                self.credit_balance = values["balance"]
            result = FakeResult()
            result.rowcount = 1
            return result

        if isinstance(statement, Select):
            description = statement.column_descriptions[0]
            if description.get("name") == "balance":
                return FakeResult([self.credit_balance])
            binds: dict[str, object] = {}
            where = getattr(statement, "whereclause", None)
            clauses = where.clauses if isinstance(where, BooleanClauseList) else [where]
            for clause in clauses:
                if isinstance(clause, BinaryExpression) and isinstance(
                    clause.right, BindParameter
                ):
                    binds[clause.left.name] = clause.right.value
            for entry in self.ledger:
                if "id" in binds and entry.id == binds["id"]:
                    return FakeResult([entry])
                if "ref" in binds and entry.ref == binds["ref"] and entry.kind == binds.get("kind"):
                    return FakeResult([entry])
            return FakeResult([])

        return FakeResult()

    def update(self, statement: Update) -> FakeResult:
        if self.fail_update is not None:
            raise self.fail_update

        values = _update_values(statement)
        self.events.append("update")
        self.updates.append(values)
        result = FakeResult()
        result.rowcount = 0

        if self.document is None or not _where_matches(self.document, statement):
            return result

        for name, value in values.items():
            if name in {
                "status",
                "error_message",
                "ingestion_attempt_id",
                "ingestion_lease_expires_at",
            }:
                setattr(self.document, name, value)
        result.rowcount = 1
        return result


def _chunk(text: str = "hello world") -> SimpleNamespace:
    return SimpleNamespace(page_content=text, metadata={"Header 1": "Intro"})


def _document() -> SimpleNamespace:
    return SimpleNamespace(
        user_id=uuid.uuid4(),
        filename="report.txt",
        status="PROCESSING",
        error_message=None,
        ingestion_attempt_id=None,
        ingestion_lease_expires_at=None,
    )


def _write_upload(tmp_path: Path, suffix: str = ".txt", name: str = "doc") -> Path:
    upload = tmp_path / f"{name}{suffix}"
    upload.write_text("source text", encoding="utf-8")
    return upload


async def test_expensive_phases_run_without_a_database_session(tmp_path):
    doc = _document()
    controller = SessionController(doc)
    observation: list[tuple[str, int]] = []

    def chunker(path: str):
        observation.append(("chunk", controller.active_sessions))
        return [_chunk()]

    async def embedder(texts: list[str]):
        observation.append(("embed", controller.active_sessions))
        return [[0.1, 0.2, 0.3] for _ in texts]

    processor = ProcessFile(
        chunker=chunker,
        embedder=embedder,
        session_factory=controller.factory,
        limiter=IngestionLimiter(2),
    )
    upload = _write_upload(tmp_path)

    result = await processor.upload_file(str(upload), document_id=uuid.uuid4())

    assert result.startswith("SUCCESS")
    assert observation == [("chunk", 0), ("embed", 0)]
    assert controller.sessions_opened == 2
    assert len({id(session) for session in controller.sessions}) == 2
    assert controller.peak_sessions == 1
    assert "delete" in controller.events
    assert controller.events.index("delete") < controller.events.index("commit")
    assert controller.added
    chunk = controller.added[0]
    assert chunk.metadata_["source"] == "report.txt"
    assert not upload.exists()


async def test_pdf_conversion_also_runs_without_a_session_and_cleans_up_on_failure(tmp_path):
    document_id = uuid.uuid4()
    doc = _document()
    doc.filename = "report.pdf"
    controller = SessionController(doc)
    observation: list[int] = []
    conversion_threads: list[int] = []
    output_md_path: Path | None = None
    images_path: Path | None = None

    def converter(file_path, *, output_md, image_dir, extract_images):
        nonlocal output_md_path, images_path
        output_md_path = Path(output_md)
        images_path = Path(image_dir)
        observation.append(controller.active_sessions)
        conversion_threads.append(threading.get_ident())
        output_md_path.write_text("# partial", encoding="utf-8")
        images_path.mkdir(parents=True, exist_ok=True)
        raise RuntimeError("converter exploded with an internal path C:\\secret")

    processor = ProcessFile(
        doc_converter=converter,
        session_factory=controller.factory,
        limiter=IngestionLimiter(2),
    )
    upload = _write_upload(tmp_path, suffix=".pdf")

    result = await processor.upload_file(str(upload), document_id=document_id)

    assert result.startswith("FAILED")
    assert observation == [0], "conversion must not hold a session open"
    assert conversion_threads and conversion_threads[0] != threading.get_ident(), (
        "conversion must run off the event loop so API requests stay responsive"
    )
    assert not upload.exists()
    assert output_md_path is not None and not output_md_path.exists()
    assert images_path is not None and not images_path.exists()
    assert doc.status == "FAILED"
    assert "exploded" not in (doc.error_message or "")
    assert "secret" not in (doc.error_message or "")


async def test_document_deleted_mid_ingestion_is_rechecked_before_writing(tmp_path):
    doc = _document()
    controller = SessionController(doc)

    async def embedder(texts: list[str]):
        controller.document = None
        return _vectors(len(texts))

    processor = ProcessFile(
        chunker=lambda path: [_chunk()],
        embedder=embedder,
        session_factory=controller.factory,
        limiter=IngestionLimiter(2),
    )
    upload = _write_upload(tmp_path)

    result = await processor.upload_file(str(upload), document_id=uuid.uuid4())

    assert result.startswith("FAILED")
    assert "deleted" in result or "recovered" in result
    assert "delete" not in controller.events
    assert "add_all" not in controller.events
    assert "commit" not in controller.events
    assert controller.events.count("rollback") == 1
    assert not upload.exists()


async def test_too_many_chunks_are_rejected_before_embedding(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "MAX_CHUNKS_PER_DOCUMENT", 2)
    doc = _document()
    controller = SessionController(doc)
    embedded: list[str] = []

    async def embedder(texts: list[str]):
        embedded.append("called")
        return _vectors(len(texts))

    processor = ProcessFile(
        chunker=lambda path: [_chunk() for _ in range(3)],
        embedder=embedder,
        session_factory=controller.factory,
        limiter=IngestionLimiter(2),
    )
    upload = _write_upload(tmp_path)

    result = await processor.upload_file(str(upload), document_id=uuid.uuid4())

    assert result.startswith("FAILED")
    assert doc.status == "FAILED"
    assert "3 chunks" in (doc.error_message or "")
    assert "2-chunk limit" in (doc.error_message or "")
    assert embedded == []
    assert "add_all" not in controller.events
    assert not upload.exists()


async def test_failed_chunk_write_rolls_back_and_marks_the_document_failed(tmp_path):
    doc = _document()
    controller = SessionController(doc)
    controller.fail_flush = RuntimeError("insert exploded")
    processor = ProcessFile(
        chunker=lambda path: [_chunk()],
        embedder=_embed_texts,
        session_factory=controller.factory,
        limiter=IngestionLimiter(2),
    )
    upload = _write_upload(tmp_path)

    result = await processor.upload_file(str(upload), document_id=uuid.uuid4())

    assert result.startswith("FAILED")
    assert controller.events == ["delete", "add_all", "flush", "rollback", "update", "commit"]
    assert doc.status == "FAILED"
    assert "exploded" not in (doc.error_message or "")
    assert not upload.exists()


async def test_cancellation_propagates_and_records_a_failure(tmp_path):
    doc = _document()
    controller = SessionController(doc)
    entered = asyncio.Event()

    async def embedder(texts: list[str]):
        entered.set()
        await asyncio.sleep(30)
        return _vectors(len(texts))

    processor = ProcessFile(
        chunker=lambda path: [_chunk()],
        embedder=embedder,
        session_factory=controller.factory,
        limiter=IngestionLimiter(2),
    )
    upload = _write_upload(tmp_path)

    task = asyncio.create_task(processor.upload_file(str(upload), document_id=uuid.uuid4()))
    await asyncio.wait_for(entered.wait(), timeout=5)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    await wait_for_cleanup_tasks()

    assert doc.status == "FAILED"
    assert "delete" not in controller.events
    assert not upload.exists()


async def test_cancellation_during_conversion_waits_for_the_worker_before_cleanup(tmp_path):
    document_id = uuid.uuid4()
    doc = _document()
    doc.filename = "report.pdf"
    controller = SessionController(doc)
    started = threading.Event()
    release = threading.Event()
    finished = threading.Event()
    paths: dict[str, Path] = {}

    def converter(file_path, *, output_md, image_dir, extract_images):
        paths["upload"] = Path(file_path)
        paths["markdown"] = Path(output_md)
        paths["images"] = Path(image_dir)
        started.set()
        # Deterministic stand-in for a long PDF conversion. The thread keeps
        # the upload open until the test releases it.
        release.wait(timeout=10)
        paths["markdown"].write_text("# converted", encoding="utf-8")
        paths["images"].mkdir(parents=True, exist_ok=True)
        finished.set()
        return {"output_md": output_md}

    processor = ProcessFile(
        doc_converter=converter,
        chunker=lambda path: [_chunk()],
        embedder=_embed_texts,
        session_factory=controller.factory,
        limiter=IngestionLimiter(2),
    )
    upload = _write_upload(tmp_path, suffix=".pdf")

    task = asyncio.create_task(
        processor.upload_file(str(upload), document_id=document_id)
    )
    await asyncio.wait_for(asyncio.to_thread(started.wait), timeout=5)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    # The worker is still inside the conversion. Cleanup must not delete the
    # upload or the output paths it may be using.
    assert not finished.is_set()
    assert upload.exists()
    assert upload == paths["upload"]

    release.set()
    await asyncio.wait_for(asyncio.to_thread(finished.wait), timeout=5)
    await wait_for_cleanup_tasks()

    assert not upload.exists()
    assert not paths["markdown"].exists()
    assert not paths["images"].exists()
    assert doc.status == "FAILED"


async def test_repeated_cancellation_still_defers_cleanup_until_the_worker_finishes(tmp_path):
    document_id = uuid.uuid4()
    doc = _document()
    doc.filename = "report.pdf"
    controller = SessionController(doc)
    started = threading.Event()
    release = threading.Event()
    output_md_path: Path | None = None

    def converter(file_path, *, output_md, image_dir, extract_images):
        nonlocal output_md_path
        output_md_path = Path(output_md)
        started.set()
        release.wait(timeout=10)
        output_md_path.write_text("# converted", encoding="utf-8")
        return {"output_md": output_md}

    processor = ProcessFile(
        doc_converter=converter,
        chunker=lambda path: [_chunk()],
        embedder=_embed_texts,
        session_factory=controller.factory,
        limiter=IngestionLimiter(2),
    )
    upload = _write_upload(tmp_path, suffix=".pdf")

    task = asyncio.create_task(
        processor.upload_file(str(upload), document_id=document_id)
    )
    await asyncio.wait_for(asyncio.to_thread(started.wait), timeout=5)

    task.cancel()
    await asyncio.sleep(0)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert upload.exists()
    release.set()
    await wait_for_cleanup_tasks()

    assert not upload.exists()
    assert output_md_path is not None and not output_md_path.exists()


async def test_cancelled_attempt_removes_the_source_once_status_is_recorded(tmp_path):
    doc = _document()
    attempt = uuid.uuid4()
    doc.ingestion_attempt_id = attempt
    controller = SessionController(doc)
    entered = asyncio.Event()

    async def embedder(texts: list[str]):
        entered.set()
        await asyncio.sleep(30)
        return _vectors(len(texts))

    processor = ProcessFile(
        chunker=lambda path: [_chunk()],
        embedder=embedder,
        session_factory=controller.factory,
        limiter=IngestionLimiter(2),
    )
    upload = _write_upload(tmp_path)

    task = asyncio.create_task(
        processor.upload_file(
            str(upload),
            document_id=uuid.uuid4(),
            attempt_id=attempt,
        )
    )
    await asyncio.wait_for(entered.wait(), timeout=5)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task
    await wait_for_cleanup_tasks()

    assert doc.status == "FAILED"
    assert doc.ingestion_attempt_id is None
    assert not upload.exists()


async def test_cancelled_attempt_keeps_the_source_if_status_cannot_be_recorded(tmp_path):
    doc = _document()
    attempt = uuid.uuid4()
    doc.ingestion_attempt_id = attempt
    controller = SessionController(doc)
    controller.fail_update = RuntimeError("status database is unavailable")
    entered = asyncio.Event()

    async def embedder(texts: list[str]):
        entered.set()
        await asyncio.sleep(30)
        return _vectors(len(texts))

    processor = ProcessFile(
        chunker=lambda path: [_chunk()],
        embedder=embedder,
        session_factory=controller.factory,
        limiter=IngestionLimiter(2),
    )
    upload = _write_upload(tmp_path)

    task = asyncio.create_task(
        processor.upload_file(
            str(upload),
            document_id=uuid.uuid4(),
            attempt_id=attempt,
        )
    )
    await asyncio.wait_for(entered.wait(), timeout=5)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task
    await wait_for_cleanup_tasks()

    # The row is still PROCESSING and its lease will let recovery retry. The
    # source must survive so the retry is possible.
    assert doc.status == "PROCESSING"
    assert doc.ingestion_attempt_id == attempt
    assert upload.exists()


async def test_transient_database_outage_leaves_the_row_for_lease_recovery(tmp_path):
    """A short outage must not become a permanent FAILED document."""
    doc = _document()
    attempt = uuid.uuid4()
    doc.ingestion_attempt_id = attempt
    controller = SessionController(doc)
    controller.fail_select_on = 1
    controller.select_error = OperationalError(
        "SELECT",
        {},
        ConnectionResetError("connection lost"),
    )
    processor = ProcessFile(
        chunker=lambda path: [_chunk()],
        embedder=_embed_texts,
        session_factory=controller.factory,
        limiter=IngestionLimiter(2),
    )
    upload = _write_upload(tmp_path)

    result = await processor.upload_file(
        str(upload),
        document_id=uuid.uuid4(),
        attempt_id=attempt,
    )

    assert "retried" in result
    assert doc.status == "PROCESSING"
    assert doc.ingestion_attempt_id == attempt
    assert controller.updates == []
    # The recovery worker needs the original upload after the lease expires.
    assert upload.exists()


async def test_failed_status_write_keeps_the_source_for_recovery(tmp_path):
    doc = _document()
    attempt = uuid.uuid4()
    doc.ingestion_attempt_id = attempt
    controller = SessionController(doc)
    controller.fail_update = RuntimeError("status database is unavailable")

    async def embedder(texts: list[str]):
        raise RuntimeError("embedding failed")

    processor = ProcessFile(
        chunker=lambda path: [_chunk()],
        embedder=embedder,
        session_factory=controller.factory,
        limiter=IngestionLimiter(2),
    )
    upload = _write_upload(tmp_path)

    result = await processor.upload_file(
        str(upload),
        document_id=uuid.uuid4(),
        attempt_id=attempt,
    )

    assert result.startswith("FAILED")
    assert doc.status == "PROCESSING"
    assert doc.ingestion_attempt_id == attempt
    # The row may still be PROCESSING, so recovery must be able to read this.
    assert upload.exists()


def _blocked_pdf_processor(controller):
    started = threading.Event()
    release = threading.Event()
    paths: dict[str, Path] = {}

    def converter(file_path, *, output_md, image_dir, extract_images):
        paths["upload"] = Path(file_path)
        paths["markdown"] = Path(output_md)
        paths["images"] = Path(image_dir)
        started.set()
        release.wait(timeout=10)
        paths["markdown"].write_text("# converted", encoding="utf-8")
        paths["images"].mkdir(parents=True, exist_ok=True)
        return {"output_md": output_md}

    processor = ProcessFile(
        doc_converter=converter,
        chunker=lambda path: [_chunk()],
        embedder=_embed_texts,
        session_factory=controller.factory,
        limiter=IngestionLimiter(2),
    )
    return processor, started, release, paths


async def test_cancelled_attempt_removes_source_after_document_deletion(tmp_path):
    doc = _document()
    doc.filename = "report.pdf"
    attempt = uuid.uuid4()
    doc.ingestion_attempt_id = attempt
    controller = SessionController(doc)
    processor, started, release, paths = _blocked_pdf_processor(controller)
    upload = _write_upload(tmp_path, suffix=".pdf")

    task = asyncio.create_task(
        processor.upload_file(
            str(upload),
            document_id=uuid.uuid4(),
            attempt_id=attempt,
        )
    )
    await asyncio.wait_for(asyncio.to_thread(started.wait), timeout=5)

    # The deletion endpoint removed the row while the conversion thread still
    # held the source open. The status update now matches no row.
    controller.document = None
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    release.set()
    await wait_for_cleanup_tasks()
    # Cleanup is idempotent and must not fail on a second pass.
    await wait_for_cleanup_tasks()

    assert not upload.exists()
    assert not paths["markdown"].exists()
    assert not paths["images"].exists()


async def test_cancelled_attempt_keeps_source_owned_by_a_newer_attempt(tmp_path):
    doc = _document()
    doc.filename = "report.pdf"
    attempt = uuid.uuid4()
    doc.ingestion_attempt_id = attempt
    controller = SessionController(doc)
    processor, started, release, paths = _blocked_pdf_processor(controller)
    upload = _write_upload(tmp_path, suffix=".pdf")
    newer_attempt = uuid.uuid4()

    task = asyncio.create_task(
        processor.upload_file(
            str(upload),
            document_id=uuid.uuid4(),
            attempt_id=attempt,
        )
    )
    await asyncio.wait_for(asyncio.to_thread(started.wait), timeout=5)

    doc.ingestion_attempt_id = newer_attempt
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    release.set()
    await wait_for_cleanup_tasks()

    # The newer attempt still needs the shared source; only this attempt's
    # private conversion output may be removed.
    assert upload.exists()
    assert not paths["markdown"].exists()
    assert not paths["images"].exists()


async def test_cancelled_attempt_keeps_source_when_ownership_check_fails(tmp_path):
    doc = _document()
    doc.filename = "report.pdf"
    attempt = uuid.uuid4()
    doc.ingestion_attempt_id = attempt
    controller = SessionController(doc)
    processor, started, release, paths = _blocked_pdf_processor(controller)
    upload = _write_upload(tmp_path, suffix=".pdf")

    task = asyncio.create_task(
        processor.upload_file(
            str(upload),
            document_id=uuid.uuid4(),
            attempt_id=attempt,
        )
    )
    await asyncio.wait_for(asyncio.to_thread(started.wait), timeout=5)

    # The first SELECT was the filename read; the next one is the cleanup
    # ownership check.
    controller.fail_select_on = 2
    controller.select_error = RuntimeError("database unavailable")
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    release.set()
    await wait_for_cleanup_tasks()

    assert upload.exists()
    assert not paths["markdown"].exists()
    assert not paths["images"].exists()


async def test_cancelled_attempt_keeps_source_when_status_write_fails(tmp_path):
    doc = _document()
    doc.filename = "report.pdf"
    attempt = uuid.uuid4()
    doc.ingestion_attempt_id = attempt
    controller = SessionController(doc)
    controller.fail_update = RuntimeError("status database is unavailable")
    processor, started, release, paths = _blocked_pdf_processor(controller)
    upload = _write_upload(tmp_path, suffix=".pdf")

    task = asyncio.create_task(
        processor.upload_file(
            str(upload),
            document_id=uuid.uuid4(),
            attempt_id=attempt,
        )
    )
    await asyncio.wait_for(asyncio.to_thread(started.wait), timeout=5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    release.set()
    await wait_for_cleanup_tasks()

    # The row is still PROCESSING under this attempt; recovery needs the file.
    assert doc.status == "PROCESSING"
    assert doc.ingestion_attempt_id == attempt
    assert upload.exists()
    assert not paths["markdown"].exists()
    assert not paths["images"].exists()


async def test_cancellation_during_database_write_still_cleans_up(tmp_path):
    doc = _document()
    controller = SessionController(doc)
    controller.fail_flush = asyncio.CancelledError()
    processor = ProcessFile(
        chunker=lambda path: [_chunk()],
        embedder=_embed_texts,
        session_factory=controller.factory,
        limiter=IngestionLimiter(2),
    )
    upload = _write_upload(tmp_path)

    task = asyncio.create_task(
        processor.upload_file(str(upload), document_id=uuid.uuid4())
    )

    with pytest.raises(asyncio.CancelledError):
        await task

    await wait_for_cleanup_tasks()

    assert doc.status == "FAILED"
    assert not upload.exists()


async def test_cleanup_failure_is_logged_and_does_not_hide_success(tmp_path, monkeypatch, caplog):
    doc = _document()
    controller = SessionController(doc)
    output_md_path: Path | None = None

    def converter(file_path, *, output_md, image_dir, extract_images):
        nonlocal output_md_path
        output_md_path = Path(output_md)
        output_md_path.write_text("# converted", encoding="utf-8")
        return {"output_md": output_md}

    real_remove = __import__("os").remove

    def failing_remove(path):
        if str(path).endswith("_converted.md"):
            raise PermissionError("file is locked")
        return real_remove(path)

    monkeypatch.setattr("services.ingestion.os.remove", failing_remove)

    processor = ProcessFile(
        doc_converter=converter,
        chunker=lambda path: [_chunk()],
        embedder=_embed_texts,
        session_factory=controller.factory,
        limiter=IngestionLimiter(2),
    )
    upload = _write_upload(tmp_path, suffix=".pdf")

    with caplog.at_level(logging.WARNING):
        result = await processor.upload_file(str(upload), document_id=uuid.uuid4())

    assert result.startswith("SUCCESS")
    assert "Could not clean up temporary ingestion path" in caplog.text
    assert not upload.exists()
    assert output_md_path is not None and output_md_path.exists()


async def test_pipeline_cleanup_runs_in_a_worker_thread(tmp_path, monkeypatch):
    controller = SessionController(_document())
    processor = ProcessFile(
        chunker=lambda path: [_chunk()],
        embedder=_embed_texts,
        session_factory=controller.factory,
        limiter=IngestionLimiter(2),
    )
    upload = _write_upload(tmp_path)

    calls = []
    real_to_thread = asyncio.to_thread

    async def record(func, *args, **kwargs):
        calls.append(func)
        return await real_to_thread(func, *args, **kwargs)

    monkeypatch.setattr("services.ingestion.asyncio.to_thread", record)

    result = await processor.upload_file(str(upload), document_id=uuid.uuid4())

    assert result.startswith("SUCCESS")
    assert not upload.exists()
    # File deletion (including shutil.rmtree for conversion output) is blocking
    # work and must not run on the event loop.
    assert any(
        getattr(func, "__name__", None) == "_cleanup" for func in calls
    )


async def test_limiter_bounds_concurrency_and_releases_on_error():
    limiter = IngestionLimiter(2)
    active = 0
    peak = 0

    async def job(fail: bool = False) -> None:
        nonlocal active, peak
        async with limiter.slot():
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.01)
            active -= 1
            if fail:
                raise RuntimeError("job failed")

    results = await asyncio.gather(
        *(job() for _ in range(6)),
        job(fail=True),
        return_exceptions=True,
    )

    assert peak == 2
    assert sum(isinstance(r, RuntimeError) for r in results) == 1
    assert active == 0

    async with limiter.slot():
        pass
    async with limiter.slot():
        pass


async def test_embedding_failure_marks_the_document_failed_with_a_safe_message(tmp_path):
    doc = _document()
    controller = SessionController(doc)

    async def embedder(texts: list[str]):
        raise EmbeddingError("provider said: secret internal request id 12345")

    processor = ProcessFile(
        chunker=lambda path: [_chunk()],
        embedder=embedder,
        session_factory=controller.factory,
        limiter=IngestionLimiter(2),
    )
    upload = _write_upload(tmp_path)

    result = await processor.upload_file(str(upload), document_id=uuid.uuid4())

    assert result.startswith("FAILED")
    assert doc.status == "FAILED"
    assert doc.error_message == _EMBEDDING_HINT
    assert "secret" not in (doc.error_message or "")
    assert controller.added == []
    assert not upload.exists()


async def test_status_update_failure_is_logged_without_hiding_the_original(
    tmp_path, caplog
):
    doc = _document()
    doc.filename = "report.pdf"
    controller = SessionController(doc)
    controller.fail_update = RuntimeError("secondary status update failed")

    def converter(file_path, *, output_md, image_dir, extract_images):
        raise RuntimeError("the original conversion failure")

    processor = ProcessFile(
        doc_converter=converter,
        session_factory=controller.factory,
        limiter=IngestionLimiter(2),
    )
    upload = _write_upload(tmp_path, suffix=".pdf")

    with caplog.at_level(logging.ERROR):
        result = await processor.upload_file(str(upload), document_id=uuid.uuid4())

    assert result.startswith("FAILED")
    assert "the original conversion failure" not in result
    assert "Could not mark document" in caplog.text
    assert "secondary status update failed" in caplog.text
    assert not upload.exists()


async def test_two_concurrent_uploads_do_not_share_sessions(tmp_path):
    docs = [_document(), _document()]
    controllers = [SessionController(doc) for doc in docs]
    limiter = IngestionLimiter(2)
    uploads = [
        _write_upload(tmp_path, name=f"doc{index}") for index in range(len(docs))
    ]
    processors = [
        ProcessFile(
            chunker=lambda path: [_chunk()],
            embedder=_embed_texts,
            session_factory=controller.factory,
            limiter=limiter,
        )
        for controller in controllers
    ]

    results = await asyncio.gather(
        *(
            processor.upload_file(str(upload), document_id=uuid.uuid4())
            for processor, upload in zip(processors, uploads)
        )
    )

    assert all(result.startswith("SUCCESS") for result in results)
    all_sessions = [id(session) for controller in controllers for session in controller.sessions]
    assert len(all_sessions) == 4
    assert len(set(all_sessions)) == 4
    assert all(controller.sessions_opened == 2 for controller in controllers)
    assert all(doc.status == "COMPLETED" for doc in docs)
    assert all(not upload.exists() for upload in uploads)


async def test_cancelling_a_waiter_does_not_strand_capacity():
    limiter = IngestionLimiter(1)
    holding = asyncio.Event()
    release = asyncio.Event()

    async def holder() -> None:
        async with limiter.slot():
            holding.set()
            await release.wait()

    holder_task = asyncio.create_task(holder())
    await asyncio.wait_for(holding.wait(), timeout=5)

    entered = asyncio.Event()

    async def waiter() -> None:
        async with limiter.slot():
            entered.set()

    wait_task = asyncio.create_task(waiter())
    await asyncio.sleep(0)  # let the waiter block on the semaphore
    wait_task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await wait_task

    release.set()
    await asyncio.wait_for(holder_task, timeout=5)

    assert not entered.is_set()
    async with limiter.slot():
        pass


def test_limiter_is_safe_across_event_loops():
    limiter = IngestionLimiter(1)
    acquired: list[int] = []

    async def run_once() -> None:
        async with limiter.slot():
            acquired.append(1)

    asyncio.run(run_once())
    asyncio.run(run_once())

    assert acquired == [1, 1]


async def test_attempt_mismatch_before_work_does_nothing(tmp_path):
    doc = _document()
    newer_attempt = uuid.uuid4()
    doc.ingestion_attempt_id = newer_attempt
    controller = SessionController(doc)
    processor = ProcessFile(
        chunker=lambda path: [_chunk()],
        embedder=_embed_texts,
        session_factory=controller.factory,
        limiter=IngestionLimiter(2),
    )
    upload = _write_upload(tmp_path)

    result = await processor.upload_file(
        str(upload),
        document_id=uuid.uuid4(),
        attempt_id=uuid.uuid4(),
    )

    assert result.startswith("FAILED")
    assert doc.status == "PROCESSING"
    assert doc.ingestion_attempt_id == newer_attempt
    assert controller.added == []
    # The newer attempt may still be reading the shared upload, so the stale
    # attempt must leave it for that owner to clean up.
    assert upload.exists()


async def test_old_attempt_cannot_store_chunks_after_recovery(tmp_path):
    doc = _document()
    old_attempt = uuid.uuid4()
    doc.ingestion_attempt_id = old_attempt
    controller = SessionController(doc)
    newer_attempt = uuid.uuid4()

    async def embedder(texts: list[str]):
        # Recovery claims the expired row while this worker is embedding.
        doc.ingestion_attempt_id = newer_attempt
        return _vectors(len(texts))

    processor = ProcessFile(
        chunker=lambda path: [_chunk()],
        embedder=embedder,
        session_factory=controller.factory,
        limiter=IngestionLimiter(2),
    )
    upload = _write_upload(tmp_path)

    result = await processor.upload_file(
        str(upload),
        document_id=uuid.uuid4(),
        attempt_id=old_attempt,
    )

    assert result.startswith("FAILED")
    assert "newer attempt" in result
    assert "delete" not in controller.events
    assert "add_all" not in controller.events
    assert doc.status == "PROCESSING"
    assert doc.ingestion_attempt_id == newer_attempt
    # Ownership moved to the newer attempt; it owns cleanup of the source.
    assert upload.exists()


async def test_old_attempt_cannot_overwrite_a_newer_status(tmp_path):
    doc = _document()
    old_attempt = uuid.uuid4()
    doc.ingestion_attempt_id = old_attempt
    controller = SessionController(doc)
    newer_attempt = uuid.uuid4()

    async def embedder(texts: list[str]):
        doc.ingestion_attempt_id = newer_attempt
        raise RuntimeError("embedding failed after recovery claimed the row")

    processor = ProcessFile(
        chunker=lambda path: [_chunk()],
        embedder=embedder,
        session_factory=controller.factory,
        limiter=IngestionLimiter(2),
    )
    upload = _write_upload(tmp_path)

    result = await processor.upload_file(
        str(upload),
        document_id=uuid.uuid4(),
        attempt_id=old_attempt,
    )

    assert result.startswith("FAILED")
    assert doc.status == "PROCESSING"
    assert doc.ingestion_attempt_id == newer_attempt
    assert doc.error_message is None
    # The stale failure must not delete the source the new attempt is using.
    assert upload.exists()


async def test_completed_document_is_not_reprocessed_by_a_stale_attempt(tmp_path):
    doc = _document()
    attempt = uuid.uuid4()
    doc.ingestion_attempt_id = attempt
    controller = SessionController(doc)
    processor = ProcessFile(
        chunker=lambda path: [_chunk()],
        embedder=_embed_texts,
        session_factory=controller.factory,
        limiter=IngestionLimiter(2),
    )

    first = await processor.upload_file(
        str(_write_upload(tmp_path, name="first")),
        document_id=uuid.uuid4(),
        attempt_id=attempt,
    )
    assert first.startswith("SUCCESS")

    added_after_first = len(controller.added)
    second = await processor.upload_file(
        str(_write_upload(tmp_path, name="second")),
        document_id=uuid.uuid4(),
        attempt_id=attempt,
    )

    assert second.startswith("FAILED")
    assert len(controller.added) == added_after_first
    assert doc.status == "COMPLETED"


def test_document_file_cleanup_matches_only_that_document(tmp_path, monkeypatch):
    monkeypatch.setattr("services.ingestion.settings.UPLOAD_DIR", str(tmp_path))
    document_id = uuid.uuid4()
    attempt_id = uuid.uuid4()

    source = tmp_path / f"{document_id}_report.pdf"
    source.write_text("source", encoding="utf-8")
    output = tmp_path / f"{document_id}_{attempt_id}_converted.md"
    output.write_text("# converted", encoding="utf-8")
    images = tmp_path / f"{document_id}_{attempt_id}_images"
    images.mkdir()
    (images / "page.png").write_bytes(b"image")
    legacy = tmp_path / f"{document_id}_converted.md"
    legacy.write_text("# old", encoding="utf-8")
    unrelated = tmp_path / f"{uuid.uuid4()}_converted.md"
    unrelated.write_text("# other", encoding="utf-8")

    ProcessFile.cleanup_document_files(document_id, "report.pdf")

    assert not source.exists()
    assert not output.exists()
    assert not images.exists()
    assert not legacy.exists()
    assert unrelated.exists()


def _vectors(count: int) -> list[list[float]]:
    return [[0.1, 0.2, 0.3] for _ in range(count)]


async def _embed_texts(texts: list[str]) -> list[list[float]]:
    return _vectors(len(texts))
