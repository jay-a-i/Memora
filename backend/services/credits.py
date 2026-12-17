"""Credit accounts and the append-only ledger.

Balances are integer credit units. Every public function takes an
``AsyncSession`` and commits explicitly: the request dependency never commits,
so a forgotten commit must be visible to tests instead of happening in teardown.

Concurrency model: a balance-changing operation locks the account row with
``SELECT ... FOR UPDATE``. All writers for one user therefore serialise, and
an idempotency check performed under that lock cannot race another settle.
The unique ``(kind, ref)`` constraint is the final backstop.
"""

from __future__ import annotations

import logging
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core import settings
from db import CreditAccount, CreditLedger

logger = logging.getLogger(__name__)

# Kinds that add value. ``usage`` is written only by ``settle_usage`` and
# ``reversal`` only by ``reverse_purchase``; neither belongs here.
GRANT_KINDS = frozenset({"grant", "purchase", "refund", "adjustment"})


def _entry_shortfall(entry: CreditLedger) -> int:
    meta = entry.meta_ if isinstance(entry.meta_, dict) else {}
    value = meta.get("shortfall_units", 0)
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return 0


def credits_as_text(units: int) -> str:
    """Format stored units as the user-facing credit amount, without floats."""
    value = Decimal(units) / Decimal(settings.CREDIT_UNITS_PER_CREDIT)
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


async def ensure_account(db: AsyncSession, user_id: uuid.UUID) -> None:
    """Create a zero-balance account if one does not exist yet."""
    await db.execute(
        pg_insert(CreditAccount.__table__)
        .values(user_id=user_id, balance=0)
        .on_conflict_do_nothing(index_elements=["user_id"])
    )
    await db.commit()


async def get_balance(db: AsyncSession, user_id: uuid.UUID) -> int:
    """Return the user's balance, creating the account on first use."""
    await ensure_account(db, user_id)
    result = await db.execute(
        select(CreditAccount.balance).where(CreditAccount.user_id == user_id)
    )
    return int(result.scalar_one())


async def _lock_balance(db: AsyncSession, user_id: uuid.UUID) -> int:
    result = await db.execute(
        select(CreditAccount.balance)
        .where(CreditAccount.user_id == user_id)
        .with_for_update()
    )
    return int(result.scalar_one())


async def _find_entry(db: AsyncSession, kind: str, ref: str) -> CreditLedger | None:
    result = await db.execute(
        select(CreditLedger).where(CreditLedger.kind == kind, CreditLedger.ref == ref)
    )
    return result.scalar_one_or_none()


async def _insert_entry(
    db: AsyncSession,
    *,
    user_id: uuid.UUID,
    kind: str,
    amount: int,
    balance_after: int,
    ref: str,
    meta: dict[str, Any],
) -> CreditLedger | None:
    """Insert one ledger row, returning None if ``(kind, ref)`` already exists."""
    result = await db.execute(
        pg_insert(CreditLedger.__table__)
        .values(
            user_id=user_id,
            kind=kind,
            amount=amount,
            balance_after=balance_after,
            ref=ref,
            meta=meta,
        )
        .on_conflict_do_nothing(index_elements=["kind", "ref"])
        .returning(CreditLedger.__table__.c.id)
    )
    entry_id = result.scalar_one_or_none()
    if entry_id is None:
        return None
    result = await db.execute(select(CreditLedger).where(CreditLedger.id == entry_id))
    return result.scalar_one()


async def _set_balance(db: AsyncSession, user_id: uuid.UUID, balance: int) -> None:
    await db.execute(
        update(CreditAccount)
        .where(CreditAccount.user_id == user_id)
        .values(balance=balance, updated_at=func.now())
    )


async def grant(
    db: AsyncSession,
    user_id: uuid.UUID,
    units: int,
    kind: str,
    ref: str,
    meta: dict[str, Any] | None = None,
) -> CreditLedger:
    """Add ``units`` to a balance and write one ledger row.

    Idempotent on ``(kind, ref)``: a duplicate returns the earlier entry and
    changes nothing.
    """
    if kind not in GRANT_KINDS:
        raise ValueError(f"grant kind must be one of {sorted(GRANT_KINDS)}, got {kind!r}")
    if units < 0:
        raise ValueError("grant units cannot be negative")

    await ensure_account(db, user_id)
    balance = await _lock_balance(db, user_id)

    existing = await _find_entry(db, kind, ref)
    if existing is not None:
        await db.commit()
        return existing

    new_balance = balance + units
    entry = await _insert_entry(
        db,
        user_id=user_id,
        kind=kind,
        amount=units,
        balance_after=new_balance,
        ref=ref,
        meta=dict(meta or {}),
    )
    if entry is None:
        # A writer that ignored the account lock won the race. Report what is
        # stored; the balance was not changed by this call.
        await db.rollback()
        existing = await _find_entry(db, kind, ref)
        if existing is None:  # pragma: no cover - the row must exist after conflict
            raise RuntimeError(f"credit entry {kind}:{ref!r} disappeared after conflict")
        return existing

    await _set_balance(db, user_id, new_balance)
    await db.commit()
    return entry


