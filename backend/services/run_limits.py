"""In-process per-user cap on simultaneous chat runs.

The API is single-process by design (see WEB_CONCURRENCY and the session
locks), so a plain counter is sufficient and intentionally not shared through
Redis. A process restart clears every slot.
"""

from __future__ import annotations

import uuid

from core import settings


class RunLimiter:
    def __init__(self, limit: int | None = None) -> None:
        self._configured_limit = limit
        self._active: dict[str, int] = {}

    @property
    def limit(self) -> int:
        return (
            self._configured_limit
            if self._configured_limit is not None
            else settings.MAX_CONCURRENT_RUNS_PER_USER
        )

    def try_acquire(self, user_id: uuid.UUID) -> bool:
        key = str(user_id)
        active = self._active.get(key, 0)
        if active >= self.limit:
            return False
        self._active[key] = active + 1
        return True

    def release(self, user_id: uuid.UUID) -> None:
        key = str(user_id)
        active = self._active.get(key, 0)
        if active <= 1:
            self._active.pop(key, None)
        else:
            self._active[key] = active - 1

    def active_for(self, user_id: uuid.UUID) -> int:
        return self._active.get(str(user_id), 0)


run_limiter = RunLimiter()
