"""Ingestion lifecycle, atomicity, cleanup and concurrency tests.

These use an in-memory session stand-in. They assert the properties that the
reported outage made important: no database connection is held during PDF
conversion or Cohere embedding, chunk replacement is one transaction, a deleted
document is re-checked before writing, cleanup happens on every path, and the
per-process limiter actually bounds concurrency.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import uuid
from collections import deque
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.sql import Select

from core import _EMBEDDING_HINT, EmbeddingError
from services.ingestion import IngestionLimiter, ProcessFile
from tests.support import FakeResult


class StubSession:
    def __init__(self, controller: SessionController) -> None:
        self.controller = controller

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
        if isinstance(statement, Select):
            return self.controller.next_select()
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
        self.controller.events.append("commit")
        if self.controller.fail_commit is not None:
            raise self.controller.fail_commit

    async def rollback(self) -> None:
        self.controller.events.append("rollback")


class SessionController:
    """Hands out sessions and pre-scripted SELECT results."""

    def __init__(self, select_results: list[list[object]]) -> None:
        self._select_results = deque(select_results)
        self.active_sessions = 0
        self.peak_sessions = 0
        self.sessions_opened = 0
        self.selects = 0
        self.sessions: list[StubSession] = []
        self.added: list[object] = []
        self.events: list[str] = []
        self.fail_flush: BaseException | None = None
        self.fail_commit: BaseException | None = None
        self.fail_select_on: int | None = None
        self.select_error: BaseException | None = None

    def factory(self) -> StubSession:
        self.sessions_opened += 1
        session = StubSession(self)
        self.sessions.append(session)
        return session

    def next_select(self) -> FakeResult:
        self.selects += 1
        if self.fail_select_on == self.selects:
            raise self.select_error or RuntimeError("secondary status update failed")
        if not self._select_results:
            raise AssertionError("Unexpected SELECT: no scripted result remains")
        return FakeResult(self._select_results.popleft())


def _chunk(text: str = "hello world") -> SimpleNamespace:
    return SimpleNamespace(page_content=text, metadata={"Header 1": "Intro"})


def _document() -> SimpleNamespace:
    return SimpleNamespace(status="PROCESSING", error_message=None)


def _write_upload(tmp_path: Path, suffix: str = ".txt", name: str = "doc") -> Path:
    upload = tmp_path / f"{name}{suffix}"
    upload.write_text("source text", encoding="utf-8")
    return upload


async def test_expensive_phases_run_without_a_database_session(tmp_path):
    controller = SessionController([["report.txt"], [_document()]])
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
    controller = SessionController([["report.pdf"], [doc]])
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
    controller = SessionController([["report.txt"], []])
    processor = ProcessFile(
        chunker=lambda path: [_chunk()],
        embedder=_embed_texts,
        session_factory=controller.factory,
        limiter=IngestionLimiter(2),
    )
    upload = _write_upload(tmp_path)

    result = await processor.upload_file(str(upload), document_id=uuid.uuid4())

    assert result.startswith("FAILED")
    assert "deleted" in result
    assert "delete" not in controller.events
    assert "add_all" not in controller.events
    assert "commit" not in controller.events
    assert controller.events.count("rollback") == 1
    assert not upload.exists()


async def test_failed_chunk_write_rolls_back_and_marks_the_document_failed(tmp_path):
    doc = _document()
    controller = SessionController([["report.txt"], [doc], [doc]])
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
    assert controller.events == ["delete", "add_all", "flush", "rollback", "commit"]
    assert doc.status == "FAILED"
    assert "exploded" not in (doc.error_message or "")
    assert not upload.exists()


async def test_cancellation_propagates_and_records_a_failure(tmp_path):
    doc = _document()
    controller = SessionController([["report.txt"], [doc]])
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

    assert doc.status == "FAILED"
    assert "delete" not in controller.events
    assert not upload.exists()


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

    # A failed holder must not leak capacity.
    async with limiter.slot():
        pass
    async with limiter.slot():
        pass


async def test_embedding_failure_marks_the_document_failed_with_a_safe_message(tmp_path):
    doc = _document()
    controller = SessionController([["report.txt"], [doc]])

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
    controller = SessionController([["report.pdf"]])
    controller.fail_select_on = 2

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
    controllers = [
        SessionController([[f"doc{index}.txt"], [doc]])
        for index, doc in enumerate(docs)
    ]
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
    # Capacity is available again after the cancelled waiter and the holder.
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


def _vectors(count: int) -> list[list[float]]:
    return [[0.1, 0.2, 0.3] for _ in range(count)]


async def _embed_texts(texts: list[str]) -> list[list[float]]:
    return _vectors(len(texts))
