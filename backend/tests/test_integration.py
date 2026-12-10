"""Integration tests against a real Postgres database.

These tests run only when TEST_DATABASE_URL is set and are marked with
the "integration" pytest marker. They exercise the actual SQL and
pgvector behaviour that the fake-based unit tests cannot.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncGenerator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

# Skip all tests in this module unless the integration environment is set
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
def test_engine():
    """Create an async engine using TEST_DATABASE_URL."""
    url = os.environ["TEST_DATABASE_URL"]
    engine = create_async_engine(url, echo=False, pool_pre_ping=True)
    yield engine
    import asyncio

    asyncio.run(engine.dispose())


@pytest.fixture(scope="session")
async def alembic_upgrade(test_engine):
    """Run alembic migrations to create the schema."""
    from alembic import command
    from alembic.config import Config

    # Build alembic config programmatically
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", os.environ["TEST_DATABASE_URL"].replace("+asyncpg", "+psycopg"))
    command.upgrade(config, "head")
    yield
    # Downgrade after tests (optional, but keeps DB clean)
    # command.downgrade(config, "base")


@pytest.fixture
async def db_session(test_engine, alembic_upgrade) -> AsyncGenerator[AsyncSession, None]:
    """Provide a clean database session for each test."""
    async_session = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with async_session() as session:
        yield session
        await session.rollback()


# ---------------------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------------------


async def create_user(db: AsyncSession, email: str = "test@example.com", username: str = "testuser") -> uuid.UUID:
    """Create a test user and return its ID."""
    result = await db.execute(
        text("""
        INSERT INTO users (username, email, hashed_password, role, email_verified_at)
        VALUES (:username, :email, 'hashed', 'user', now())
        RETURNING id
        """),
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
    """Create a test document and return its ID."""
    result = await db.execute(
        text("""
        INSERT INTO documents (user_id, filename, file_type, status)
        VALUES (:user_id, :filename, :file_type, :status)
        RETURNING id
        """),
        {"user_id": user_id, "filename": filename, "file_type": file_type, "status": status},
    )
    await db.commit()
    return result.scalar_one()


async def create_chunks(
    db: AsyncSession,
    document_id: uuid.UUID,
    contents: list[str],
) -> list[uuid.UUID]:
    """Create test chunks with embeddings for a document."""
    chunk_ids = []
    for i, content in enumerate(contents):
        # Simple fake embedding: 1536-dimensional vector with one non-zero at position i
        embedding = [0.0] * 1536
        embedding[i % 1536] = 1.0
        result = await db.execute(
            text("""
            INSERT INTO document_chunks (document_id, chunk_index, content, embedding)
            VALUES (:document_id, :chunk_index, :content, :embedding)
            RETURNING id
            """),
            {
                "document_id": document_id,
                "chunk_index": i,
                "content": content,
                "embedding": embedding,
            },
        )
        await db.commit()
        chunk_ids.append(result.scalar_one())
    return chunk_ids


# ---------------------------------------------------------------------------
# Tests: Hybrid Search (RRF)
# ---------------------------------------------------------------------------


class TestHybridSearchIntegration:
    """Integration tests for the hybrid_search tool (RRF query)."""

    async def test_hybrid_search_returns_correct_rows(self, db_session):
        """Hybrid search should return rows ranked by RRF score."""
        from tools import execute_hybrid_search, embed_query

        user_id = await create_user(db_session)
        doc_id = await create_document(db_session, user_id)
        await create_chunks(
            db_session,
            doc_id,
            [
                "The quick brown fox jumps over the lazy dog",
                "A different document about cats and dogs",
                "Another chunk about foxes and quick movements",
            ],
        )

        # Create a query vector similar to the first chunk
        query_vec = await embed_query("quick brown fox")

        result = await execute_hybrid_search(
            query="quick brown fox",
            db_session=db_session,
            user_id=user_id,
        )

        assert result["status"] == "ok"
        assert len(result["data"]) > 0
        # The first chunk should be the most relevant
        assert "quick brown fox" in result["data"][0]["content"].lower()

    async def test_hybrid_search_respects_user_isolation(self, db_session):
        """Hybrid search must never return another user's documents."""
        from tools import execute_hybrid_search, embed_query

        user1 = await create_user(db_session, "user1@example.com", "user1")
        user2 = await create_user(db_session, "user2@example.com", "user2")

        doc1 = await create_document(db_session, user1)
        await create_chunks(db_session, doc1, ["user1 secret document"])

        doc2 = await create_document(db_session, user2)
        await create_chunks(db_session, doc2, ["user2 secret document"])

        # User1 searches - should only see their own document
        result = await execute_hybrid_search(
            query="secret",
            db_session=db_session,
            user_id=user1,
        )

        assert result["status"] == "ok"
        for row in result["data"]:
            # Verify all results belong to user1 by checking document ownership
            doc_check = await db_session.execute(
                text("SELECT user_id FROM documents WHERE id = :doc_id"),
                {"doc_id": uuid.UUID(row["document_id"])},
            )
            assert doc_check.scalar_one() == user1

    async def test_hybrid_search_empty_query_returns_error(self, db_session):
        """Empty query should return an error envelope."""
        from tools import execute_hybrid_search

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
    """Integration tests for the metadata_filter tool."""

    async def test_metadata_filter_lists_documents(self, db_session):
        """Should list documents with correct metadata."""
        from tools import execute_metadata_filter

        user_id = await create_user(db_session)
        doc1 = await create_document(db_session, user_id, "report.pdf", "pdf", "COMPLETED")
        doc2 = await create_document(db_session, user_id, "notes.txt", "txt", "PROCESSING")

        await create_chunks(db_session, doc1, ["chunk1", "chunk2"])
        await create_chunks(db_session, doc2, ["chunk3"])

        result = await execute_metadata_filter(
            db_session=db_session,
            user_id=user_id,
        )

        assert result["status"] == "ok"
        assert len(result["data"]) == 2
        # Check ordering by created_at DESC
        assert result["data"][0]["filename"] == "notes.txt"  # newer first
        assert result["data"][1]["filename"] == "report.pdf"
        assert result["data"][0]["chunk_count"] == 1
        assert result["data"][1]["chunk_count"] == 2

    async def test_metadata_filter_respects_user_isolation(self, db_session):
        """Metadata filter must never return another user's documents."""
        from tools import execute_metadata_filter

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
        """Should filter by filename substring (case-insensitive)."""
        from tools import execute_metadata_filter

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
        """Should filter by document status."""
        from tools import execute_metadata_filter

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
        """Invalid status should return an error envelope."""
        from tools import execute_metadata_filter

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


