"""Credit purchase endpoints and the provider webhook.

The client only ever chooses a server-configured pack id. Amounts, credit
units, currency and provider ids all come from the server-side pack and the
configured provider. The key secret, webhook secret and provider response
bodies never reach a response or a log line.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from api.v1.dependencies import (
    enforce_billing_checkout_rate_limit,
)
from core import settings
from core._limiter import check_payment_webhook_rate_limit
from db import PaymentEvent, PaymentOrder, User, get_db
from schemas import (
    CheckoutRequest,
    CheckoutResponse,
    CheckoutVerifyRequest,
    CheckoutVerifyResponse,
    CreditPackResponse,
    CreditPacksResponse,
    WebhookResponse,
)
from services.credits import credits_as_text, get_balance
from services.payments.factory import build_payment_provider
from services.payments.fulfilment import (
    PENDING_PROVIDER_ORDER_PREFIX,
    OrderMismatchError,
    OrderNotFoundError,
    fulfil_order,
    process_webhook_event,
)
from services.payments.provider import PaymentProvider
from services.payments.types import (
    PaymentProviderError,
    PaymentProviderPayloadError,
    WebhookSignatureError,
)

logger = logging.getLogger(__name__)

router = APIRouter()

_WEBHOOK_BODY_CAP_BYTES = 64 * 1024
_OPEN_ORDER_WINDOW = timedelta(hours=1)
_PRICE_CURRENCY = "INR"
_MAX_PACKS_CACHE_SECONDS = 60


def _require_payments_enabled() -> None:
    if not settings.PAYMENTS_ENABLED:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Not found",
        )


def get_payment_provider() -> PaymentProvider:
    """FastAPI dependency resolving the configured provider."""
    return build_payment_provider()


def _format_price_display(paise: int) -> str:
    """Format integer paise as an INR display string without floats."""
    rupees, remainder = divmod(int(paise), 100)
    grouped = f"{rupees:,}"
    if remainder:
        return f"₹{grouped}.{remainder:02d}"
    return f"₹{grouped}"


@router.get(
    "/packs",
    response_model=CreditPacksResponse,
    summary="Configured credit packs (public)",
)
async def get_credit_packs(response: Response) -> CreditPacksResponse:
    response.headers["Cache-Control"] = f"public, max-age={_MAX_PACKS_CACHE_SECONDS}"
    if not settings.PAYMENTS_ENABLED:
        return CreditPacksResponse(enabled=False, currency=_PRICE_CURRENCY, packs=[])
    return CreditPacksResponse(
        enabled=True,
        currency=_PRICE_CURRENCY,
        packs=[
            CreditPackResponse(
                id=pack.id,
                name=pack.name,
                price_paise=int(pack.price_paise),
                price_display=_format_price_display(int(pack.price_paise)),
                credits=int(pack.credits),
            )
            for pack in settings.CREDIT_PACKS
        ],
    )


@router.post(
    "/checkout",
    response_model=CheckoutResponse,
    dependencies=[Depends(_require_payments_enabled)],
    summary="Start a credit purchase",
)
async def create_checkout(
    payload: CheckoutRequest,
    user: User = Depends(enforce_billing_checkout_rate_limit),
    db: AsyncSession = Depends(get_db),
    provider: PaymentProvider = Depends(get_payment_provider),
) -> CheckoutResponse:
    pack = settings.credit_pack(payload.pack_id)
    if pack is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Credit pack not found.",
        )

    cutoff = datetime.now(UTC) - _OPEN_ORDER_WINDOW
    open_orders = int(
        (
            await db.execute(
                select(func.count())
                .select_from(PaymentOrder)
                .where(
                    PaymentOrder.user_id == user.id,
                    PaymentOrder.status == "created",
                    PaymentOrder.created_at >= cutoff,
                )
            )
        ).scalar_one()
    )
    if open_orders >= int(settings.MAX_OPEN_ORDERS_PER_USER):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many open orders. Please try again later.",
        )

    credit_units = int(pack.credits) * int(settings.CREDIT_UNITS_PER_CREDIT)
    order_id = uuid.uuid4()
    order = PaymentOrder(
        id=order_id,
        user_id=user.id,
        provider=provider.provider_name,
        provider_order_id=f"{PENDING_PROVIDER_ORDER_PREFIX}{order_id}",
        pack_id=pack.id,
        amount_paise=int(pack.price_paise),
        currency=_PRICE_CURRENCY,
        credit_units=credit_units,
        status="created",
        meta_={"pack_name": pack.name},
    )
    db.add(order)
    await db.commit()

    try:
        provider_order = await provider.create_order(
            amount_paise=int(pack.price_paise),
            currency=_PRICE_CURRENCY,
            receipt=f"memora-{order_id.hex}",
            notes={"order_id": str(order_id), "pack_id": pack.id},
        )
        if (
            not isinstance(provider_order.provider_order_id, str)
            or not provider_order.provider_order_id.strip()
            or int(provider_order.amount_paise) != int(pack.price_paise)
            or str(provider_order.currency).strip().upper() != _PRICE_CURRENCY
        ):
            raise PaymentProviderError("Payment provider returned an invalid order.")
    except Exception as exc:
        # Never relay provider details, bodies or exception text to the client.
        logger.warning(
            "Payment provider order creation failed for local order %s (%s)",
            order_id,
            type(exc).__name__,
        )
        order.status = "failed"
        order.updated_at = datetime.now(UTC)
        await db.commit()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not start checkout. Please try again.",
        ) from None

    order.provider_order_id = provider_order.provider_order_id.strip()
    order.updated_at = datetime.now(UTC)
    await db.commit()

    return CheckoutResponse(
        order_id=order.id,
        provider=order.provider,
        provider_order_id=order.provider_order_id,
        key_id=settings.RAZORPAY_KEY_ID,
        amount_paise=int(order.amount_paise),
        currency=order.currency,
        pack_name=pack.name,
        prefill_email=user.email,
    )


@router.post(
    "/checkout/verify",
    response_model=CheckoutVerifyResponse,
    dependencies=[Depends(_require_payments_enabled)],
    summary="Verify a checkout payment",
)
async def verify_checkout(
    payload: CheckoutVerifyRequest,
    user: User = Depends(enforce_billing_checkout_rate_limit),
    db: AsyncSession = Depends(get_db),
    provider: PaymentProvider = Depends(get_payment_provider),
) -> CheckoutVerifyResponse:
    order = (
        await db.execute(
            select(PaymentOrder).where(
                PaymentOrder.id == payload.order_id,
                PaymentOrder.user_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if order is None or order.provider != provider.provider_name:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found.",
        )

    if not provider.verify_checkout_signature(
        provider_order_id=order.provider_order_id,
        provider_payment_id=payload.provider_payment_id,
        signature=payload.signature,
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid payment signature.",
        )

    try:
        payment = await provider.fetch_payment(payload.provider_payment_id)
    except PaymentProviderError:
        logger.warning(
            "Payment provider fetch failed while verifying local order %s",
            order.id,
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not verify the payment. Please try again.",
        ) from None

    if (
        payment.provider_payment_id != payload.provider_payment_id
        or payment.provider_order_id != order.provider_order_id
        or int(payment.amount_paise) != int(order.amount_paise)
        or payment.currency.strip().upper() != order.currency
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Payment details do not match this order.",
        )

    payment_status = payment.status.strip().lower()
    if payment_status == "authorized":
        # The webhook finishes authorisation/capture; grant nothing now.
        return CheckoutVerifyResponse(status="pending")
    if payment_status != "captured":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Payment was not successful.",
        )

    try:
        await fulfil_order(
            db,
            order.id,
            payment.provider_payment_id,
            int(payment.amount_paise),
            payment.currency,
        )
    except OrderNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found.",
        ) from None
    except OrderMismatchError as exc:
        logger.warning(
            "Refused fulfilment while verifying local order %s: %s",
            order.id,
            exc,
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Payment could not be applied to this order.",
        ) from None

    balance = await get_balance(db, user.id)
    return CheckoutVerifyResponse(
        status="paid",
        balance_units=balance,
        balance_credits=credits_as_text(balance),
    )


async def _read_webhook_body(
    request: Request, limit: int = _WEBHOOK_BODY_CAP_BYTES
) -> bytes:
    """Read the raw webhook body once, aborting above the small cap."""
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            declared = int(content_length)
        except ValueError:
            declared = None
        if declared is not None and declared > limit:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="Webhook body is too large.",
            )
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        if not chunk:
            continue
        total += len(chunk)
        if total > limit:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="Webhook body is too large.",
            )
        chunks.append(chunk)
    return b"".join(chunks)


@router.post(
    "/webhooks/razorpay",
    response_model=WebhookResponse,
    dependencies=[Depends(_require_payments_enabled)],
    summary="Razorpay webhook receiver",
)
async def razorpay_webhook(
    request: Request,
    db: AsyncSession = Depends(get_db),
    provider: PaymentProvider = Depends(get_payment_provider),
) -> WebhookResponse:
    client = request.client
    await check_payment_webhook_rate_limit(
        client.host if client is not None else "unknown"
    )

    raw_body = await _read_webhook_body(request)
    try:
        # Signature verification happens inside parse_webhook before any byte
        # of the payload is trusted or any database statement is issued.
        event = provider.parse_webhook(raw_body, request.headers)
    except WebhookSignatureError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid webhook signature.",
        ) from None
    except PaymentProviderPayloadError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Malformed webhook payload.",
        ) from None
    except PaymentProviderError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid webhook payload.",
        ) from None

    inserted = (
        await db.execute(
            pg_insert(PaymentEvent.__table__)
            .values(
                provider=provider.provider_name,
                event_id=event.event_id,
                event_type=event.type,
                received_at=datetime.now(UTC),
            )
            .on_conflict_do_nothing(index_elements=["provider", "event_id"])
            .returning(PaymentEvent.event_id)
        )
    ).scalar_one_or_none()
    await db.commit()

    if inserted is None:
        existing = (
            await db.execute(
                select(PaymentEvent).where(
                    PaymentEvent.provider == provider.provider_name,
                    PaymentEvent.event_id == event.event_id,
                )
            )
        ).scalar_one_or_none()
        if existing is not None and existing.processed_at is not None:
            return WebhookResponse(status="ok")
        # An existing row with processed_at NULL means an earlier attempt
        # crashed mid-processing; fall through and apply the event again.

    await process_webhook_event(db, provider.provider_name, event)

    await db.execute(
        update(PaymentEvent)
        .where(
            PaymentEvent.provider == provider.provider_name,
            PaymentEvent.event_id == event.event_id,
        )
        .values(processed_at=datetime.now(UTC))
    )
    await db.commit()
    return WebhookResponse(status="ok")
