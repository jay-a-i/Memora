import uuid
from datetime import UTC, datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    Column,
    Computed,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID

from core import settings
from db.models.base import Base


def _utcnow() -> datetime:
    return datetime.now(UTC)


class Document(Base):
    __tablename__ = "documents"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    filename = Column(String(255), nullable=False)
    file_type = Column(String(50), nullable=False)
    status = Column(
        String(50), nullable=False, default="PROCESSING"
    )  # 'PROCESSING', 'COMPLETED', 'FAILED'
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
    )
    # Identifies the worker that currently owns this PROCESSING row. Status
    # changes are conditional on this id, so an old worker cannot overwrite a
    # newer attempt after its lease has been recovered.
    ingestion_attempt_id = Column(UUID(as_uuid=True), nullable=True)
    # A live worker renews this deadline. Recovery only claims rows whose
    # deadline has passed, so a healthy long-running conversion is not stolen.
    ingestion_lease_expires_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("idx_documents_user_created", "user_id", text("created_at DESC")),
        Index(
            "idx_documents_processing_lease",
            "status",
            "ingestion_lease_expires_at",
            postgresql_where=text("status = 'PROCESSING'"),
        ),
        CheckConstraint(
            "status IN ('PROCESSING', 'COMPLETED', 'FAILED')", name="chk_documents_status"
        ),
        # Stored without the leading dot; mirrors ALLOWED_EXTENSIONS and
        # migration 0002.
        CheckConstraint(
            "file_type IN ('pdf', 'txt', 'md', 'docx')", name="chk_documents_file_type"
        ),
    )


class DocumentChunk(Base):
    __tablename__ = "document_chunks"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    document_id = Column(
        UUID(as_uuid=True),
        ForeignKey("documents.id", ondelete="CASCADE"),
        nullable=False,
    )
    content = Column(Text, nullable=False)
    chunk_index = Column(Integer, nullable=False)
    metadata_ = Column("metadata", JSONB, nullable=False, default=dict)
    embedding = Column(Vector(settings.EMBEDDING_DIMENSIONS))
    fts_content = Column(TSVECTOR, Computed("to_tsvector('english', content)", persisted=True))
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))

    __table_args__ = (
        UniqueConstraint("document_id", "chunk_index", name="uq_chunk_position"),
        Index("idx_chunks_document", "document_id"),
        Index("idx_chunks_fts", "fts_content", postgresql_using="gin"),
        Index(
            "idx_chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )
