"""Durable settlement: retry, unsettled-usage log, replay, shutdown drain.

A settle that fails after the answer was persisted must not silently become
free usage: it retries on database errors with the same idempotent ref, then
lands in a JSONL log that ``scripts/replay_unsettled.py`` can apply later.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from sqlalchemy.exc import OperationalError

import server
import scripts.replay_unsettled as replay_script
from api.v1.endpoints import chat as chat_endpoints
from core import settings


def _db_error() -> OperationalError:
    return OperationalError("SELECT 1", {}, RuntimeError("connection lost"))


class FakeSessionFactory:
    """AsyncSessionLocal stand-in yielding a throwaway object per attempt."""

    def __init__(self) -> None:
        self.sessions_opened = 0

    @asynccontextmanager
    async def __call__(self):
        self.sessions_opened += 1
        yield object()


@pytest.fixture
def fast_retries(monkeypatch):
    monkeypatch.setattr(chat_endpoints, "_SETTLE_RETRY_DELAYS", (0, 0), raising=False)
    monkeypatch.setattr(
        chat_endpoints, "_SETTLE_MAX_ATTEMPTS", 3, raising=False
    )


@pytest.fixture
def unsettled_path(tmp_path, monkeypatch):
    path = tmp_path / "logs" / "unsettled_usage.jsonl"
    monkeypatch.setattr(settings, "UNSETTLED_LOG_PATH", str(path), raising=False)
    return path


def _patch_settle_io(monkeypatch, settle_impl):
    factory = FakeSessionFactory()
    monkeypatch.setattr(chat_endpoints, "AsyncSessionLocal", factory)
    monkeypatch.setattr(chat_endpoints, "settle_usage", settle_impl)
    monkeypatch.setattr(chat_endpoints, "get_balance", _fake_balance)
    return factory


async def _fake_balance(_db, _user_id):
    return 777


async def test_settle_retries_a_database_error_and_charges_once(
    monkeypatch, fast_retries, unsettled_path
):
    attempts: list[str] = []

    async def flaky_settle(_db, _user_id, units, ref, meta=None, **_kw):
        attempts.append(ref)
        if len(attempts) == 1:
            raise _db_error()
        return units

    _patch_settle_io(monkeypatch, flaky_settle)
    charged, balance = await chat_endpoints._settle_in_new_session(
        user_id=uuid.uuid4(), units=42, ref="run:1", meta={"usage": {}}
    )

    assert (charged, balance) == (42, 777)
    assert attempts == ["run:1", "run:1"]  # same idempotent ref on the retry
    assert not unsettled_path.exists()


async def test_settle_writes_one_jsonl_line_after_all_attempts_fail(
    monkeypatch, fast_retries, unsettled_path
):
    attempts: list[str] = []

    async def always_down(_db, _user_id, units, ref, meta=None, **_kw):
        attempts.append(ref)
        raise _db_error()

    _patch_settle_io(monkeypatch, always_down)
    user_id = uuid.uuid4()

    with pytest.raises(OperationalError):
        await chat_endpoints._settle_in_new_session(
            user_id=user_id, units=99, ref="run:2", meta={"usage": {"x": 1}}
        )

    assert attempts == ["run:2"] * 3
    lines = unsettled_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record["user_id"] == str(user_id)
    assert record["units"] == 99
    assert record["ref"] == "run:2"
    assert record["meta"] == {"usage": {"x": 1}}
    assert record["ts"]


async def test_settle_does_not_retry_non_database_errors(
    monkeypatch, fast_retries, unsettled_path
):
    attempts: list[str] = []

    async def bad_argument(_db, _user_id, units, ref, meta=None, **_kw):
        attempts.append(ref)
        raise ValueError("units cannot be negative")

    _patch_settle_io(monkeypatch, bad_argument)

    with pytest.raises(ValueError):
        await chat_endpoints._settle_in_new_session(
            user_id=uuid.uuid4(), units=5, ref="run:3", meta={}
        )

    assert attempts == ["run:3"]
    assert unsettled_path.exists()  # still recorded for reconciliation


async def test_the_unsettled_log_never_raises_into_the_stream(
    monkeypatch, fast_retries, tmp_path
):
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")
    monkeypatch.setattr(
        settings, "UNSETTLED_LOG_PATH", str(blocker / "logs" / "u.jsonl"), raising=False
    )

    async def always_down(_db, _user_id, units, ref, meta=None, **_kw):
        raise _db_error()

    _patch_settle_io(monkeypatch, always_down)

    # The surfaced error is the settlement failure, never the log write's.
    with pytest.raises(OperationalError):
        await chat_endpoints._settle_in_new_session(
            user_id=uuid.uuid4(), units=5, ref="run:4", meta={}
        )


class FakeLedger:
    """Idempotent-by-ref settle stand-in mirroring services.credits."""

    def __init__(self, failing_refs: set[str] | None = None) -> None:
        self.charged_refs: list[str] = []
        self.failing_refs = failing_refs or set()

    async def settle(self, _db, _user_id, units, ref, meta=None, **_kw):
        if ref in self.failing_refs:
            raise _db_error()
        if ref not in self.charged_refs:
            self.charged_refs.append(ref)
        return units


@asynccontextmanager
async def _fake_session():
    yield object()


async def test_replay_applies_each_line_once_and_keeps_failures(
    monkeypatch, unsettled_path
):
    unsettled_path.parent.mkdir(parents=True, exist_ok=True)
    good = {
        "user_id": str(uuid.uuid4()),
        "units": 12,
        "ref": "run:good",
        "meta": {"usage": {}},
        "ts": "2026-01-01T00:00:00+00:00",
    }
    bad = {**good, "ref": "run:bad"}
    unsettled_path.write_text(
        json.dumps(good) + "\n" + json.dumps(bad) + "\n", encoding="utf-8"
    )
    ledger = FakeLedger(failing_refs={"run:bad"})

    def fake_session_local():
        return _fake_session()

    monkeypatch.setattr(replay_script, "AsyncSessionLocal", fake_session_local)
    monkeypatch.setattr(replay_script, "settle_usage", ledger.settle)

    summary = await replay_script.replay_unsettled_log(unsettled_path)
    assert summary == {"lines": 2, "applied": 1, "failed": 1}
    remaining = Path(str(unsettled_path) + ".remaining")
    assert remaining.read_text(encoding="utf-8").splitlines() == [json.dumps(bad)]

    # A second run over the good line is a no-op at the ledger.
    unsettled_path.write_text(json.dumps(good) + "\n", encoding="utf-8")
    summary = await replay_script.replay_unsettled_log(unsettled_path)
    assert summary == {"lines": 1, "applied": 1, "failed": 0}
    assert ledger.charged_refs == ["run:good"]


async def test_lifespan_shutdown_finishes_pending_settles_before_dispose(monkeypatch):
    order: list[str] = []

    async def fake_verify() -> None:
        return None

    class FakeCheckpointerManager:
        async def start(self):
            return object()

        async def stop(self) -> None:
            return None

    class FakeRecovery:
        async def start(self) -> None:
            return None

        async def stop(self) -> None:
            return None

    class FakePurger:
        def __init__(self, **_kwargs) -> None:
            pass

        async def start(self) -> None:
            return None

        async def stop(self) -> None:
            return None

    async def fake_cleanup(_timeout) -> None:
        return None

    class FakeEngine:
        async def dispose(self) -> None:
            order.append("dispose")

    monkeypatch.setattr(server, "verify_embedding_dimensions", fake_verify)
    monkeypatch.setattr(server, "checkpointer_manager", FakeCheckpointerManager())
    monkeypatch.setattr(server, "StaleIngestionRecovery", FakeRecovery)
    monkeypatch.setattr(server, "AuthTokenPurger", FakePurger)
    monkeypatch.setattr(server, "shutdown_cleanup_tasks", fake_cleanup)
    monkeypatch.setattr(server, "engine", FakeEngine())
    monkeypatch.setattr(server, "get_graph", lambda _saver: object())

    gate = asyncio.Event()

    async def gated_settle(**_kwargs):
        await gate.wait()
        order.append("settle-finished")
        return (0, 0)

    monkeypatch.setattr(chat_endpoints, "_settle_in_new_session", gated_settle)

    async with server.lifespan(server.app):
        settle_task = asyncio.create_task(
            chat_endpoints._settle_shielded(
                user_id=uuid.uuid4(), units=1, ref="run:shutdown", meta={}
            )
        )

        async def open_gate() -> None:
            await asyncio.sleep(0.05)
            gate.set()

        asyncio.create_task(open_gate())
        # Let the shielded task register itself before shutdown begins.
        await asyncio.sleep(0)
        assert chat_endpoints._background_settles

    assert order == ["settle-finished", "dispose"]
    await settle_task
