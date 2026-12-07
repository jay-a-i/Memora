"""Tests for the reference-counted SessionLock registry."""

from __future__ import annotations

import asyncio

import pytest

from api.v1.utils.for_chat_api import (
    SessionLock,
    _session_lock_refs,
    _session_locks,
    get_session_lock,
)


@pytest.fixture(autouse=True)
def clean_registry():
    _session_locks.clear()
    _session_lock_refs.clear()
    yield
    _session_locks.clear()
    _session_lock_refs.clear()


async def _wait_until_waiting(lock: SessionLock, count: int = 1) -> None:
    for _ in range(200):
        waiters = getattr(lock._lock, "_waiters", None)
        if waiters is not None and len(waiters) >= count:
            return
        await asyncio.sleep(0)
    raise AssertionError("the waiter never reached the lock queue")


def test_get_session_lock_reuses_the_same_object_and_counts_references():
    session_id = "session-idempotent"
    lock1 = get_session_lock(session_id)
    assert isinstance(lock1, SessionLock)
    assert _session_locks.get(session_id) is lock1
    assert _session_lock_refs.get(session_id) == 1

    lock2 = get_session_lock(session_id)
    assert lock2 is lock1
    assert _session_lock_refs.get(session_id) == 2

    lock1._release_reference()
    assert _session_lock_refs.get(session_id) == 1
    assert _session_locks.get(session_id) is lock1

    lock2._release_reference()
    assert _session_lock_refs.get(session_id) is None
    assert _session_locks.get(session_id) is None


@pytest.mark.asyncio
async def test_acquire_release_cleans_up_the_registry():
    session_id = "session-acquire-release"
    lock = get_session_lock(session_id)

    assert not lock._lock.locked()
    await lock.acquire()
    assert lock._lock.locked()

    lock.release()
    assert not lock._lock.locked()
    assert _session_lock_refs.get(session_id) is None
    assert _session_locks.get(session_id) is None


@pytest.mark.asyncio
async def test_async_with_acquires_and_releases():
    session_id = "session-context-manager"
    lock = get_session_lock(session_id)

    async with lock:
        assert lock._lock.locked()

    assert not lock._lock.locked()
    assert _session_lock_refs.get(session_id) is None
    assert _session_locks.get(session_id) is None


@pytest.mark.asyncio
async def test_independent_sessions_do_not_block_each_other():
    lock_a = get_session_lock("session-a")
    lock_b = get_session_lock("session-b")

    assert lock_a is not lock_b

    await lock_a.acquire()
    await lock_b.acquire()
    assert lock_a._lock.locked()
    assert lock_b._lock.locked()

    lock_a.release()
    lock_b.release()

    assert _session_lock_refs.get("session-a") is None
    assert _session_lock_refs.get("session-b") is None
    assert _session_locks.get("session-a") is None
    assert _session_locks.get("session-b") is None


@pytest.mark.asyncio
async def test_concurrent_requests_for_one_session_are_serialized():
    session_id = "session-concurrent"
    active = 0
    maximum_active = 0
    order: list[tuple[str, int]] = []

    async def worker(index: int) -> None:
        nonlocal active, maximum_active
        lock = get_session_lock(session_id)
        await lock.acquire()
        try:
            active += 1
            maximum_active = max(maximum_active, active)
            order.append(("start", index))
            await asyncio.sleep(0.01)
            order.append(("end", index))
        finally:
            active -= 1
            lock.release()

    await asyncio.gather(*(worker(index) for index in range(5)))

    assert maximum_active == 1
    assert len(order) == 10
    # Every start is immediately followed by its matching end.
    for index in range(0, len(order), 2):
        assert order[index][0] == "start"
        assert order[index + 1] == ("end", order[index][1])

    assert _session_lock_refs.get(session_id) is None
    assert _session_locks.get(session_id) is None


@pytest.mark.asyncio
async def test_cancellation_while_waiting_through_acquire_drops_one_reference():
    session_id = "session-cancel-acquire"
    holder = get_session_lock(session_id)
    await holder.acquire()

    waiter = get_session_lock(session_id)
    task = asyncio.create_task(waiter.acquire())
    await _wait_until_waiting(waiter)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    # The waiter's reference is gone, but the holder's reference keeps the
    # lock alive.
    assert _session_lock_refs.get(session_id) == 1
    assert _session_locks.get(session_id) is holder
    assert holder._lock.locked()

    holder.release()
    assert _session_lock_refs.get(session_id) is None
    assert _session_locks.get(session_id) is None


@pytest.mark.asyncio
async def test_cancellation_while_waiting_through_async_with_drops_one_reference():
    session_id = "session-cancel-context"
    holder = get_session_lock(session_id)
    await holder.acquire()

    waiter = get_session_lock(session_id)

    async def enter_and_wait() -> None:
        async with waiter:
            await asyncio.Event().wait()

    task = asyncio.create_task(enter_and_wait())
    await _wait_until_waiting(waiter)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert _session_lock_refs.get(session_id) == 1
    assert _session_locks.get(session_id) is holder
    assert holder._lock.locked()

    holder.release()
    assert _session_lock_refs.get(session_id) is None
    assert _session_locks.get(session_id) is None


@pytest.mark.asyncio
async def test_streaming_cancellation_releases_the_holder_reference():
    session_id = "session-stream-cancel"

    async def stream() -> None:
        async with get_session_lock(session_id):
            await asyncio.Event().wait()

    task = asyncio.create_task(stream())
    # Wait until the stream actually holds the lock.
    for _ in range(200):
        lock = _session_locks.get(session_id)
        if lock is not None and lock._lock.locked():
            break
        await asyncio.sleep(0)
    else:
        raise AssertionError("the stream never acquired the lock")

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert _session_lock_refs.get(session_id) is None
    assert _session_locks.get(session_id) is None


@pytest.mark.asyncio
async def test_waiter_acquires_after_the_holder_releases_and_then_cleans_up():
    session_id = "session-handoff"
    holder = get_session_lock(session_id)
    await holder.acquire()

    waiter = get_session_lock(session_id)
    task = asyncio.create_task(waiter.acquire())
    await _wait_until_waiting(waiter)

    holder.release()
    await task

    assert waiter._lock.locked()
    assert _session_lock_refs.get(session_id) == 1
    assert _session_locks.get(session_id) is waiter

    waiter.release()
    assert _session_lock_refs.get(session_id) is None
    assert _session_locks.get(session_id) is None