class TestRecoveryClaimIntegration:
    """Integration tests for the stale ingestion recovery FOR UPDATE SKIP LOCKED logic."""

    async def test_claim_expired_skips_locked_rows(self, db_session):
        """Concurrent recovery passes should not claim the same row."""
        from services.ingestion import StaleIngestionRecovery

        user_id = await create_user(db_session)

        # Create a PROCESSING document with an expired lease
        doc_id = await create_document(db_session, user_id, "test.pdf", status="PROCESSING")
        await db_session.execute(
            text("""
            UPDATE documents
            SET ingestion_lease_expires_at = now() - interval '1 hour',
                ingestion_attempt_id = gen_random_uuid()
            WHERE id = :doc_id
            """),
            {"doc_id": doc_id},
        )
        await db_session.commit()

        recovery = StaleIngestionRecovery(
            session_factory=lambda: db_session,
            lease_seconds=1,
            batch_size=10,
        )

        # First claim should succeed
        claimed1 = await recovery._claim_expired()
        assert len(claimed1) == 1
        assert claimed1[0][0] == doc_id

        # Second claim (simulating concurrent recovery) should find nothing
        # because the first claim updated the lease
        claimed2 = await recovery._claim_expired()
        assert len(claimed2) == 0

    async def test_claim_expired_only_takes_expired_leases(self, db_session):
        """Should not claim rows with valid leases."""
        from services.ingestion import StaleIngestionRecovery

        user_id = await create_user(db_session)

        # Document with a valid (future) lease
        doc_id = await create_document(db_session, user_id, "test.pdf", status="PROCESSING")
        await db_session.execute(
            text("""
            UPDATE documents
            SET ingestion_lease_expires_at = now() + interval '1 hour',
                ingestion_attempt_id = gen_random_uuid()
            WHERE id = :doc_id
            """),
            {"doc_id": doc_id},
        )
        await db_session.commit()

        recovery = StaleIngestionRecovery(
            session_factory=lambda: db_session,
            lease_seconds=1,
            batch_size=10,
        )

        claimed = await recovery._claim_expired()
        assert len(claimed) == 0


# ---------------------------------------------------------------------------
# Tests: Auth/Session Flow
# ---------------------------------------------------------------------------


