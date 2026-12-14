"""Document ingestion is metered in credits like chat usage.

Uploads are gated on a minimum balance, ingestion checks the estimated
embedding cost after chunking and before any Cohere call, and a successful
ingestion settles exactly once under ``ingest:{document}:{attempt}``.
Deleting a document never refunds.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import BackgroundTasks, HTTPException

from api.v1.endpoints.billing import _ledger_summary
from api.v1.endpoints.documents import upload_document
from core import settings
from services.ingestion import IngestionLimiter, ProcessFile
from services.pricing import embedding_cost_units
from tests.support import FakeDB, make_user
from tests.test_ingestion import SessionController, _chunk, _document, _vectors
from tests.test_upload import ChunkedUpload, _files, _upload_dir


@pytest.fixture(autouse=True)
def embedding_price(monkeypatch):
    # $10 per million tokens: one "hello world" chunk (11 chars, 2.75
    # estimated tokens) therefore costs ceil(27.5) = 28 units at MARKUP=1.
    monkeypatch.setattr(
        settings, "EMBEDDING_PRICE_PER_MTOK_USD", Decimal("10"), raising=False
    )
    monkeypatch.setattr(settings, "MARKUP", Decimal("1"))
    monkeypatch.setattr(settings, "CREDIT_UNITS_PER_USD", 1_000_000)


def test_embedding_cost_uses_decimal_tokens_and_rounds_up():
    estimated_tokens, units = embedding_cost_units(["hello world"])
    assert estimated_tokens == 3  # ceil(11 / 4)
    assert units == 28


async def test_zero_balance_upload_is_402_before_any_file_is_written(
    tmp_path, monkeypatch
):
    _upload_dir(monkeypatch, tmp_path)
    db = FakeDB()
    db.credit_balance = 0
    user = make_user()

    with pytest.raises(HTTPException) as excinfo:
        await upload_document(
            background_tasks=BackgroundTasks(),
            file=ChunkedUpload([b"a" * 4], filename="report.txt"),
            current_user=user,
            db=db,
        )

    assert excinfo.value.status_code == 402
    assert _files(tmp_path) == []
    assert db.added == []


def _processor(controller, *, embedder):
    return ProcessFile(
        chunker=lambda path: [_chunk()],
        embedder=embedder,
        session_factory=controller.factory,
        limiter=IngestionLimiter(2),
    )


async def test_insufficient_balance_fails_before_any_embedding_call(
    tmp_path, monkeypatch
):
    doc = _document()
    doc.user_id = uuid.uuid4()
    controller = SessionController(doc)
    controller.credit_balance = 1  # the chunk costs 28 units
    attempt = uuid.uuid4()
    doc.ingestion_attempt_id = attempt
    embedded: list[str] = []

    async def embedder(texts):
        embedded.append("called")
        return _vectors(len(texts))

    upload = tmp_path / "doc.txt"
    upload.write_text("source text", encoding="utf-8")

    result = await _processor(controller, embedder=embedder).upload_file(
        str(upload), document_id=uuid.uuid4(), attempt_id=attempt
    )

    assert result.startswith("FAILED")
    assert doc.status == "FAILED"
    assert doc.error_message == "Not enough credits to index this document"
    assert embedded == []
    assert controller.ledger == []


async def test_successful_ingestion_writes_exactly_one_usage_row(
    tmp_path, monkeypatch
):
    doc = _document()
    doc.user_id = uuid.uuid4()
    controller = SessionController(doc)
    document_id = uuid.uuid4()
    attempt = uuid.uuid4()
    doc.ingestion_attempt_id = attempt

    async def embedder(texts):
        return _vectors(len(texts))

    upload = tmp_path / "doc.txt"
    upload.write_text("source text", encoding="utf-8")

    result = await _processor(controller, embedder=embedder).upload_file(
        str(upload), document_id=document_id, attempt_id=attempt
    )

    assert result.startswith("SUCCESS")
    assert len(controller.ledger) == 1
    entry = controller.ledger[0]
    assert entry.kind == "usage"
    assert entry.amount == -28
    assert entry.ref == f"ingest:{document_id}:{attempt}"
    assert entry.meta_ == {"ingest": {"chunks": 1, "estimated_tokens": 3}}


async def test_a_retried_attempt_does_not_double_charge(tmp_path, monkeypatch):
    doc = _document()
    doc.user_id = uuid.uuid4()
    controller = SessionController(doc)
    document_id = uuid.uuid4()
    attempt = uuid.uuid4()
    doc.ingestion_attempt_id = attempt

    async def embedder(texts):
        return _vectors(len(texts))

    processor = _processor(controller, embedder=embedder)
    upload = tmp_path / "doc.txt"
    upload.write_text("source text", encoding="utf-8")

    first = await processor.upload_file(
        str(upload), document_id=document_id, attempt_id=attempt
    )
    assert first.startswith("SUCCESS")

    # The same attempt runs again (e.g. recovered after a crash that left the
    # row PROCESSING): embedding spend repeats, the charge must not.
    doc.status = "PROCESSING"
    doc.ingestion_attempt_id = attempt  # completion cleared the fence
    upload.write_text("source text", encoding="utf-8")
    second = await processor.upload_file(
        str(upload), document_id=document_id, attempt_id=attempt
    )

    assert second.startswith("SUCCESS")
    assert len(controller.ledger) == 1


async def test_failed_embedding_charges_nothing(tmp_path, monkeypatch):
    doc = _document()
    doc.user_id = uuid.uuid4()
    attempt = uuid.uuid4()
    doc.ingestion_attempt_id = attempt
    controller = SessionController(doc)

    async def embedder(texts):
        raise RuntimeError("cohere exploded")

    upload = tmp_path / "doc.txt"
    upload.write_text("source text", encoding="utf-8")

    result = await _processor(controller, embedder=embedder).upload_file(
        str(upload), document_id=uuid.uuid4(), attempt_id=attempt
    )

    assert result.startswith("FAILED")
    assert controller.ledger == []


def test_billing_summary_describes_ingestion_usage():
    entry = SimpleNamespace(
        kind="usage", meta_={"ingest": {"chunks": 7, "estimated_tokens": 100}}
    )
    assert _ledger_summary(entry) == "Document indexing, 7 chunks"
