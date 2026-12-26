"""Read-only billing endpoints.

Balances and ledger rows are exposed in stored integer units plus a decimal
string in user-facing credits. The ledger never returns the raw ``meta`` JSON;
it returns a whitelisted summary instead so provider payloads and internal ids
cannot leak into the client.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.v1.dependencies import enforce_billing_rate_limit
from db import CreditLedger, User, get_db
from schemas import (
    BalanceResponse,
    LedgerEntryResponse,
    LedgerResponse,
)
from services.credits import credits_as_text, get_balance

router = APIRouter()

_LEDGER_DEFAULT_LIMIT = 50
_LEDGER_MAX_LIMIT = 100
_SUMMARY_MAX_CHARS = 200
_REVERSAL_SUMMARIES = frozenset({"Refund adjustment", "Chargeback adjustment"})
# Only rows tied to a provider payment or refund expose their reference id.
_REFERENCE_KINDS = frozenset({"purchase", "reversal"})


def _usage_summary(usage: Any) -> str | None:
    """Describe a usage record without echoing its raw structure."""
    if not isinstance(usage, dict):
        return None

    llm_calls = usage.get("llm")
    calls = len(llm_calls) if isinstance(llm_calls, list) else 0
    flat_charges = usage.get("flat")
    searches = 0
    if isinstance(flat_charges, list):
        searches = sum(
            1
            for charge in flat_charges
            if isinstance(charge, dict) and charge.get("name") == "web_search"
        )

    parts = [f"{calls} model call{'s' if calls != 1 else ''}"]
    if searches:
        parts.append(f"{searches} web search{'es' if searches != 1 else ''}")
    estimated = isinstance(llm_calls, list) and any(
        isinstance(call, dict) and call.get("estimated") for call in llm_calls
    )
    if estimated:
        parts.append("estimated")
    return ", ".join(parts)


def _ledger_summary(entry: CreditLedger) -> str:
    meta = entry.meta_ if isinstance(entry.meta_, dict) else {}

    if entry.kind == "usage":
        ingest = meta.get("ingest")
        if isinstance(ingest, dict) and isinstance(ingest.get("chunks"), int):
            chunks = ingest["chunks"]
            return f"Document indexing, {chunks} chunk{'s' if chunks != 1 else ''}"
        summary = _usage_summary(meta.get("usage"))
        return summary or "Usage"

    if entry.kind == "purchase":
        reason = meta.get("reason")
        if isinstance(reason, str):
            text = reason.strip()
            if text.endswith(" purchase") and len(text) > len(" purchase"):
                pack_name = text[: -len(" purchase")]
                # Readable regardless of whether the configured pack name
                # already carries a "pack" suffix.
                if not pack_name.lower().endswith("pack"):
                    pack_name = f"{pack_name} pack"
                return f"Purchased {pack_name}"[:_SUMMARY_MAX_CHARS]

    if entry.kind == "reversal":
        # Only server-written, known reversal reasons are shown; any other
        # meta value falls back to a fixed label instead of echoing raw JSON.
        reason = meta.get("reason")
        if isinstance(reason, str) and reason.strip() in _REVERSAL_SUMMARIES:
            return reason.strip()
        return "Refund adjustment"

    reason = meta.get("reason")
    if isinstance(reason, str) and reason.strip():
        return reason.strip()[:_SUMMARY_MAX_CHARS]

    return entry.kind.capitalize()


def _ledger_entry(entry: CreditLedger) -> LedgerEntryResponse:
    fields: dict[str, Any] = {
        "id": int(entry.id),
        "kind": entry.kind,
        "amount_units": int(entry.amount),
        "amount_credits": credits_as_text(int(entry.amount)),
        "balance_after_units": int(entry.balance_after),
        "balance_after_credits": credits_as_text(int(entry.balance_after)),
        "summary": _ledger_summary(entry),
        "created_at": entry.created_at,
    }
    if entry.kind in _REFERENCE_KINDS:
        fields["reference"] = entry.ref
    # Leaving ``reference`` unset on other kinds lets the response exclude it
    # from their JSON while keeping ``meta`` out of the schema entirely.
    return LedgerEntryResponse(**fields)


@router.get(
    "/balance",
    response_model=BalanceResponse,
    summary="Current credit balance",
)
async def get_billing_balance(
    user: User = Depends(enforce_billing_rate_limit),
    db: AsyncSession = Depends(get_db),
) -> BalanceResponse:
    units = await get_balance(db, user.id)
    return BalanceResponse(
        balance_units=units,
        balance_credits=credits_as_text(units),
    )


@router.get(
    "/ledger",
    response_model=LedgerResponse,
    response_model_exclude_unset=True,
    summary="Credit ledger, newest first",
)
async def get_billing_ledger(
    limit: int = Query(
        default=_LEDGER_DEFAULT_LIMIT,
        ge=1,
        le=_LEDGER_MAX_LIMIT,
    ),
    before_id: int | None = Query(default=None, ge=1),
    user: User = Depends(enforce_billing_rate_limit),
    db: AsyncSession = Depends(get_db),
) -> LedgerResponse:
    stmt = select(CreditLedger).where(CreditLedger.user_id == user.id)
    if before_id is not None:
        stmt = stmt.where(CreditLedger.id < before_id)
    # Fetch one extra row to tell the client whether another page exists.
    stmt = stmt.order_by(CreditLedger.id.desc()).limit(limit + 1)

    rows = list((await db.execute(stmt)).scalars().all())
    has_more = len(rows) > limit
    page = rows[:limit]

    return LedgerResponse(
        entries=[_ledger_entry(entry) for entry in page],
        next_before_id=int(page[-1].id) if has_more and page else None,
    )
