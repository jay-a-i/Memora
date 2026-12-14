"""In-process per-user cap on simultaneous chat runs, plus credit reservations.

The API is single-process by design (see WEB_CONCURRENCY and the session
locks), so plain counters are sufficient and intentionally not shared through
Redis. A process restart clears every slot and reservation.

Reservations are the chat gate's per-run budget hold: a run reserves
``min(MAX_TURN_CREDIT_UNITS, balance - already_reserved)`` before it starts,
so two concurrent runs cannot both draw on the same balance. The reservation
is released in the endpoint's outermost ``finally`` on every exit path; it is
an in-process accounting device only and never touches the ledger.
"""

from __future__ import annotations

import uuid

from core import settings


class RunLimiter:
    def __init__(self, limit: int | None = None) -> None:
        self._configured_limit = limit
        self._active: dict[str, int] = {}
        self._reserved: dict[str, int] = {}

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

    def reserve(self, user_id: uuid.UUID, units: int) -> None:
        """Hold ``units`` of the user's balance for one starting run."""
        if units <= 0:
            return
        key = str(user_id)
        self._reserved[key] = self._reserved.get(key, 0) + int(units)

    def release_reservation(self, user_id: uuid.UUID, units: int) -> None:
        """Return a reservation; releasing more than held clamps at zero."""
        if units <= 0:
            return
        key = str(user_id)
        remaining = self._reserved.get(key, 0) - int(units)
        if remaining > 0:
            self._reserved[key] = remaining
        else:
            self._reserved.pop(key, None)

    def reserved_for(self, user_id: uuid.UUID) -> int:
        return self._reserved.get(str(user_id), 0)


run_limiter = RunLimiter()
