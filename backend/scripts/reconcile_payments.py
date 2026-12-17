"""Safety net for missed payment webhooks.

Run from ``backend/`` with the real ``app.env`` loaded:

    python scripts/reconcile_payments.py [--min-age-minutes 10]

Finds local orders still in status ``created`` that are older than the given
age (default 10 minutes, so an in-flight checkout is not disturbed) and
younger than 7 days, asks the configured payment provider whether any captured
payment exists for the provider order, and fulfils it through the same
idempotent ``fulfil_order`` used by the verify endpoint and webhook.

The script is safe to run repeatedly and concurrently with live traffic:
fulfilment is idempotent on the provider payment id and locks the order row.
Local orders whose provider order id was never returned (``local-`` prefix)
are skipped because there is no provider id to query.

Run it manually inside the backend container:

    docker compose --env-file deploy/.env.production \\
        -f deploy/docker-compose.prod.yml exec -T backend \\
        python scripts/reconcile_payments.py

or hourly via ``deploy/systemd/app-reconcile.timer``.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from core.config import settings  # noqa: E402
from db import AsyncSessionLocal, PaymentOrder, engine  # noqa: E402
from services.payments.factory import build_payment_provider  # noqa: E402
from services.payments.fulfilment import (  # noqa: E402
    PENDING_PROVIDER_ORDER_PREFIX,
    OrderMismatchError,
    OrderNotFoundError,
    fulfil_order,
)
from services.payments.provider import PaymentProvider  # noqa: E402
from services.payments.types import (  # noqa: E402
    PaymentProviderError,
    ProviderPayment,
)

logger = logging.getLogger(__name__)

DEFAULT_MIN_AGE_MINUTES = 10
MAX_AGE_DAYS = 7
SUMMARY_KEYS = (
    "scanned",
    "fulfilled",
    "no_payment",
    "refused",
    "skipped_placeholder",
    "skipped_provider",
    "errors",
)


def _empty_summary() -> dict[str, int]:
    return {key: 0 for key in SUMMARY_KEYS}


def _matching_capture(
    payments: list[ProviderPayment], order: PaymentOrder
) -> ProviderPayment | None:
    for payment in payments:
        if payment.status.strip().lower() != "captured":
            continue
        if (
            payment.provider_order_id is not None
            and payment.provider_order_id != order.provider_order_id
        ):
            continue
        if int(payment.amount_paise) != int(order.amount_paise):
            continue
        if payment.currency.strip().upper() != order.currency:
            continue
        return payment
    return None


async def reconcile_open_orders(
    db: AsyncSession,
    provider: PaymentProvider,
    *,
    min_age_minutes: int = DEFAULT_MIN_AGE_MINUTES,
    now: datetime | None = None,
) -> dict[str, int]:
    """Fulfil captured orders whose webhook did not arrive.

    Returns counters for scanned, fulfilled, unsettled and skipped orders.
    Provider/network failures are counted per order and never abort the run.
    """
    if min_age_minutes < 0:
        raise ValueError("min_age_minutes cannot be negative.")
    reference = now or datetime.now(UTC)
    newest_allowed = reference - timedelta(minutes=min_age_minutes)
    oldest_allowed = reference - timedelta(days=MAX_AGE_DAYS)

    result = await db.execute(
        select(PaymentOrder)
        .where(
            PaymentOrder.status == "created",
            PaymentOrder.created_at <= newest_allowed,
            PaymentOrder.created_at >= oldest_allowed,
        )
        .order_by(PaymentOrder.created_at)
    )
    orders = list(result.scalars().all())
    summary = _empty_summary()

    for order in orders:
        summary["scanned"] += 1
        if order.provider != provider.provider_name:
            summary["skipped_provider"] += 1
            continue
        if order.provider_order_id.startswith(PENDING_PROVIDER_ORDER_PREFIX):
            summary["skipped_placeholder"] += 1
            continue

        try:
            payments = await provider.fetch_order_payments(
                order.provider_order_id
            )
        except PaymentProviderError as exc:
            summary["errors"] += 1
            logger.warning(
                "Reconcile: provider lookup failed for local order %s (%s)",
                order.id,
                type(exc).__name__,
            )
            continue

        capture = _matching_capture(payments, order)
        if capture is None:
            summary["no_payment"] += 1
            continue

        try:
            await fulfil_order(
                db,
                order.id,
                capture.provider_payment_id,
                int(capture.amount_paise),
                capture.currency,
            )
        except OrderNotFoundError:
            summary["errors"] += 1
            logger.warning(
                "Reconcile: local order %s disappeared while fulfilling",
                order.id,
            )
        except OrderMismatchError as exc:
            summary["refused"] += 1
            logger.warning(
                "Reconcile: refused fulfilment for local order %s: %s",
                order.id,
                exc,
            )
        except Exception as exc:  # keep going: one bad order must not stop the run
            summary["errors"] += 1
            logger.warning(
                "Reconcile: fulfilment failed for local order %s (%s)",
                order.id,
                type(exc).__name__,
            )
        else:
            summary["fulfilled"] += 1

    return summary


def format_summary(summary: dict[str, int]) -> str:
    return (
        "Payment reconciliation: "
        f"{summary['scanned']} scanned, "
        f"{summary['fulfilled']} fulfilled, "
        f"{summary['no_payment']} without captured payment, "
        f"{summary['refused']} refused, "
        f"{summary['skipped_placeholder']} placeholder, "
        f"{summary['skipped_provider']} other-provider, "
        f"{summary['errors']} error(s)"
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Fulfil locally created payment orders that have a captured "
            "provider payment but no recorded grant."
        )
    )
    parser.add_argument(
        "--min-age-minutes",
        type=int,
        default=DEFAULT_MIN_AGE_MINUTES,
        help=(
            "Only reconcile orders older than this many minutes "
            f"(default {DEFAULT_MIN_AGE_MINUTES})."
        ),
    )
    return parser


async def _run(min_age_minutes: int) -> dict[str, int]:
    provider = build_payment_provider()
    try:
        async with AsyncSessionLocal() as db:
            return await reconcile_open_orders(
                db, provider, min_age_minutes=min_age_minutes
            )
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.min_age_minutes < 0:
        print("--min-age-minutes cannot be negative.", file=sys.stderr)
        return 2
    if not settings.PAYMENTS_ENABLED:
        print("Payments are disabled (PAYMENTS_ENABLED=false); nothing to reconcile.")
        return 0
    try:
        summary = asyncio.run(_run(args.min_age_minutes))
    except Exception as exc:  # never print credentials or provider bodies
        print(
            f"Payment reconciliation failed ({type(exc).__name__}); "
            "check payment settings and the database.",
            file=sys.stderr,
        )
        return 1
    print(format_summary(summary))
    return 1 if summary["errors"] else 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    raise SystemExit(main())
