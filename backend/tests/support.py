"""Small in-memory stand-ins for the parts of AsyncSession used by the API."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from api.v1.utils import hash_session_token
from db import User, UserSession


class FakeResult:
    def __init__(self, rows: list[Any] | None = None) -> None:
        self._rows = list(rows or [])

    def scalars(self) -> FakeResult:
        return self

    def all(self) -> list[Any]:
        return list(self._rows)

    def __iter__(self):
        return iter(self._rows)

    def scalar_one_or_none(self) -> Any | None:
        return self._rows[0] if self._rows else None

    def scalar_one(self) -> Any:
        if len(self._rows) != 1:
            raise AssertionError(f"expected exactly one row, got {len(self._rows)}")
        return self._rows[0]

    def one_or_none(self) -> Any | None:
        return self._rows[0] if self._rows else None

    def mappings(self) -> FakeResult:
        return self


def _credit_table_name(statement: Any) -> str | None:
    """Table name when a statement targets a credit table, else None."""
    table = getattr(statement, "table", None)
    if table is not None:
        return getattr(table, "name", None)
    try:
        entity = statement.column_descriptions[0].get("entity")
    except Exception:
        return None
    return getattr(entity, "__tablename__", None)


class FakeDB:
    """Records calls and delegates statements to a per-test handler."""

    def __init__(
        self,
        handler: Callable[[Any], FakeResult] | None = None,
    ) -> None:
        self.handler = handler or (lambda stmt: FakeResult())
        # Balance served for credit_accounts reads; generous by default so
        # credit-gated endpoints pass unless a test opts into a low balance.
        self.credit_balance: int = 10_000_000
        self.statements: list[Any] = []
        self.added: list[Any] = []
        self.added_all: list[list[Any]] = []
        self.deleted: list[Any] = []
        self.commits = 0
        self.flushes = 0
        self.rollbacks = 0
        self.refreshed: list[Any] = []
        self.events: list[tuple[str, Any]] = []

    def add(self, obj: Any) -> None:
        self.events.append(("add", obj))
        self.added.append(obj)

    def add_all(self, objs: list[Any]) -> None:
        self.events.append(("add_all", objs))
        self.added_all.append(objs)
        self.added.extend(objs)

    async def delete(self, obj: Any) -> None:
        self.events.append(("delete", obj))
        self.deleted.append(obj)

    async def commit(self) -> None:
        self.events.append(("commit", None))
        self.commits += 1

    async def flush(self) -> None:
        self.events.append(("flush", None))
        self.flushes += 1

    async def rollback(self) -> None:
        self.events.append(("rollback", None))
        self.rollbacks += 1

    async def refresh(self, obj: Any) -> None:
        self.events.append(("refresh", obj))
        self.refreshed.append(obj)

    async def scalar(self, statement: Any) -> Any:
        """Execute a scalar query (for count queries)."""
        result = await self.execute(statement)
        return result.scalar_one_or_none()

    async def execute(self, statement: Any, params: Any = None) -> FakeResult:
        self.statements.append(statement)
        if _credit_table_name(statement) == "credit_accounts":
            from sqlalchemy import Select

            if isinstance(statement, Select):
                # Some fakes name their balance attribute ``balance``.
                balance = getattr(self, "balance", None)
                return FakeResult([balance if isinstance(balance, int) else self.credit_balance])
            result = FakeResult([1])
            result.rowcount = 1
            return result
        return self.handler(statement)

    async def get(self, model: Any, pk: Any) -> Any | None:
        return getattr(self, "get_result", None)


def make_user(
    *,
    username: str = "jdoe",
    email: str = "jdoe@example.com",
    password_hash: str = "not-a-real-hash",
    email_verified_at: datetime | None = None,
) -> User:
    return User(
        id=uuid.uuid4(),
        username=username,
        email=email,
        hashed_password=password_hash,
        role="user",
        email_verified_at=email_verified_at,
    )


def make_session(
    user: User,
    *,
    token: str = "session-token",
    expires_at: datetime | None = None,
    created_at: datetime | None = None,
    revoked_at: datetime | None = None,
) -> UserSession:
    now = datetime.now(UTC)
    return UserSession(
        id=uuid.uuid4(),
        user_id=user.id,
        token_hash=hash_session_token(token),
        expires_at=expires_at or (now + timedelta(days=7)),
        created_at=created_at or now,
        revoked_at=revoked_at,
    )


@dataclass
class FakeCheckpointer:
    deleted_threads: list[str] = field(default_factory=list)
    fail: bool = False

    async def adelete_thread(self, thread_id: str) -> None:
        if self.fail:
            raise RuntimeError("checkpointer unavailable")
        self.deleted_threads.append(thread_id)