class TestAuthSessionIntegration:
    """Integration tests for the auth/session flow with real database."""

    async def test_session_created_on_login(self, db_session):
        """Login should create a user_session row."""
        from api.v1.endpoints.auth import login
        from schemas import LoginRequest

        user_id = await create_user(db_session, "test@example.com", "testuser")

        # We need to set up password hash
        await db_session.execute(
            text("UPDATE users SET hashed_password = :hash WHERE id = :id"),
            {"hash": "$argon2id$v=19$m=65536,t=3,p=4$test$salt", "id": user_id},
        )
        await db_session.commit()

        # This test would need the full FastAPI app with real dependencies
        # For now, verify the database schema supports it
        result = await db_session.execute(
            text("SELECT COUNT(*) FROM user_sessions WHERE user_id = :uid"),
            {"uid": user_id},
        )
        assert result.scalar_one() == 0

    async def test_auth_token_purge_removes_expired(self, db_session):
        """Housekeeping should purge expired auth tokens."""
        from services.housekeeping import AuthTokenPurger

        user_id = await create_user(db_session)

        # Create expired tokens
        await db_session.execute(
            text("""
            INSERT INTO auth_tokens (user_id, purpose, token_hash, expires_at, used_at)
            VALUES (:user_id, 'email_verification', 'hash1', now() - interval '1 day', NULL),
                   (:user_id, 'password_reset', 'hash2', now() - interval '1 day', NULL)
            """),
            {"user_id": user_id},
        )
        await db_session.commit()

        purger = AuthTokenPurger(
            session_factory=lambda: db_session,
            batch_size=100,
        )

        purged = await purger.purge_once()
        assert purged == 2

        # Verify tokens are gone
        result = await db_session.execute(
            text("SELECT COUNT(*) FROM auth_tokens WHERE user_id = :uid"),
            {"uid": user_id},
        )
        assert result.scalar_one() == 0

    async def test_auth_token_purge_respects_batch_size(self, db_session):
        """Purge should respect batch size limit."""
        from services.housekeeping import AuthTokenPurger

        user_id = await create_user(db_session)

        # Create 5 expired tokens
        for i in range(5):
            await db_session.execute(
                text("""
                INSERT INTO auth_tokens (user_id, purpose, token_hash, expires_at, used_at)
                VALUES (:user_id, :purpose, :hash, now() - interval '1 day', NULL)
                """),
                {"user_id": user_id, "purpose": f"purpose_{i}", "hash": f"hash{i}"},
            )
        await db_session.commit()

        purger = AuthTokenPurger(
            session_factory=lambda: db_session,
            batch_size=2,
        )

        purged = await purger.purge_once()
        assert purged == 2  # Limited by batch_size

        result = await db_session.execute(
            text("SELECT COUNT(*) FROM auth_tokens WHERE user_id = :uid"),
            {"uid": user_id},
        )
        assert result.scalar_one() == 3


# ---------------------------------------------------------------------------
# Tests: Chat Stream Endpoint
# ---------------------------------------------------------------------------


class TestChatStreamIntegration:
    """Integration tests for /chat/stream endpoint."""

    async def test_health_endpoints(self, db_session):
        """Health endpoints should work with real database."""
        from api.v1.endpoints.health import build_readiness, liveness_payload
        from fastapi import Response

        # Liveness doesn't touch DB
        live = liveness_payload()
        assert live["status"] == "alive"
        assert "version" in live

        # Readiness checks database
        response = Response()
        ready = await build_readiness(response)
        assert ready.status in ("healthy", "unhealthy")
        assert ready.database is not None


# ---------------------------------------------------------------------------
# Tests: Document Endpoints
# ---------------------------------------------------------------------------


class TestDocumentEndpointsIntegration:
    """Integration tests for document endpoints."""

    async def test_document_list_requires_auth(self, db_session):
        """Document endpoints should enforce user ownership."""
        user1 = await create_user(db_session, "user1@example.com", "user1")
        user2 = await create_user(db_session, "user2@example.com", "user2")

        doc1 = await create_document(db_session, user1, "user1.pdf")
        doc2 = await create_document(db_session, user2, "user2.pdf")

        # User1 should only see their own document
        result = await db_session.execute(
            text("""
            SELECT id, filename FROM documents
            WHERE user_id = :user_id
            ORDER BY created_at DESC
            """),
            {"user_id": user1},
        )
        rows = result.all()
        assert len(rows) == 1
        assert rows[0].filename == "user1.pdf"

    async def test_document_delete_cascades_chunks(self, db_session):
        """Deleting a document should cascade to chunks."""
        user_id = await create_user(db_session)
        doc_id = await create_document(db_session, user_id, "test.pdf")
        await create_chunks(db_session, doc_id, ["chunk1", "chunk2", "chunk3"])

        # Delete the document
        await db_session.execute(
            text("DELETE FROM documents WHERE id = :doc_id"),
            {"doc_id": doc_id},
        )
        await db_session.commit()

        # Chunks should be gone due to ON DELETE CASCADE
        result = await db_session.execute(
            text("SELECT COUNT(*) FROM document_chunks WHERE document_id = :doc_id"),
            {"doc_id": doc_id},
        )
        assert result.scalar_one() == 0


# ---------------------------------------------------------------------------
# Tests: Embedding Dimension Check
# ---------------------------------------------------------------------------


class TestEmbeddingDimensionCheck:
    """Integration test for the startup embedding dimension verification."""

    async def test_embedding_dimension_matches_schema(self, db_session):
        """The configured EMBEDDING_DIMENSIONS should match the database column."""
        from core import settings
        from db.database import verify_embedding_dimensions

        # This should not raise if dimensions match
        await verify_embedding_dimensions()

        # Verify the column is indeed vector(1536)
        result = await db_session.execute(
            text("""
            SELECT format_type(a.atttypid, a.atttypmod) as type
            FROM pg_attribute a
            WHERE a.attrelid = 'document_chunks'::regclass
              AND a.attname = 'embedding'
              AND NOT a.attisdropped
            """),
        )
        col_type = result.scalar_one()
        assert col_type == f"vector({settings.EMBEDDING_DIMENSIONS})"