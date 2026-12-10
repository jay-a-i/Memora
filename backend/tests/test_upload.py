"""Upload streaming, size-limit, database-boundary and cleanup tests."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path

import pytest
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy.exc import SQLAlchemyError

from api.v1.endpoints.documents import upload_document
from api.v1.utils import for_docs_api
from core import settings
from tests.support import FakeDB, make_user


class ChunkedUpload:
    """A controlled UploadFile stand-in that records read sizes."""

    def __init__(self, chunks: list[bytes], filename: str = "report.txt") -> None:
        self.chunks = chunks
        self.filename = filename
        self.index = 0
        self.read_sizes: list[int] = []
        self.on_read = None

    async def read(self, size: int) -> bytes:
        self.read_sizes.append(size)
        if self.on_read is not None:
            self.on_read(self.index)
        if self.index >= len(self.chunks):
            return b""
        chunk = self.chunks[self.index]
        self.index += 1
        return chunk

    async def close(self) -> None:
        return None


class BlockingUpload(ChunkedUpload):
    def __init__(self, chunks: list[bytes], filename: str = "report.txt") -> None:
        super().__init__(chunks, filename)
        self.blocked = asyncio.Event()

    async def read(self, size: int) -> bytes:
        if self.index == 0:
            return await super().read(size)
        self.blocked.set()
        await asyncio.Event().wait()
        return b""


class CommitFailingDB(FakeDB):
    def __init__(self, error: BaseException, fail_on: int = 2) -> None:
        super().__init__()
        self.error = error
        self.fail_on = fail_on

    async def commit(self) -> None:
        self.commits += 1
        if self.commits == self.fail_on:
            raise self.error


def _upload_dir(monkeypatch, tmp_path: Path, max_bytes: int = 10) -> None:
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "MAX_UPLOAD_BYTES", max_bytes)


async def _call_upload(file, db, user):
    background = BackgroundTasks()
    response = await upload_document(
        background_tasks=background,
        file=file,
        current_user=user,
        db=db,
    )
    return response, background


def _files(tmp_path: Path) -> list[Path]:
    return [path for path in tmp_path.iterdir() if path.is_file()]


def _install_spy_open(monkeypatch, writes: list[int]) -> None:
    real_open = open

    class SpyFile:
        def __init__(self, handle) -> None:
            self.handle = handle

        def write(self, data: bytes) -> int:
            writes.append(len(data))
            return self.handle.write(data)

        def close(self) -> None:
            self.handle.close()

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return self.handle.__exit__(exc_type, exc, tb)

    def spy_open(path, mode="r", *args, **kwargs):
        return SpyFile(real_open(path, mode, *args, **kwargs))

    monkeypatch.setattr(for_docs_api, "open", spy_open, raising=False)


async def test_upload_is_written_incrementally_and_commits_before_file_io(
    tmp_path, monkeypatch
):
    _upload_dir(monkeypatch, tmp_path)
    db = FakeDB()
    user = make_user()
    chunks = [b"a" * 4, b"b" * 3, b"c" * 3]
    upload = ChunkedUpload(chunks)
    writes: list[int] = []

    def on_read(index: int) -> None:
        # Authentication's transaction must be finished before the first read,
        # and the document insert must not happen until the file is complete.
        assert db.commits == 1
        if index > 0:
            # The previous chunk must already be on disk, not buffered.
            assert len(writes) >= index

    upload.on_read = on_read
    _install_spy_open(monkeypatch, writes)

    response, background = await _call_upload(upload, db, user)

    assert response.document_id == db.added[0].id
    assert writes == [len(chunk) for chunk in chunks]
    assert upload.read_sizes and all(size <= 1024 * 1024 for size in upload.read_sizes)
    assert db.commits == 2
    assert len(db.added) == 1
    document = db.added[0]
    assert document.user_id == user.id
    assert document.filename == "report.txt"
    assert document.status == "PROCESSING"
    assert document.ingestion_attempt_id is not None
    assert document.ingestion_lease_expires_at is not None
    assert len(background.tasks) == 1
    task = background.tasks[0]
    assert task.kwargs["document_id"] == document.id
    assert task.kwargs["attempt_id"] == document.ingestion_attempt_id
    assert _files(tmp_path) == [tmp_path / f"{document.id}_report.txt"]
    assert (tmp_path / f"{document.id}_report.txt").read_bytes() == b"".join(chunks)


async def test_many_chunks_are_written_one_at_a_time(tmp_path, monkeypatch):
    """A large upload must not be accumulated into one application buffer."""
    _upload_dir(monkeypatch, tmp_path, max_bytes=200_000)
    db = FakeDB()
    user = make_user()
    chunks = [b"x" * 1024 for _ in range(128)]
    upload = ChunkedUpload(chunks)
    writes: list[int] = []
    _install_spy_open(monkeypatch, writes)

    response, _ = await _call_upload(upload, db, user)

    assert response.document_id == db.added[0].id
    assert writes == [1024] * len(chunks)
    assert upload.read_sizes and all(size <= 1024 * 1024 for size in upload.read_sizes)
    assert _files(tmp_path)[0].stat().st_size == 128 * 1024


async def test_upload_exactly_at_the_limit_is_accepted(tmp_path, monkeypatch):
    _upload_dir(monkeypatch, tmp_path, max_bytes=10)
    db = FakeDB()
    user = make_user()
    upload = ChunkedUpload([b"12345", b"67890"])

    response, background = await _call_upload(upload, db, user)

    assert response.document_id == db.added[0].id
    assert len(background.tasks) == 1
    assert len(_files(tmp_path)) == 1


async def test_upload_over_the_limit_is_rejected_and_partial_file_removed(
    tmp_path, monkeypatch
):
    _upload_dir(monkeypatch, tmp_path, max_bytes=10)
    db = FakeDB()
    user = make_user()
    upload = ChunkedUpload([b"12345", b"67890", b"x"])

    with pytest.raises(HTTPException) as caught:
        await _call_upload(upload, db, user)

    assert caught.value.status_code == 413
    assert db.added == []
    assert _files(tmp_path) == []


async def test_write_failure_removes_partial_file(tmp_path, monkeypatch):
    _upload_dir(monkeypatch, tmp_path)
    db = FakeDB()
    user = make_user()
    upload = ChunkedUpload([b"12345"])

    class FailingFile:
        def __init__(self, handle) -> None:
            self.handle = handle

        def write(self, data: bytes) -> int:
            raise OSError("disk full")

        def close(self) -> None:
            self.handle.close()

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return self.handle.__exit__(exc_type, exc, tb)

    real_open = open
    monkeypatch.setattr(
        for_docs_api,
        "open",
        lambda path, mode="r", *args, **kwargs: FailingFile(
            real_open(path, mode, *args, **kwargs)
        ),
        raising=False,
    )

    with pytest.raises(HTTPException) as caught:
        await _call_upload(upload, db, user)

    assert caught.value.status_code == 500
    assert db.added == []
    assert _files(tmp_path) == []


async def test_cancellation_during_file_writing_removes_partial_file(
    tmp_path, monkeypatch
):
    _upload_dir(monkeypatch, tmp_path, max_bytes=100)
    db = FakeDB()
    user = make_user()
    upload = BlockingUpload([b"first chunk"])

    task = asyncio.create_task(_call_upload(upload, db, user))
    await asyncio.wait_for(upload.blocked.wait(), timeout=5)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert db.added == []
    assert _files(tmp_path) == []


async def test_database_failure_during_document_creation_removes_file(
    tmp_path, monkeypatch
):
    _upload_dir(monkeypatch, tmp_path)
    db = CommitFailingDB(SQLAlchemyError("database unavailable"))
    user = make_user()
    upload = ChunkedUpload([b"12345"])

    with pytest.raises(SQLAlchemyError):
        await _call_upload(upload, db, user)

    assert _files(tmp_path) == []


async def test_non_database_failure_during_document_creation_removes_file(
    tmp_path, monkeypatch
):
    _upload_dir(monkeypatch, tmp_path)
    db = CommitFailingDB(RuntimeError("unexpected insert failure"))
    user = make_user()
    upload = ChunkedUpload([b"12345"])

    with pytest.raises(HTTPException) as caught:
        await _call_upload(upload, db, user)

    assert caught.value.status_code == 500
    assert _files(tmp_path) == []


async def test_unsupported_extension_is_rejected_before_any_file_or_db_work(
    tmp_path, monkeypatch
):
    _upload_dir(monkeypatch, tmp_path)
    db = FakeDB()
    user = make_user()
    upload = ChunkedUpload([b"data"], filename="report.exe")

    with pytest.raises(HTTPException) as caught:
        await _call_upload(upload, db, user)

    assert caught.value.status_code == 400
    assert db.commits == 0
    assert db.added == []
    assert _files(tmp_path) == []


async def test_concurrent_uploads_get_distinct_documents_and_files(
    tmp_path, monkeypatch
):
    _upload_dir(monkeypatch, tmp_path, max_bytes=100)
    users = [make_user(username="one"), make_user(username="two")]
    uploads = [
        ChunkedUpload([b"first"]),
        ChunkedUpload([b"second"]),
    ]
    databases = [FakeDB(), FakeDB()]

    results = await asyncio.gather(
        *(
            _call_upload(upload, db, user)
            for upload, db, user in zip(uploads, databases, users)
        )
    )

    assert all(response.document_id for response, _ in results)
    documents = [db.added[0] for db in databases]
    assert documents[0].id != documents[1].id
    assert {document.user_id for document in documents} == {user.id for user in users}
    assert len(_files(tmp_path)) == 2
    assert all(len(background.tasks) == 1 for _, background in results)
