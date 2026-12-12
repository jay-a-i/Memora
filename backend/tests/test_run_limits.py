"""The in-process per-user chat-run cap."""

from __future__ import annotations

import uuid

from core import settings
from services.run_limits import RunLimiter


def test_a_user_can_hold_only_the_configured_number_of_slots():
    limiter = RunLimiter(limit=2)
    user = uuid.uuid4()

    assert limiter.try_acquire(user) is True
    assert limiter.try_acquire(user) is True
    assert limiter.try_acquire(user) is False
    assert limiter.active_for(user) == 2

    limiter.release(user)
    assert limiter.try_acquire(user) is True


def test_users_do_not_share_slots():
    limiter = RunLimiter(limit=1)
    first, second = uuid.uuid4(), uuid.uuid4()

    assert limiter.try_acquire(first) is True
    assert limiter.try_acquire(second) is True
    assert limiter.try_acquire(first) is False


def test_releasing_an_idle_user_is_harmless():
    limiter = RunLimiter(limit=1)
    user = uuid.uuid4()

    limiter.release(user)

    assert limiter.active_for(user) == 0


def test_the_default_limit_comes_from_settings(monkeypatch):
    monkeypatch.setattr(settings, "MAX_CONCURRENT_RUNS_PER_USER", 3)

    assert RunLimiter().limit == 3
