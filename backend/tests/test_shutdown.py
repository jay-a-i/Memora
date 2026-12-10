"""Graceful-shutdown coordination for detached ingestion work."""

from __future__ import annotations

import asyncio
import logging
import threading
from pathlib import Path

import pytest

from services.ingestion import (
    _BACKGROUND_TASKS,
    _CLEANUP_TASKS,
    _CleanupPlan,
    _defer_cleanup,
    _track_background,
    shutdown_cleanup_tasks,
    wait_for_cleanup_tasks,
)


async def _keep_source() -> bool:
    return False


async def _remove_source() -> bool:
    return True


@pytest.fixture(autouse=True)
async def _drain_tracked_tasks():
    yield
    await shutdown_cleanup_tasks(0.1)


async def test_shutdown_with_no_pending_tasks_is_safe():
    await shutdown_cleanup_tasks(0.1)
    await shutdown_cleanup_tasks(0.1)

    assert not _CLEANUP_TASKS
    assert not _BACKGROUND_TASKS


async def test_shutdown_waits_for_cleanup_to_finish(tmp_path: Path):
    source = tmp_path / "source.pdf"
    source.write_text("source", encoding="utf-8")
    completed = asyncio.Event()

    async def remove_source() -> bool:
        completed.set()
        return True

    plan = _CleanupPlan(
        temp_paths=[],
        source_path=str(source),
        workers=[],
        source_decision=remove_source,
    )
    plan.decided.set()
    _defer_cleanup(plan)

    await shutdown_cleanup_tasks(1.0)

    assert completed.is_set()
    assert not source.exists()
    assert not _CLEANUP_TASKS


async def test_shutdown_timeout_preserves_source_while_worker_is_active(tmp_path: Path):
    source = tmp_path / "source.pdf"
    source.write_text("source", encoding="utf-8")
    worker = threading.Event()

    plan = _CleanupPlan(
        temp_paths=[],
        source_path=str(source),
        workers=[worker],
        source_decision=_remove_source,
    )
    plan.decided.set()
    _defer_cleanup(plan)

    await asyncio.wait_for(shutdown_cleanup_tasks(0.05), timeout=1.0)

    # The cleanup task was cancelled before it could prove the worker finished.
    assert source.exists()
    assert not _CLEANUP_TASKS

    worker.set()


async def test_shutdown_cancels_pending_status_update():
    started = asyncio.Event()

    async def pending_update() -> None:
        started.set()
        await asyncio.Event().wait()

    task = asyncio.create_task(pending_update())
    _track_background(task)
    await started.wait()

    await asyncio.wait_for(shutdown_cleanup_tasks(0.05), timeout=1.0)

    assert task.cancelled()
    assert not _BACKGROUND_TASKS


async def test_shutdown_allows_status_update_to_finish():
    completed = asyncio.Event()

    async def update() -> None:
        await asyncio.sleep(0)
        completed.set()

    task = asyncio.create_task(update())
    _track_background(task)

    await shutdown_cleanup_tasks(1.0)

    assert completed.is_set()
    assert task.done()
    assert not _BACKGROUND_TASKS


async def test_shutdown_observes_task_exceptions(caplog):
    async def fail() -> None:
        raise RuntimeError("detached task failed")

    task = asyncio.create_task(fail())
    _track_background(task)

    with caplog.at_level(logging.ERROR):
        await shutdown_cleanup_tasks(1.0)

    assert "Background ingestion task failed" in caplog.text
    assert not _BACKGROUND_TASKS


async def test_wait_for_cleanup_tasks_reports_timeout():
    started = asyncio.Event()

    async def pending() -> None:
        started.set()
        await asyncio.Event().wait()

    task = asyncio.create_task(pending())
    _track_background(task)
    await started.wait()

    assert await wait_for_cleanup_tasks(0.05) is False

    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
