"""Integration tests against a real Postgres database.

These tests run only when TEST_DATABASE_URL is set and are marked with the
"integration" pytest marker. They exercise the actual SQL, pgvector and
transaction behaviour that the fake-based unit tests cannot.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncGenerator
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from core import settings

BACKEND_DIR = Path(__file__).resolve().parents[1]

# Skip all tests in this module unless the integration environment is set.
pytestmark = [
    pytest.mark.skipif(
        not os.environ.get("TEST_DATABASE_URL"),
        reason="TEST_DATABASE_URL not set; set it to run integration tests against a real Postgres/pgvector database",
    ),
    pytest.mark.integration,
]


# ---------------------------------------------------------------------------
# Database fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session")
def database_url() -> str:
    return os.environ["TEST_DATABASE_URL"]


@pytest.fixture(scope="session")
async def test_engine(database_url: str):
    """One engine, one event loop, no pooled connections across loops."""
    engine = create_async_engine(database_url, echo=False, poolclass=NullPool)
    yield engine
    await engine.dispose()


@pytest.fixture(scope="session")
async def alembic_upgrade(database_url: str) -> AsyncGenerator[None, None]:
    """Apply the real migrations once, exactly as deployment does."""
    from alembic import command
    from alembic.config import Config

    config = Config(str(BACKEND_DIR / "alembic.ini"))
    sync_url = make_url(database_url).set(drivername="postgresql+psycopg")
    config.set_main_option("sqlalchemy.url", sync_url.render_as_string(hide_password=False))

    await asyncio.to_thread(command.upgrade, config, "head")
    yield


@pytest.fixture(scope="session")
def session_factory(test_engine, alembic_upgrade) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)


@pytest.fixture(autouse=True)
async def clean_database(test_engine, alembic_upgrade) -> AsyncGenerator[None, None]:
    """Give every test the same empty tables; never truncate alembic_version."""
    async with test_engine.begin() as connection:
        await connection.execute(
            text(
                "TRUNCATE TABLE chat_messages, chat_sessions, document_chunks, "
                "documents, auth_tokens, user_sessions, users "
                "RESTART IDENTITY CASCADE"
            )
        )
    yield


@pytest.fixture
async def db_session(clean_database, session_factory) -> AsyncGenerator[AsyncSession, None]:
    async with session_factory() as session:
        yield session
        await session.rollback()


# ---------------------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------------------


def _vector(*values: float) -> list[float]:
    """Pad known coordinates with zeros to the configured embedding width."""
    if len(values) > settings.EMBEDDING_DIMENSIONS:
        raise ValueError("embedding has more values than EMBEDDING_DIMENSIONS")
    return list(values) + [0.0] * (settings.EMBEDDING_DIMENSIONS - len(values))


def _vector_literal(embedding: list[float]) -> str:
    if len(embedding) != settings.EMBEDDING_DIMENSIONS:
        raise ValueError("embedding width must match EMBEDDING_DIMENSIONS")
    return "[" + ",".join(repr(float(value)) for value in embedding) + "]"


async def create_user(
    db: AsyncSession,
    email: str = "test@example.com",
    username: str = "testuser",
) -> uuid.UUID:
    result = await db.execute(
        text(
            """
            INSERT INTO users (username, email, hashed_password, role, email_verified_at)
            VALUES (:username, :email, 'hashed', 'user', now())
            RETURNING id
            """
        ),
        {"username": username, "email": email},
    )
    await db.commit()
    return result.scalar_one()


async def create_document(
    db: AsyncSession,
    user_id: uuid.UUID,
    filename: str = "test.pdf",
    file_type: str = "pdf",
    status: str = "COMPLETED",
) -> uuid.UUID:
    result = await db.execute(
        text(
            """
            INSERT INTO documents (user_id, filename, file_type, status)
            VALUES (:user_id, :filename, :file_type, :status)
            RETURNING id
            """
        ),
        {"user_id": user_id, "filename": filename, "file_type": file_type, "status": status},
    )
    await db.commit()
    return result.scalar_one()


async def create_chunks(
    db: AsyncSession,
    document_id: uuid.UUID,
    contents: list[str],
    embeddings: list[list[float]] | None = None,
) -> list[uuid.UUID]:
    """Insert chunks through the same pgvector cast the application uses."""
    if embeddings is not None and len(embeddings) != len(contents):
        raise ValueError("one embedding is required per content item")

    chunk_ids: list[uuid.UUID] = []
    for index, content in enumerate(contents):
        embedding = (
            embeddings[index]
            if embeddings is not None
            else _vector(*[1.0 if position == index % 3 else 0.0 for position in range(3)])
        )
        result = await db.execute(
            text(
                """
                INSERT INTO document_chunks (document_id, chunk_index, content, embedding)
                VALUES (:document_id, :chunk_index, :content, CAST(:embedding AS vector))
                RETURNING id
                """
            ),
            {
                "document_id": document_id,
                "chunk_index": index,
                "content": content,
                "embedding": _vector_literal(embedding),
            },
        )
        chunk_ids.append(result.scalar_one())

    await db.commit()
    return chunk_ids


def _no_network_embedding(vector: list[float]):
    async def embed(_query: str) -> list[float]:
        return vector

    return embed


# ---------------------------------------------------------------------------
# Tests: Hybrid Search (RRF)
# ---------------------------------------------------------------------------


class TestHybridSearchIntegration:
    async def test_hybrid_search_returns_expected_chunk_ordering(self, db_session, monkeypatch):
        from tools.hybrid_search import execute_hybrid_search

        user_id = await create_user(db_session)
        document_id = await create_document(db_session, user_id)
        await create_chunks(
            db_session,
            document_id,
            [
                "quick brown fox jumps over the lazy dog",
                "a slow green turtle walks through the garden",
                "unrelated notes about cats",
            ],
            embeddings=[
                _vector(1.0),
                _vector(0.8, 0.6),
                _vector(0.0, 1.0),
            ],
        )

        # The query vector is exactly the first chunk's embedding: vector ranks
        # are 1, 2, 3, and only the first chunk matches every full-text term.
        monkeypatch.setattr(
            "tools.hybrid_search.embed_query",
            _no_network_embedding(_vector(1.0)),
        )

        result = await execute_hybrid_search(
            query="quick brown fox",
            db_session=db_session,
            user_id=user_id,
        )

        assert result["status"] == "ok"
        assert [row["chunk_index"] for row in result["data"]] == [0, 1, 2]
        assert result["data"][0]["content"].startswith("quick brown fox")
        assert result["data"][0]["relevance_score"] > result["data"][1]["relevance_score"]

    async def test_hybrid_search_respects_user_isolation(self, db_session, monkeypatch):
        from tools.hybrid_search import execute_hybrid_search

        user1 = await create_user(db_session, "user1@example.com", "user1")
        user2 = await create_user(db_session, "user2@example.com", "user2")

        doc1 = await create_document(db_session, user1)
        await create_chunks(db_session, doc1, ["user1 secret document"])

        doc2 = await create_document(db_session, user2)
        await create_chunks(db_session, doc2, ["user2 secret document"])

        monkeypatch.setattr(
            "tools.hybrid_search.embed_query",
            _no_network_embedding(_vector(1.0)),
        )

        result = await execute_hybrid_search(
            query="secret",
            db_session=db_session,
            user_id=user1,
        )

        assert result["status"] == "ok"
        assert result["data"]
        assert {row["document_id"] for row in result["data"]} == {str(doc1)}
        assert all("user2" not in row["content"] for row in result["data"])

    async def test_hybrid_search_empty_query_returns_error(self, db_session):
        from tools.hybrid_search import execute_hybrid_search

        user_id = await create_user(db_session)

        result = await execute_hybrid_search(
            query="",
            db_session=db_session,
            user_id=user_id,
        )

        assert result["status"] == "error"
        assert "empty" in result["message"].lower()


# ---------------------------------------------------------------------------
# Tests: Metadata Filter
# ---------------------------------------------------------------------------


class TestMetadataFilterIntegration:
    async def test_metadata_filter_lists_documents_and_chunk_counts(self, db_session):
        from tools.metadata_filter import execute_metadata_filter

        user_id = await create_user(db_session)
        doc1 = await create_document(db_session, user_id, "report.pdf", "pdf", "COMPLETED")
        doc2 = await create_document(db_session, user_id, "notes.txt", "txt", "PROCESSING")

        # now() is transaction start time; set explicit distinct values so the
        # created_at DESC ordering assertion is deterministic.
        await db_session.execute(
            text(
                "UPDATE documents SET created_at = CASE id "
                "WHEN :doc1 THEN now() - interval '1 minute' ELSE now() END "
                "WHERE id IN (:doc1, :doc2)"
            ),
            {"doc1": doc1, "doc2": doc2},
        )
        await db_session.commit()

        await create_chunks(db_session, doc1, ["chunk1", "chunk2"])
        await create_chunks(db_session, doc2, ["chunk3"])

        result = await execute_metadata_filter(
            db_session=db_session,
            user_id=user_id,
        )

        assert result["status"] == "ok"
        assert [row["filename"] for row in result["data"]] == ["notes.txt", "report.pdf"]
        assert [row["chunk_count"] for row in result["data"]] == [1, 2]

    async def test_metadata_filter_respects_user_isolation(self, db_session):
        from tools.metadata_filter import execute_metadata_filter

        user1 = await create_user(db_session, "user1@example.com", "user1")
        user2 = await create_user(db_session, "user2@example.com", "user2")

        await create_document(db_session, user1, "user1.pdf")
        await create_document(db_session, user2, "user2.pdf")

        result = await execute_metadata_filter(
            db_session=db_session,
            user_id=user1,
        )

        assert result["status"] == "ok"
        assert len(result["data"]) == 1
        assert result["data"][0]["filename"] == "user1.pdf"

    async def test_metadata_filter_with_filename_filter(self, db_session):
        from tools.metadata_filter import execute_metadata_filter

        user_id = await create_user(db_session)
        await create_document(db_session, user_id, "annual_report.pdf")
        await create_document(db_session, user_id, "quarterly_summary.pdf")
        await create_document(db_session, user_id, "budget.txt")

        result = await execute_metadata_filter(
            db_session=db_session,
            user_id=user_id,
            filename_contains="report",
        )

        assert result["status"] == "ok"
        assert len(result["data"]) == 1
        assert result["data"][0]["filename"] == "annual_report.pdf"

    async def test_metadata_filter_with_status_filter(self, db_session):
        from tools.metadata_filter import execute_metadata_filter

        user_id = await create_user(db_session)
        await create_document(db_session, user_id, "done.pdf", status="COMPLETED")
        await create_document(db_session, user_id, "pending.pdf", status="PROCESSING")
        await create_document(db_session, user_id, "failed.pdf", status="FAILED")

        result = await execute_metadata_filter(
            db_session=db_session,
            user_id=user_id,
            status="COMPLETED",
        )

        assert result["status"] == "ok"
        assert len(result["data"]) == 1
        assert result["data"][0]["status"] == "COMPLETED"

    async def test_metadata_filter_invalid_status_returns_error(self, db_session):
        from tools.metadata_filter import execute_metadata_filter

        user_id = await create_user(db_session)

        result = await execute_metadata_filter(
            db_session=db_session,
            user_id=user_id,
            status="INVALID",
        )

        assert result["status"] == "error"
        assert "valid" in result["message"].lower()


# ---------------------------------------------------------------------------
# Tests: FOR UPDATE SKIP LOCKED Recovery Claim
# ---------------------------------------------------------------------------


async def _expire_lease(db: AsyncSession, document_id: uuid.UUID) -> None:
    await db.execute(
        text(
            """
            UPDATE documents
            SET ingestion_lease_expires_at = now() - interval '1 hour',
                ingestion_attempt_id = gen_random_uuid()
            WHERE id = :doc_id
            """
        ),
        {"doc_id": document_id},
    )
    await db.commit()


class TestRecoveryClaimIntegration:
    async def test_claim_expired_only_takes_expired_leases(self, db_session, session_factory):
        from services.ingestion import StaleIngestionRecovery

        user_id = await create_user(db_session)
        expired_id = await create_document(db_session, user_id, "expired.pdf", status="PROCESSING")
        await _expire_lease(db_session, expired_id)
        valid_id = await create_document(db_session, user_id, "valid.pdf", status="PROCESSING")
        await db_session.execute(
            text(
                """
                UPDATE documents
                SET ingestion_lease_expires_at = now() + interval '1 hour',
                    ingestion_attempt_id = gen_random_uuid()
                WHERE id = :doc_id
                """
            ),
            {"doc_id": valid_id},
        )
        await db_session.commit()

        recovery = StaleIngestionRecovery(
            session_factory=session_factory,
            lease_seconds=1,
            batch_size=10,
        )

        claimed = await recovery._claim_expired()

        assert [row[0] for row in claimed] == [expired_id]

    async def test_claim_expired_skips_rows_locked_by_another_transaction(
        self, db_session, session_factory
    ):
        from services.ingestion import StaleIngestionRecovery

        user_id = await create_user(db_session)
        document_id = await create_document(
            db_session, user_id, "test.pdf", status="PROCESSING"
        )
        await _expire_lease(db_session, document_id)

        recovery = StaleIngestionRecovery(
            session_factory=session_factory,
            lease_seconds=1,
            batch_size=10,
        )

        async with session_factory() as holder:
            await holder.execute(
                text("SELECT id FROM documents WHERE id = :doc_id FOR UPDATE"),
                {"doc_id": document_id},
            )

            # A second recovery pass must skip the locked row rather than wait
            # for it or claim it twice.
            assert await recovery._claim_expired() == []
            await holder.rollback()

        claimed = await recovery._claim_expired()
        assert [row[0] for row in claimed] == [document_id]


# ---------------------------------------------------------------------------
# Tests: Auth/Session Flow
# ---------------------------------------------------------------------------


class TestAuthSessionIntegration:
    async def test_auth_token_purge_removes_expired(self, db_session, session_factory):
        from services.housekeeping import AuthTokenPurger

        user_id = await create_user(db_session)
        await db_session.execute(
            text(
                """
                INSERT INTO auth_tokens (user_id, purpose, token_hash, expires_at, used_at)
                VALUES (:user_id, 'email_verification', 'hash1', now() - interval '1 day', NULL),
                       (:user_id, 'password_reset', 'hash2', now() - interval '1 day', NULL)
                """
            ),
            {"user_id": user_id},
        )
        await db_session.commit()

        purger = AuthTokenPurger(session_factory=session_factory, batch_size=100)
        assert await purger.run_once() == 2

        async with session_factory() as verification:
            remaining = (
                await verification.execute(
                    text("SELECT COUNT(*) FROM auth_tokens WHERE user_id = :uid"),
                    {"uid": user_id},
                )
            ).scalar_one()
        assert remaining == 0

    async def test_auth_token_purge_respects_batch_size(self, db_session, session_factory):
        from services.housekeeping import AuthTokenPurger

        user_id = await create_user(db_session)
        for index in range(5):
            await db_session.execute(
                text(
                    """
                    INSERT INTO auth_tokens (user_id, purpose, token_hash, expires_at, used_at)
                    VALUES (:user_id, :purpose, :hash, now() - interval '1 day', NULL)
                    """
                ),
                {"user_id": user_id, "purpose": f"purpose_{index}", "hash": f"hash{index}"},
            )
        await db_session.commit()

        purger = AuthTokenPurger(session_factory=session_factory, batch_size=2)
        assert await purger.run_once() == 2

        async with session_factory() as verification:
            remaining = (
                await verification.execute(
                    text("SELECT COUNT(*) FROM auth_tokens WHERE user_id = :uid"),
                    {"uid": user_id},
                )
            ).scalar_one()
        assert remaining == 3


# ---------------------------------------------------------------------------
# Tests: Health
# ---------------------------------------------------------------------------


class TestHealthIntegration:
    async def test_health_endpoints_use_the_test_database(self, db_session):
        from fastapi import Response

        from api.v1.endpoints.health import build_readiness, liveness_payload

        live = liveness_payload()
        assert live["status"] == "alive"
        assert "version" in live

        ready = await build_readiness(Response())
        assert ready.status in ("healthy", "unhealthy")
        assert ready.database is not None


# ---------------------------------------------------------------------------
# Tests: Document Endpoints
# ---------------------------------------------------------------------------


class TestDocumentEndpointsIntegration:
    async def test_document_list_requires_ownership(self, db_session):
        from api.v1.endpoints.documents import list_documents

        user1_id = await create_user(db_session, "user1@example.com", "user1")
        user2_id = await create_user(db_session, "user2@example.com", "user2")
        user1 = SimpleNamespace(id=user1_id)

        await create_document(db_session, user1_id, "user1.pdf")
        await create_document(db_session, user2_id, "user2.pdf")

        response = await list_documents(current_user=user1, db=db_session)

        assert response.total == 1
        assert [document.filename for document in response.documents] == ["user1.pdf"]

    async def test_document_delete_cannot_cross_users_and_cascades_chunks(self, db_session):
        from fastapi import HTTPException

        from api.v1.endpoints.documents import delete_document

        user1_id = await create_user(db_session, "user1@example.com", "user1")
        user2_id = await create_user(db_session, "user2@example.com", "user2")
        user1 = SimpleNamespace(id=user1_id)
        doc1 = await create_document(db_session, user1_id, "user1.pdf")
        doc2 = await create_document(db_session, user2_id, "user2.pdf")
        await create_chunks(db_session, doc1, ["chunk1", "chunk2"])

        with pytest.raises(HTTPException) as raised:
            await delete_document(doc2, current_user=user1, db=db_session)
        assert raised.value.status_code == 404

        remaining = (
            await db_session.execute(
                text("SELECT COUNT(*) FROM documents WHERE id = :doc_id"),
                {"doc_id": doc2},
            )
        ).scalar_one()
        assert remaining == 1

        await delete_document(doc1, current_user=user1, db=db_session)

        remaining_documents = (
            await db_session.execute(
                text("SELECT COUNT(*) FROM documents WHERE id = :doc_id"),
                {"doc_id": doc1},
            )
        ).scalar_one()
        remaining_chunks = (
            await db_session.execute(
                text("SELECT COUNT(*) FROM document_chunks WHERE document_id = :doc_id"),
                {"doc_id": doc1},
            )
        ).scalar_one()
        assert remaining_documents == 0
        assert remaining_chunks == 0


# ---------------------------------------------------------------------------
# Tests: Embedding Dimension Check
# ---------------------------------------------------------------------------


class TestEmbeddingDimensionCheck:
    async def test_embedding_dimension_matches_schema(self, db_session):
        from db.database import verify_embedding_dimensions

        await verify_embedding_dimensions()

        result = await db_session.execute(
            text(
                """
                SELECT format_type(a.atttypid, a.atttypmod) as type
                FROM pg_attribute a
                WHERE a.attrelid = 'document_chunks'::regclass
                  AND a.attname = 'embedding'
                  AND NOT a.attisdropped
                """
            ),
        )
        assert result.scalar_one() == f"vector({settings.EMBEDDING_DIMENSIONS})"
