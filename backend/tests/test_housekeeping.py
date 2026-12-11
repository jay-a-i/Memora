"""Auth-token housekeeping tests: bounded purge and loop lifecycle."""

from __future__ import annotations

import asyncio

from sqlalchemy.dialects import postgresql

from services.housekeeping import AuthTokenPurger


class PurgeResult:
    def __init__(self, rowcount: int) -> None:
        self.rowcount = rowcount


class PurgeSession:
    def __init__(self, controller: "PurgeController") -> None:
        self.controller = controller

    async def __aenter__(self) -> "PurgeSession":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        return False

    async def execute(self, statement):
        self.controller.statements.append(statement)
        if self.controller.fail:
            raise RuntimeError("database unavailable")
        return PurgeResult(self.controller.rowcount)

    async def commit(self) -> None:
        self.controller.commits += 1


class PurgeController:
    def __init__(self, rowcount: int = 0, fail: bool = False) -> None:
        self.rowcount = rowcount
        self.fail = fail
        self.statements: list[object] = []
        self.commits = 0

    def factory(self) -> PurgeSession:
        return PurgeSession(self)


def _purger(controller: PurgeController, **kwargs) -> AuthTokenPurger:
    kwargs.setdefault("interval_seconds", 3600)
    return AuthTokenPurger(
        session_factory=controller.factory,
        **kwargs,
    )


async def test_batch_size_defaults_to_the_configured_setting(monkeypatch):
    monkeypatch.setattr("services.housekeeping.settings.AUTH_TOKEN_PURGE_BATCH_SIZE", 4)
    controller = PurgeController(rowcount=1)
    purger = _purger(controller)

    assert purger.batch_size == 4

    await purger.run_once()

    statement = controller.statements[0]
    compiled = statement.compile(dialect=postgresql.dialect())
    assert 4 in compiled.params.values()


async def test_purge_deletes_used_or_expired_tokens_in_batches():
    controller = PurgeController(rowcount=7)
    purger = _purger(controller, batch_size=250)

    removed = await purger.run_once()

    assert removed == 7
    assert controller.commits == 1
    sql = str(controller.statements[0].compile(dialect=postgresql.dialect()))
    assert "DELETE FROM auth_tokens" in sql
    assert "auth_tokens.used_at IS NOT NULL" in sql
    assert "auth_tokens.expires_at < now()" in sql
    assert "LIMIT" in sql


async def test_purge_starts_with_one_pass_and_stops_cleanly():
    controller = PurgeController(rowcount=1)
    purger = _purger(controller)

    await purger.start()
    try:
        assert controller.commits == 1
        assert purger._loop_task is not None
        assert not purger._loop_task.done()
    finally:
        await purger.stop()

    assert purger._loop_task is None
    # Repeated shutdown is safe.
    await purger.stop()


async def test_a_failing_initial_pass_does_not_prevent_startup():
    controller = PurgeController(fail=True)
    purger = _purger(controller)

    await purger.start()
    try:
        assert purger._loop_task is not None
        assert controller.commits == 0
    finally:
        await purger.stop()


async def test_a_stopping_purger_does_not_delete():
    controller = PurgeController(rowcount=3)
    purger = _purger(controller)
    purger._stopping = True

    assert await purger.run_once() == 0
    assert controller.statements == []
    assert controller.commits == 0


async def test_the_loop_runs_again_after_the_interval(monkeypatch):
    controller = PurgeController(rowcount=1)
    purger = _purger(controller, interval_seconds=60)
    purger.interval_seconds = 60

    real_sleep = asyncio.sleep

    async def immediate(_seconds):
        await real_sleep(0)

    monkeypatch.setattr("services.housekeeping.asyncio.sleep", immediate)

    await purger.start()
    await real_sleep(0.01)
    await purger.stop()

    assert controller.commits >= 2
