"""Argument validation in the credits service, without a database."""

from __future__ import annotations

import uuid

import pytest

from services.credits import credits_as_text, grant, reverse_purchase, settle_usage


class NoDatabase:
    async def execute(self, *_args, **_kwargs):  # pragma: no cover
        raise AssertionError("database must not be touched")

    async def commit(self) -> None:  # pragma: no cover
        raise AssertionError("database must not be touched")


async def test_grant_rejects_the_usage_kind():
    with pytest.raises(ValueError, match="grant kind"):
        await grant(NoDatabase(), uuid.uuid4(), 10, "usage", "bad")


async def test_grant_rejects_negative_units():
    with pytest.raises(ValueError, match="cannot be negative"):
        await grant(NoDatabase(), uuid.uuid4(), -1, "grant", "bad")


async def test_settle_rejects_negative_units():
    with pytest.raises(ValueError, match="cannot be negative"):
        await settle_usage(NoDatabase(), uuid.uuid4(), -1, "bad")


async def test_grant_rejects_the_reversal_kind():
    with pytest.raises(ValueError, match="grant kind"):
        await grant(NoDatabase(), uuid.uuid4(), 10, "reversal", "bad")


@pytest.mark.parametrize("units", [-1, 1.5, True, "10"])
async def test_reverse_purchase_rejects_invalid_units(units):
    with pytest.raises(ValueError, match="cannot be negative"):
        await reverse_purchase(NoDatabase(), uuid.uuid4(), units, "rfnd_1")


@pytest.mark.parametrize("ref", ["", "   "])
async def test_reverse_purchase_rejects_empty_ref(ref):
    with pytest.raises(ValueError, match="ref cannot be empty"):
        await reverse_purchase(NoDatabase(), uuid.uuid4(), 10, ref)


async def test_a_zero_settle_returns_zero_without_touching_the_database():
    assert await settle_usage(NoDatabase(), uuid.uuid4(), 0, "free") == 0


def test_units_are_formatted_as_credits_without_float_rounding():
    # One credit is 10_000 units: one cent at the default scale.
    assert credits_as_text(0) == "0"
    assert credits_as_text(1) == "0.0001"
    assert credits_as_text(1500) == "0.15"
    assert credits_as_text(5000) == "0.5"
    assert credits_as_text(12_345) == "1.2345"
    assert credits_as_text(15_000) == "1.5"
    assert credits_as_text(1_000_000) == "100"