async def settle_usage(
    db: AsyncSession,
    user_id: uuid.UUID,
    units: int,
    ref: str,
    meta: dict[str, Any] | None = None,
    *,
    write_zero_row: bool = False,
) -> int:
    """Charge up to ``units`` and return the amount actually charged.

    The charge is ``min(units, balance)``; the balance never goes negative.
    Idempotent on ``('usage', ref)``: a duplicate returns the earlier charge
    and changes nothing. A zero-unit settle writes no row unless
    ``write_zero_row`` is set, which writes one zero-amount audit row (used
    when a run's charge is waived: the balance is unchanged but the attempt
    stays visible in the ledger).
    """
    if units < 0:
        raise ValueError("usage units cannot be negative")
    if units == 0 and not write_zero_row:
        return 0

    await ensure_account(db, user_id)
    balance = await _lock_balance(db, user_id)

    existing = await _find_entry(db, "usage", ref)
    if existing is not None:
        await db.commit()
        return -int(existing.amount)

    charged = min(units, balance)
    new_balance = balance - charged
    entry = await _insert_entry(
        db,
        user_id=user_id,
        kind="usage",
        amount=-charged,
        balance_after=new_balance,
        ref=ref,
        meta=dict(meta or {}),
    )
    if entry is None:
        # Backstop for a writer that did not take the account lock. Undo the
        # (not yet applied) balance update and report the stored charge.
        await db.rollback()
        existing = await _find_entry(db, "usage", ref)
        if existing is None:  # pragma: no cover - the row must exist after conflict
            raise RuntimeError(f"credit entry usage:{ref!r} disappeared after conflict")
        return -int(existing.amount)

    if charged:
        await _set_balance(db, user_id, new_balance)
    await db.commit()
    return charged


async def reverse_purchase(
    db: AsyncSession,
    user_id: uuid.UUID,
    units: int,
    ref: str,
    meta: dict[str, Any] | None = None,
) -> tuple[CreditLedger, int]:
    """Reverse up to ``units`` of purchased credits, recording any shortfall.

    Deducts ``min(units, current balance)`` because the account CHECK forbids
    a negative balance. Idempotent on ``('reversal', ref)``: a duplicate
    returns the earlier entry and its recorded shortfall and changes nothing.

    Returns ``(entry, shortfall)`` where ``shortfall = units - deducted`` and
    is stored under ``meta["shortfall_units"]``. Callers that own an order
    record the shortfall on that row too; this function logs a WARNING when
    it is non-zero so an operator can see the platform absorbed the gap.
    """
    if not isinstance(units, int) or isinstance(units, bool) or units < 0:
        raise ValueError("reversal units cannot be negative")
    if not isinstance(ref, str) or not ref.strip():
        raise ValueError("reversal ref cannot be empty")

    await ensure_account(db, user_id)
    balance = await _lock_balance(db, user_id)

    existing = await _find_entry(db, "reversal", ref)
    if existing is not None:
        await db.commit()
        return existing, _entry_shortfall(existing)

    applied = min(units, balance)
    shortfall = units - applied
    new_balance = balance - applied
    entry_meta = dict(meta or {})
    entry_meta["shortfall_units"] = shortfall

    if shortfall:
        logger.warning(
            "Credit reversal %s short by %d units for user %s "
            "(requested %d, available %d); balance clamped at 0.",
            ref,
            shortfall,
            user_id,
            units,
            balance,
        )

    entry = await _insert_entry(
        db,
        user_id=user_id,
        kind="reversal",
        amount=-applied,
        balance_after=new_balance,
        ref=ref,
        meta=entry_meta,
    )
    if entry is None:
        # Backstop for a writer that ignored the account lock. Undo the
        # (not yet applied) balance update and report the stored reversal.
        await db.rollback()
        existing = await _find_entry(db, "reversal", ref)
        if existing is None:  # pragma: no cover - the row must exist after conflict
            raise RuntimeError(
                f"credit entry reversal:{ref!r} disappeared after conflict"
            )
        return existing, _entry_shortfall(existing)

    if applied:
        await _set_balance(db, user_id, new_balance)
    await db.commit()
    return entry, shortfall
