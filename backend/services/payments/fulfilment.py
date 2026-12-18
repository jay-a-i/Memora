"""Provider-neutral order fulfilment, refunds and webhook event application.

This module imports only the neutral payment types and never a concrete
provider adapter. Every operation is idempotent: the verify endpoint, webhook
deliveries and the reconciliation script may run concurrently or retry after a
crash between the ledger write and the order update.

Amounts are integer paise and credits are integer stored units; no floats are
used in any calculation.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core import settings
from db import CreditLedger, PaymentOrder
from services.credits import grant, reverse_purchase

from .types import WebhookEvent

logger = logging.getLogger(__name__)

# Placeholder stored on a local order until the provider returns its id. If the
# process dies between the local insert and the provider call the order stays
# ``created`` with this prefix; reconciliation marks it failed instead of
# asking the provider about an id it never issued.
PENDING_PROVIDER_ORDER_PREFIX = "local-"

REFUND_REASON = "Refund adjustment"
CHARGEBACK_REASON = "Chargeback adjustment"


class PaymentOrderError(Exception):
    """A payment order could not be applied (never contains provider payloads)."""


class OrderNotFoundError(PaymentOrderError):
    """The local order does not exist."""


class OrderMismatchError(PaymentOrderError):
    """The payment, refund or amount does not match the stored order."""


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _order_pack_name(order: PaymentOrder) -> str:
    pack = settings.credit_pack(order.pack_id)
    if pack is not None:
        return pack.name
    meta = order.meta_ if isinstance(order.meta_, dict) else {}
    stored = meta.get("pack_name")
    if isinstance(stored, str) and stored.strip():
        return stored.strip()
    return order.pack_id


async def _lock_order(db: AsyncSession, order_id: uuid.UUID) -> PaymentOrder | None:
    result = await db.execute(
        select(PaymentOrder)
        .where(PaymentOrder.id == order_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


async def _find_reversal(
    db: AsyncSession, refund_id: str
) -> CreditLedger | None:
    result = await db.execute(
        select(CreditLedger).where(
            CreditLedger.kind == "reversal",
            CreditLedger.ref == refund_id,
        )
    )
    return result.scalar_one_or_none()


async def _record_paid(
    db: AsyncSession, order: PaymentOrder, provider_payment_id: str
) -> None:
    """Mark a fulfilled order paid (idempotent; keeps refund state intact)."""
    changed = False
    if order.provider_payment_id is None:
        order.provider_payment_id = provider_payment_id
        changed = True
    if order.status not in ("paid", "partially_refunded", "refunded"):
        order.status = "paid"
        changed = True
    if order.paid_at is None:
        order.paid_at = _utcnow()
        changed = True
    if changed:
        order.updated_at = _utcnow()
        await db.commit()


async def fulfil_order(
    db: AsyncSession,
    order_id: uuid.UUID,
    provider_payment_id: str,
    amount: int,
    currency: str,
) -> CreditLedger:
    """Grant the order's credits and mark it paid.

    The order row is locked and the amount/currency are checked before
    anything is granted. ``grant`` is idempotent on the provider payment id,
    so a crash after the grant but before the order update is recovered by the
    next delivery; concurrent verify/webhook calls produce a single ledger row
    and a single balance increase.
    """
    if not isinstance(provider_payment_id, str) or not provider_payment_id.strip():
        raise OrderMismatchError("Missing provider payment id.")
    provider_payment_id = provider_payment_id.strip()
    if not isinstance(amount, int) or isinstance(amount, bool):
        raise OrderMismatchError("Invalid payment amount.")
    if not isinstance(currency, str) or not currency.strip():
        raise OrderMismatchError("Invalid payment currency.")

    order = await _lock_order(db, order_id)
    if order is None:
        raise OrderNotFoundError("Order not found.")
    if (
        int(amount) != int(order.amount_paise)
        or currency.strip().upper() != order.currency
    ):
        raise OrderMismatchError(
            "Payment amount or currency does not match the order."
        )
    if (
        order.provider_payment_id is not None
        and order.provider_payment_id != provider_payment_id
    ):
        raise OrderMismatchError("Order was already fulfilled by another payment.")

    pack_name = _order_pack_name(order)
    entry = await grant(
        db,
        order.user_id,
        int(order.credit_units),
        "purchase",
        provider_payment_id,
        {"reason": f"{pack_name} purchase", "order_id": str(order.id)},
    )
    if entry.user_id != order.user_id:
        raise OrderMismatchError("Payment id belongs to another account.")
    if int(entry.amount) != int(order.credit_units):
        raise OrderMismatchError(
            "Payment id was already used for a different purchase."
        )

    await _record_paid(db, order, provider_payment_id)
    return entry


async def _reversal_totals(
    db: AsyncSession, order_id: uuid.UUID
) -> tuple[int, int]:
    """Sum refunded paise and credited shortfalls from committed reversal rows."""
    result = await db.execute(
        select(CreditLedger).where(
            CreditLedger.kind == "reversal",
            CreditLedger.meta_["order_id"].astext == str(order_id),
        )
    )
    refunded_paise = 0
    shortfall_units = 0
    for row in result.scalars().all():
        meta = row.meta_ if isinstance(row.meta_, dict) else {}
        refunded = meta.get("refund_amount_paise")
        if isinstance(refunded, int) and not isinstance(refunded, bool) and refunded > 0:
            refunded_paise += refunded
        shortfall = meta.get("shortfall_units")
        if (
            isinstance(shortfall, int)
            and not isinstance(shortfall, bool)
            and shortfall > 0
        ):
            shortfall_units += shortfall
    return refunded_paise, shortfall_units


async def _refresh_order_refund_state(
    db: AsyncSession, order_id: uuid.UUID
) -> PaymentOrder:
    """Derive refund totals from the committed ledger and store them on the order."""
    order = await _lock_order(db, order_id)
    if order is None:
        raise OrderNotFoundError("Order not found.")
    refunded_paise, shortfall_units = await _reversal_totals(db, order_id)
    refunded_paise = min(int(refunded_paise), int(order.amount_paise))
    order.refunded_paise = refunded_paise
    order.reversal_shortfall_units = shortfall_units
    order.status = (
        "refunded"
        if refunded_paise >= int(order.amount_paise)
        else "partially_refunded"
    )
    order.updated_at = _utcnow()
    await db.commit()
    return order


async def apply_refund(
    db: AsyncSession,
    order_id: uuid.UUID,
    *,
    refund_id: str,
    amount_paise: int,
    currency: str | None = None,
    full_refund: bool = False,
    reason: str = REFUND_REASON,
) -> CreditLedger:
    """Reverse purchased credits proportionally for a refund or chargeback.

    Units are derived from the cumulative refunded amount with floor division,
    so the total requested reversal across any number of partial refunds never
    exceeds ``credit_units`` and a full refund always reverses every unit. A
    duplicate refund id returns the existing reversal without changing the
    order state again (and repairs the order totals if a previous attempt
    crashed after writing the ledger row).
    """
    if not isinstance(refund_id, str) or not refund_id.strip():
        raise ValueError("refund_id is required.")
    refund_id = refund_id.strip()
    if (
        not isinstance(amount_paise, int)
        or isinstance(amount_paise, bool)
        or amount_paise <= 0
    ):
        raise ValueError("amount_paise must be a positive integer.")
    if reason not in (REFUND_REASON, CHARGEBACK_REASON):
        raise ValueError("unsupported reversal reason.")

    order = await _lock_order(db, order_id)
    if order is None:
        raise OrderNotFoundError("Order not found.")
    if currency is not None:
        if (
            not isinstance(currency, str)
            or currency.strip().upper() != order.currency
        ):
            raise OrderMismatchError("Refund currency does not match the order.")
    if order.provider_payment_id is None or order.status not in (
        "paid",
        "partially_refunded",
        "refunded",
    ):
        raise OrderMismatchError("Order is not paid; cannot apply a refund.")

    existing = await _find_reversal(db, refund_id)
    if existing is not None:
        if existing.user_id != order.user_id:
            raise OrderMismatchError("Refund belongs to another account.")
        meta = existing.meta_ if isinstance(existing.meta_, dict) else {}
        if meta.get("order_id") != str(order.id):
            raise OrderMismatchError("Refund id was used for a different order.")
        await _refresh_order_refund_state(db, order.id)
        return existing

    remaining_paise = int(order.amount_paise) - int(order.refunded_paise)
    if remaining_paise <= 0:
        raise OrderMismatchError("Order is already fully refunded.")
    requested_paise = int(order.amount_paise) if full_refund else int(amount_paise)
    refund_paise = min(requested_paise, remaining_paise)
    if refund_paise <= 0:
        raise OrderMismatchError("Refund amount is invalid.")

    previous_target = (
        int(order.credit_units) * int(order.refunded_paise)
    ) // int(order.amount_paise)
    new_total = int(order.refunded_paise) + refund_paise
    if new_total >= int(order.amount_paise):
        units_to_reverse = max(0, int(order.credit_units) - previous_target)
    else:
        new_target = (
            int(order.credit_units) * new_total
        ) // int(order.amount_paise)
        units_to_reverse = max(0, new_target - previous_target)
    units_to_reverse = min(
        units_to_reverse, max(0, int(order.credit_units) - previous_target)
    )

    entry, _shortfall = await reverse_purchase(
        db,
        order.user_id,
        units_to_reverse,
        refund_id,
        {
            "reason": reason,
            "order_id": str(order.id),
            "refund_amount_paise": refund_paise,
        },
    )
    if entry.user_id != order.user_id:
        raise OrderMismatchError("Refund belongs to another account.")
    await _refresh_order_refund_state(db, order.id)
    return entry


async def mark_order_failed(db: AsyncSession, order_id: uuid.UUID) -> bool:
    """Mark a still-open order failed. A later capture may still fulfil it."""
    order = await _lock_order(db, order_id)
    if order is None:
        raise OrderNotFoundError("Order not found.")
    if order.status != "created":
        return False
    order.status = "failed"
    order.updated_at = _utcnow()
    await db.commit()
    return True


async def _find_order_by_provider_order(
    db: AsyncSession, provider: str, provider_order_id: str
) -> PaymentOrder | None:
    result = await db.execute(
        select(PaymentOrder).where(
            PaymentOrder.provider == provider,
            PaymentOrder.provider_order_id == provider_order_id,
        )
    )
    return result.scalar_one_or_none()


async def _find_order_by_provider_payment(
    db: AsyncSession, provider: str, provider_payment_id: str
) -> PaymentOrder | None:
    result = await db.execute(
        select(PaymentOrder).where(
            PaymentOrder.provider == provider,
            PaymentOrder.provider_payment_id == provider_payment_id,
        )
    )
    return result.scalar_one_or_none()


def _warn_unprocessable(event: WebhookEvent, reason: str) -> None:
    logger.warning(
        "Payment webhook event %s (%s) could not be applied: %s",
        event.event_id,
        event.type,
        reason,
    )


async def process_webhook_event(
    db: AsyncSession, provider: str, event: WebhookEvent
) -> str:
    """Apply one verified neutral webhook event; return a short outcome label.

    Permanently unprocessable events (unknown order/payment, mismatched
    details) log a WARNING and return an outcome instead of raising, so the
    endpoint can acknowledge them with 200. Database failures propagate so the
    caller answers 5xx and the provider retries.
    """
    if event.type == "ignored":
        return "ignored"

    if event.type == "payment_captured":
        if (
            not event.provider_order_id
            or not event.provider_payment_id
            or event.amount_paise is None
            or not event.currency
        ):
            _warn_unprocessable(event, "incomplete payment event")
            return "unprocessed"
        order = await _find_order_by_provider_order(
            db, provider, event.provider_order_id
        )
        if order is None:
            _warn_unprocessable(event, "unknown order")
            return "unprocessed"
        try:
            await fulfil_order(
                db,
                order.id,
                event.provider_payment_id,
                int(event.amount_paise),
                event.currency,
            )
        except OrderNotFoundError:
            _warn_unprocessable(event, "order disappeared")
            return "unprocessed"
        except OrderMismatchError as exc:
            logger.warning(
                "Payment webhook event %s (%s) refused: %s",
                event.event_id,
                event.type,
                exc,
            )
            return "refused"
        return "fulfilled"

    if event.type == "payment_failed":
        if not event.provider_order_id or not event.provider_payment_id:
            _warn_unprocessable(event, "incomplete failure event")
            return "unprocessed"
        order = await _find_order_by_provider_order(
            db, provider, event.provider_order_id
        )
        if order is None:
            _warn_unprocessable(event, "unknown order")
            return "unprocessed"
        try:
            await mark_order_failed(db, order.id)
        except OrderNotFoundError:
            _warn_unprocessable(event, "order disappeared")
            return "unprocessed"
        return "failed"

    if event.type in ("refund_processed", "dispute_lost"):
        is_dispute = event.type == "dispute_lost"
        reversal_id = (
            event.provider_dispute_id if is_dispute else event.provider_refund_id
        )
        if (
            not event.provider_payment_id
            or not reversal_id
            or event.amount_paise is None
            or not event.currency
        ):
            _warn_unprocessable(event, "incomplete refund event")
            return "unprocessed"
        order = await _find_order_by_provider_payment(
            db, provider, event.provider_payment_id
        )
        if order is None:
            _warn_unprocessable(event, "unknown payment")
            return "unprocessed"
        try:
            await apply_refund(
                db,
                order.id,
                refund_id=reversal_id,
                amount_paise=int(event.amount_paise),
                currency=event.currency,
                full_refund=is_dispute,
                reason=CHARGEBACK_REASON if is_dispute else REFUND_REASON,
            )
        except OrderNotFoundError:
            _warn_unprocessable(event, "order disappeared")
            return "unprocessed"
        except OrderMismatchError as exc:
            logger.warning(
                "Payment webhook event %s (%s) refused: %s",
                event.event_id,
                event.type,
                exc,
            )
            return "refused"
        return "refunded"

    _warn_unprocessable(event, "unknown event type")
    return "ignored"
