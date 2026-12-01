import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Column,
    Computed,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    CheckConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR, UUID
from pgvector.sqlalchemy import Vector

from db.models.base import Base
from core import settings

def _utcnow() -> datetime:
    return datetime.now(timezone.utc)



class Document(Base):
    __tablename__ = "documents"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(
        UUID(as_uuid=True), 
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False
    )
    filename = Column(String(255), nullable=False)
    file_type = Column(String(50), nullable=False)
    status = Column(
        String(50), nullable=False, default="PROCESSING"
    )  # 'PROCESSING', 'COMPLETED', 'FAILED'
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_utcnow)

    __table_args__ = (
        Index(
            "idx_documents_user_created", 
            "user_id", 
            text("created_at DESC")
        ),
        CheckConstraint(
            "status IN ('PROCESSING', 'COMPLETED', 'FAILED')", 
            name="chk_documents_status"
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
    fts_content = Column(
        TSVECTOR, Computed("to_tsvector('english', content)", persisted=True)
    )
    created_at = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        UniqueConstraint(
            "document_id", 
            "chunk_index", 
            name="uq_chunk_position"
        ),
        Index(
            "idx_chunks_document", 
            "document_id"
        ),
        Index(
            "idx_chunks_fts", 
            "fts_content", 
            postgresql_using="gin"
        ),
        Index(
            "idx_chunks_embedding", 
            "embedding", 
            postgresql_using="hnsw",  
            postgresql_ops={"embedding": "vector_cosine_ops"}
        ),
    )