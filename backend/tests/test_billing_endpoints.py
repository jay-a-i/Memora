"""Billing read endpoints: formatting, keyset pagination and safe summaries."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from api.v1.endpoints import billing as billing_endpoints
from db import CreditLedger
from tests.support import FakeDB, FakeResult, make_user


class BillingDB(FakeDB):
    def __init__(self, *, balance: int = 0, entries: list[CreditLedger] | None = None) -> None:
        super().__init__(self._route)
        self.balance = balance
        self.entries = entries or []
        self.ledger_params: list[dict] = []

    def _route(self, statement) -> FakeResult:
        sql = str(statement).lower()
        if "credit_accounts" in sql:
            if "insert" in sql or "update" in sql:
                return FakeResult([])
            return FakeResult([self.balance])
        if "credit_ledger" in sql:
            self.ledger_params.append(statement.compile().params)
            return FakeResult(self.entries)
        return FakeResult([])


def _entry(
    *,
    entry_id: int,
    kind: str = "usage",
    amount: int = -2_500,
    balance_after: int = 7_500,
    ref: str | None = None,
    meta: dict | None = None,
) -> CreditLedger:
    return CreditLedger(
        id=entry_id,
        user_id=uuid.uuid4(),
        kind=kind,
        amount=amount,
        balance_after=balance_after,
        ref=ref if ref is not None else f"ref-{entry_id}",
        meta_=meta or {},
        created_at=datetime.now(UTC),
    )


async def test_balance_is_returned_in_units_and_credits():
    user = make_user()
    db = BillingDB(balance=15_000)

    response = await billing_endpoints.get_billing_balance(user=user, db=db)

    assert response.balance_units == 15_000
    assert response.balance_credits == "1.5"


async def test_a_new_account_reports_zero():
    user = make_user()
    db = BillingDB(balance=0)

    response = await billing_endpoints.get_billing_balance(user=user, db=db)

    assert response.balance_units == 0
    assert response.balance_credits == "0"


async def test_ledger_pages_newest_first_with_a_keyset_cursor():
    user = make_user()
    entries = [_entry(entry_id=5), _entry(entry_id=4), _entry(entry_id=3)]
    db = BillingDB(entries=entries)

    page = await billing_endpoints.get_billing_ledger(
        limit=2, before_id=None, user=user, db=db
    )

    assert [entry.id for entry in page.entries] == [5, 4]
    assert page.next_before_id == 4
    # One extra row is requested to detect the next page.
    assert 3 in db.ledger_params[0].values()

    # The fake does not apply the cursor, so return only the remaining row.
    db.entries = [_entry(entry_id=3)]
    last_page = await billing_endpoints.get_billing_ledger(
        limit=2, before_id=page.next_before_id, user=user, db=db
    )
    assert [entry.id for entry in last_page.entries] == [3]
    assert last_page.next_before_id is None


async def test_ledger_entry_exposes_credits_and_a_safe_usage_summary():
    user = make_user()
    entry = _entry(
        entry_id=7,
        meta={
            "usage": {
                "total_units": 2_500,
                "llm": [
                    {"model": "test/llm", "input_tokens": 10, "output_tokens": 5, "units": 1},
                    {"model": "test/llm", "input_tokens": 20, "output_tokens": 5, "units": 1},
                ],
                "flat": [{"name": "web_search", "units": 1000}],
            }
        },
    )
    db = BillingDB(entries=[entry])

    page = await billing_endpoints.get_billing_ledger(
        limit=10, before_id=None, user=user, db=db
    )

    [response] = page.entries
    assert response.amount_units == -2_500
    assert response.amount_credits == "-0.25"
    assert response.balance_after_credits == "0.75"
    assert response.summary == "2 model calls, 1 web search"


async def test_an_estimated_usage_summary_says_so():
    user = make_user()
    entry = _entry(
        entry_id=8,
        meta={
            "usage": {
                "llm": [
                    {
                        "model": "test/llm",
                        "input_tokens": 10,
                        "output_tokens": 5,
                        "units": 1,
                        "estimated": True,
                    }
                ],
                "flat": [],
            }
        },
    )
    db = BillingDB(entries=[entry])

    page = await billing_endpoints.get_billing_ledger(
        limit=10, before_id=None, user=user, db=db
    )

    assert page.entries[0].summary == "1 model call, estimated"


async def test_an_adjustment_summary_uses_the_reason_but_not_internal_fields():
    user = make_user()
    entry = _entry(
        entry_id=9,
        kind="adjustment",
        amount=500,
        balance_after=1500,
        meta={"reason": "goodwill", "granted_by": "3c1c1d8e-0000-0000-0000-000000000000"},
    )
    db = BillingDB(entries=[entry])

    page = await billing_endpoints.get_billing_ledger(
        limit=10, before_id=None, user=user, db=db
    )

    summary = page.entries[0].summary
    assert summary == "goodwill"
    assert "3c1c1d8e" not in summary


def test_ledger_json_exposes_payment_reference_only_for_purchases_and_reversals():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.v1.dependencies import enforce_billing_rate_limit
    from db import get_db

    user = make_user()
    entries = [
        _entry(
            entry_id=11,
            kind="purchase",
            amount=10_000,
            balance_after=10_000,
            ref="pay_test_purchase",
            meta={"reason": "Starter purchase", "order_id": "internal-order-id"},
        ),
        _entry(
            entry_id=10,
            kind="reversal",
            amount=-10_000,
            balance_after=0,
            ref="rfnd_test_refund",
            meta={"reason": "Refund adjustment", "order_id": "internal-order-id"},
        ),
        _entry(
            entry_id=9,
            kind="usage",
            ref="run:secret-usage-ref",
            meta={"usage": {"llm": []}},
        ),
        _entry(
            entry_id=8,
            kind="grant",
            amount=1_000,
            balance_after=1_000,
            ref="grant:secret-grant-ref",
            meta={"reason": "Welcome"},
        ),
        _entry(
            entry_id=7,
            kind="refund",
            amount=100,
            balance_after=100,
            ref="refund:secret-refund-ref",
        ),
        _entry(
            entry_id=6,
            kind="adjustment",
            amount=50,
            balance_after=150,
            ref="adjustment:secret-adjustment-ref",
            meta={"reason": "goodwill"},
        ),
    ]

    db = BillingDB(entries=entries)
    app = FastAPI()
    app.include_router(billing_endpoints.router, prefix="/billing")
    app.dependency_overrides[enforce_billing_rate_limit] = lambda: user

    async def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)

    response = client.get("/billing/ledger")

    assert response.status_code == 200
    body = response.json()
    assert body["next_before_id"] is None
    by_id = {entry["id"]: entry for entry in body["entries"]}

    assert by_id[11]["reference"] == "pay_test_purchase"
    assert by_id[10]["reference"] == "rfnd_test_refund"

    for entry_id in (9, 8, 7, 6):
        assert "reference" not in by_id[entry_id]
        assert by_id[entry_id].get("reference") is None

    for entry in body["entries"]:
        assert "meta" not in entry
    assert "internal-order-id" not in response.text
    assert "secret-usage-ref" not in response.text
    assert "secret-grant-ref" not in response.text
    assert "secret-refund-ref" not in response.text
    assert "secret-adjustment-ref" not in response.text


async def test_the_billing_rate_limit_is_per_user(monkeypatch):
    user = make_user()
    checks: list[tuple] = []

    async def fake_check(user_id, limit, namespace):
        checks.append((user_id, limit, namespace))

    monkeypatch.setattr(
        "api.v1.dependencies._auth.check_user_rate_limit", fake_check
    )
    from api.v1.dependencies._auth import enforce_billing_rate_limit as dependency

    returned = await dependency(user)

    assert returned is user
    assert checks == [(user.id, "60/minute", "billing")]
