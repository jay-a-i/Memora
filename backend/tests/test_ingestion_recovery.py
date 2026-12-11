"""Stale PROCESSING recovery tests.

The fake session below returns pre-claimed ``UPDATE ... RETURNING`` rows, which
lets the recovery policy (file check, fencing, failure marking) be tested
without PostgreSQL. The claim statement itself is compiled and inspected for
the lease predicate; real row-lock behaviour is called out in the final report
as not exercised by these unit tests.
"""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from collections import deque

import pytest
from sqlalchemy import Select, Update
from sqlalchemy.dialects import postgresql
from sqlalchemy.sql.elements import BindParameter

from services.ingestion import (
    MISSING_SOURCE_MESSAGE,
    ProcessFile,
    StaleIngestionRecovery,
)
from tests.support import FakeResult


def _update_values(statement: Update) -> dict[str, object]:
    values: dict[str, object] = {}
    for column, bind in statement._values.items():
        if isinstance(bind, BindParameter):
            values[column.name] = bind.value
    return values


class RecoverySession:
    def __init__(self, controller: RecoveryController) -> None:
        self.controller = controller

    async def __aenter__(self) -> RecoverySession:
        self.controller.active_sessions += 1
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        self.controller.active_sessions -= 1

    async def execute(self, statement) -> FakeResult:
        if isinstance(statement, Update) and statement._returning:
            self.controller.claim_statements.append(statement)
            batch = self.controller.claim_batches.popleft() if self.controller.claim_batches else []
            return FakeResult(batch)

        if isinstance(statement, Update):
            self.controller.update_statements.append(statement)
            self.controller.updates.append(_update_values(statement))
            result = FakeResult()
            result.rowcount = 1
            return result

        if isinstance(statement, Select):
            self.controller.select_statements.append(statement)
            return FakeResult(
                [(document_id,) for document_id in self.controller.processing_ids]
            )

        raise AssertionError(f"Unexpected statement: {statement!r}")

    async def commit(self) -> None:
        self.controller.commits += 1


class RecoveryController:
    def __init__(self, claim_batches: list[list[tuple]]) -> None:
        self.claim_batches = deque(claim_batches)
        self.claim_statements: list[Update] = []
        self.update_statements: list[Update] = []
        self.select_statements: list[Select] = []
        self.updates: list[dict[str, object]] = []
        self.processing_ids: set[uuid.UUID] = set()
        self.sessions: list[RecoverySession] = []
        self.active_sessions = 0
        self.commits = 0

    def factory(self) -> RecoverySession:
        session = RecoverySession(self)
        self.sessions.append(session)
        return session


class FakeProcessor:
    def __init__(self) -> None:
        self.calls: list[tuple[str, uuid.UUID, uuid.UUID]] = []

    async def upload_file(
        self,
        file_path: str,
        document_id: uuid.UUID | str | None = None,
        attempt_id: uuid.UUID | str | None = None,
        **kwargs,
    ) -> str:
        self.calls.append((file_path, document_id, attempt_id))
        return "SUCCESS"


class BlockingProcessor:
    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.cancelled = False

    async def upload_file(
        self,
        file_path: str,
        document_id: uuid.UUID | str | None = None,
        attempt_id: uuid.UUID | str | None = None,
        **kwargs,
    ) -> str:
        self.started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        return "SUCCESS"


def _recovery(controller: RecoveryController, processor: FakeProcessor, upload_dir) -> StaleIngestionRecovery:
    return StaleIngestionRecovery(
        session_factory=controller.factory,
        processor_factory=lambda: processor,
        upload_dir=str(upload_dir),
        lease_seconds=30,
        interval_seconds=10,
    )


async def _drain_workers(recovery: StaleIngestionRecovery) -> None:
    tasks = list(recovery._worker_tasks)
    if tasks:
        await asyncio.gather(*tasks)


async def test_expired_source_is_reprocessed_with_a_fresh_attempt(tmp_path):
    document_id = uuid.uuid4()
    attempt_id = uuid.uuid4()
    filename = "report.pdf"
    (tmp_path / f"{document_id}_{filename}").write_text("pdf", encoding="utf-8")
    controller = RecoveryController([[(document_id, filename, attempt_id)]])
    processor = FakeProcessor()
    recovery = _recovery(controller, processor, tmp_path)

    claimed = await recovery.run_once()
    await _drain_workers(recovery)

    assert claimed == [document_id]
    assert len(processor.calls) == 1
    source, claimed_id, claimed_attempt = processor.calls[0]
    assert source == str(tmp_path / f"{document_id}_{filename}")
    assert claimed_id == document_id
    assert claimed_attempt == attempt_id
    assert controller.updates == []


async def test_expired_source_with_missing_file_becomes_failed(tmp_path):
    document_id = uuid.uuid4()
    attempt_id = uuid.uuid4()
    controller = RecoveryController([[(document_id, "gone.pdf", attempt_id)]])
    processor = FakeProcessor()
    recovery = _recovery(controller, processor, tmp_path)

    claimed = await recovery.run_once()
    await _drain_workers(recovery)

    assert claimed == [document_id]
    assert processor.calls == []
    assert len(controller.updates) == 1
    update = controller.updates[0]
    assert update["status"] == "FAILED"
    assert update["error_message"] == MISSING_SOURCE_MESSAGE
    assert update["ingestion_attempt_id"] is None
    assert update["ingestion_lease_expires_at"] is None


async def test_deleted_document_is_not_recreated(tmp_path):
    controller = RecoveryController([[]])
    processor = FakeProcessor()
    recovery = _recovery(controller, processor, tmp_path)

    claimed = await recovery.run_once()
    await _drain_workers(recovery)

    assert claimed == []
    assert processor.calls == []
    assert controller.updates == []


async def test_recovery_is_idempotent_when_no_rows_remain(tmp_path):
    document_id = uuid.uuid4()
    attempt_id = uuid.uuid4()
    filename = "report.txt"
    (tmp_path / f"{document_id}_{filename}").write_text("text", encoding="utf-8")
    controller = RecoveryController(
        [[(document_id, filename, attempt_id)], []]
    )
    processor = FakeProcessor()
    recovery = _recovery(controller, processor, tmp_path)

    first = await recovery.run_once()
    await _drain_workers(recovery)
    second = await recovery.run_once()
    await _drain_workers(recovery)

    assert first == [document_id]
    assert second == []
    assert len(processor.calls) == 1


async def test_concurrent_recovery_passes_claim_a_row_once(tmp_path):
    document_id = uuid.uuid4()
    attempt_id = uuid.uuid4()
    filename = "report.txt"
    (tmp_path / f"{document_id}_{filename}").write_text("text", encoding="utf-8")
    controller = RecoveryController([[(document_id, filename, attempt_id)], []])
    processor = FakeProcessor()
    recovery = _recovery(controller, processor, tmp_path)

    results = await asyncio.gather(recovery.run_once(), recovery.run_once())
    await _drain_workers(recovery)

    assert sorted(len(result) for result in results) == [0, 1]
    assert len(processor.calls) == 1


async def test_claim_requires_an_expired_lease_and_processing_status(tmp_path):
    controller = RecoveryController([[]])
    processor = FakeProcessor()
    recovery = _recovery(controller, processor, tmp_path)

    await recovery.run_once()

    assert len(controller.claim_statements) == 1
    sql = str(controller.claim_statements[0].compile(dialect=postgresql.dialect()))

    # A future lease cannot match: active ingestion is left alone.
    assert "documents.status = " in sql
    assert "documents.ingestion_lease_expires_at IS NULL" in sql
    assert "documents.ingestion_lease_expires_at < now()" in sql
    # Concurrent recovery passes do not wait for each other's rows.
    assert "FOR UPDATE SKIP LOCKED" in sql
    # A new attempt id is generated in the same statement as the claim.
    assert "gen_random_uuid()" in sql
    assert "RETURNING documents.id" in sql


async def test_a_new_instance_recovers_a_row_left_processing(tmp_path):
    """A restart has no in-memory registry; the database lease is the only state."""
    document_id = uuid.uuid4()
    attempt_id = uuid.uuid4()
    filename = "report.pdf"
    (tmp_path / f"{document_id}_{filename}").write_text("pdf", encoding="utf-8")
    controller = RecoveryController([[], [(document_id, filename, attempt_id)]])
    processor = FakeProcessor()

    first_instance = _recovery(controller, processor, tmp_path)
    await first_instance.start()
    await first_instance.stop()
    assert processor.calls == []

    # A fresh process only knows PostgreSQL; it claims the expired row on its
    # own startup pass.
    second_instance = _recovery(controller, processor, tmp_path)
    await second_instance.start()
    try:
        await _drain_workers(second_instance)
    finally:
        await second_instance.stop()

    assert len(processor.calls) == 1
    assert processor.calls[0][1:] == (document_id, attempt_id)


async def test_stop_cancels_an_active_recovery_worker(tmp_path):
    document_id = uuid.uuid4()
    attempt_id = uuid.uuid4()
    filename = "report.pdf"
    (tmp_path / f"{document_id}_{filename}").write_text("pdf", encoding="utf-8")
    controller = RecoveryController([[(document_id, filename, attempt_id)]])
    processor = BlockingProcessor()
    recovery = _recovery(controller, processor, tmp_path)

    await recovery.start()
    await asyncio.wait_for(processor.started.wait(), timeout=5)
    await recovery.stop()

    assert processor.cancelled
    assert recovery._worker_tasks == set()
    assert recovery._loop_task is None

    # Repeated shutdown must be safe.
    await recovery.stop()


async def test_stopping_recovery_does_not_start_new_workers(tmp_path):
    document_id = uuid.uuid4()
    attempt_id = uuid.uuid4()
    filename = "report.pdf"
    (tmp_path / f"{document_id}_{filename}").write_text("pdf", encoding="utf-8")
    controller = RecoveryController([[(document_id, filename, attempt_id)]])
    processor = FakeProcessor()
    recovery = _recovery(controller, processor, tmp_path)
    recovery._stopping = True

    claimed = await recovery.run_once()

    assert claimed == []
    assert processor.calls == []


async def test_start_runs_one_pass_and_stop_cancels_the_loop(tmp_path):
    controller = RecoveryController([[]])
    processor = FakeProcessor()
    recovery = _recovery(controller, processor, tmp_path)

    await recovery.start()
    try:
        assert recovery._loop_task is not None
        assert not recovery._loop_task.done()
    finally:
        await recovery.stop()

    assert recovery._loop_task is None
    assert controller.claim_statements


def _age(path, seconds: int) -> None:
    stamp = time.time() - seconds
    os.utime(path, (stamp, stamp))


async def test_orphan_sweep_removes_only_old_files_without_a_processing_row(tmp_path):
    max_age = 86400
    old_orphan = uuid.uuid4()
    old_active = uuid.uuid4()
    old_images = uuid.uuid4()
    old_converted = uuid.uuid4()
    recent_orphan = uuid.uuid4()

    orphan_source = tmp_path / f"{old_orphan}_report.pdf"
    orphan_source.write_text("pdf", encoding="utf-8")
    _age(orphan_source, max_age * 3)

    active_source = tmp_path / f"{old_active}_report.pdf"
    active_source.write_text("pdf", encoding="utf-8")
    _age(active_source, max_age * 3)

    image_dir = tmp_path / f"{old_images}_run_images"
    image_dir.mkdir()
    (image_dir / "page-1.png").write_bytes(b"png")
    _age(image_dir, max_age * 3)

    converted = tmp_path / f"{old_converted}_run_converted.md"
    converted.write_text("# text", encoding="utf-8")
    _age(converted, max_age * 3)

    fresh_source = tmp_path / f"{recent_orphan}_report.pdf"
    fresh_source.write_text("pdf", encoding="utf-8")

    unrelated = tmp_path / "notes.txt"
    unrelated.write_text("keep", encoding="utf-8")
    _age(unrelated, max_age * 3)

    controller = RecoveryController([[]])
    controller.processing_ids = {old_active}
    recovery = _recovery(controller, FakeProcessor(), tmp_path)

    removed = await recovery.sweep_orphaned_uploads()

    assert removed == 3
    assert not orphan_source.exists()
    assert not image_dir.exists()
    assert not converted.exists()
    assert active_source.exists()
    assert fresh_source.exists()
    assert unrelated.exists()
    assert len(controller.select_statements) == 1


async def test_orphan_sweep_scans_and_deletes_in_worker_threads(tmp_path, monkeypatch):
    orphan = tmp_path / f"{uuid.uuid4()}_report.pdf"
    orphan.write_text("pdf", encoding="utf-8")
    _age(orphan, 86400 * 3)

    controller = RecoveryController([[]])
    recovery = _recovery(controller, FakeProcessor(), tmp_path)

    calls = []
    real_to_thread = asyncio.to_thread

    async def record(func, *args, **kwargs):
        calls.append(func)
        return await real_to_thread(func, *args, **kwargs)

    monkeypatch.setattr("services.ingestion.asyncio.to_thread", record)

    assert await recovery.sweep_orphaned_uploads() == 1
    assert not orphan.exists()

    # Discovery (isdir/scandir/stat) and recursive deletion are both blocking
    # and must each run in a worker thread, not on the event loop.
    assert any(getattr(func, "__name__", None) == "_discover" for func in calls)
    assert any(func is ProcessFile._cleanup for func in calls)


async def test_orphan_sweep_is_a_noop_without_a_processing_dir_or_when_stopping(tmp_path):
    controller = RecoveryController([[]])
    recovery = _recovery(controller, FakeProcessor(), tmp_path / "missing")

    assert await recovery.sweep_orphaned_uploads() == 0

    recovery.upload_dir = str(tmp_path)
    recovery._stopping = True
    (tmp_path / f"{uuid.uuid4()}_file.pdf").write_text("pdf", encoding="utf-8")

    assert await recovery.sweep_orphaned_uploads() == 0
    assert controller.select_statements == []
