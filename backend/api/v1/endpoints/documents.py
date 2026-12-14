import asyncio
import logging
import os
import uuid

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    UploadFile,
    status,
)
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from api.v1.dependencies import enforce_upload_rate_limit, get_current_user
from api.v1.utils import (
    UploadTooLargeError,
    _discard_partial_upload,
    _persist_upload_stream,
    _safe_filename,
    clamp_page,
)
from core import settings
from db import CreditAccount, Document, DocumentChunk, User, get_db
from schemas import (
    DocumentChunkResponse,
    DocumentChunksResponse,
    DocumentListResponse,
    DocumentResponse,
    DocumentStatus,
    DocumentUploadResponse,
)
from services import ProcessFile

logger = logging.getLogger(__name__)

router = APIRouter()


async def _document_quota_error(db: AsyncSession, user_id) -> str | None:
    """Return a client-safe quota message, or ``None`` when another is allowed.

    Called once before the body is read (cheap rejection) and again inside the
    advisory-lock transaction that performs the insert (race-free decision).
    """
    document_count = (
        await db.execute(
            select(func.count()).select_from(Document).where(Document.user_id == user_id)
        )
    ).scalar_one_or_none()

    if (document_count or 0) >= settings.MAX_DOCUMENTS_PER_USER:
        return (
            "You have reached the document limit. Delete an existing document "
            "before uploading another."
        )

    processing_count = (
        await db.execute(
            select(func.count())
            .select_from(Document)
            .where(
                Document.user_id == user_id,
                Document.status == DocumentStatus.PROCESSING.value,
            )
        )
    ).scalar_one_or_none()

    if (processing_count or 0) >= settings.MAX_CONCURRENT_INGESTIONS_PER_USER:
        return (
            "Too many documents are already being processed. Wait for one to "
            "finish before uploading another."
        )

    return None


@router.post(
    "/upload",
    response_model=DocumentUploadResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Upload a document for ingestion",
)
async def upload_document(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    current_user: User = Depends(enforce_upload_rate_limit),
    db: AsyncSession = Depends(get_db),
):
    """
    Accepts a document upload, logs an initial record in PostgreSQL with status 'PROCESSING',
    saves the file temporarily, and offloads parsing, chunking, and vector embedding
    to an asynchronous background task.
    """
    file_ext = os.path.splitext(file.filename or "")[1].lower()
    if file_ext not in settings.ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Unsupported format '{file_ext}'. Allowed formats: "
                f"{', '.join(settings.ALLOWED_EXTENSIONS)}"
            ),
        )

    # Credit gate before any body-dependent work: ingestion embeds with
    # operator-funded Cohere calls, so an account that cannot cover the
    # minimum upload balance is rejected before the file is read or written.
    # A missing account row reads as zero (ingestion would create it on
    # settle); this read deliberately commits nothing.
    balance_row = (
        await db.execute(
            select(CreditAccount.balance).where(CreditAccount.user_id == current_user.id)
        )
    ).scalar_one_or_none()
    if int(balance_row or 0) < settings.MIN_CREDIT_UNITS_TO_UPLOAD:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail="Insufficient credits",
        )

    # Quotas are checked before the byte stream is written to disk. The two
    # counts are deliberately separate: a user may have many COMPLETED
    # documents but only a few live ingestions. This preflight is repeated
    # under an advisory lock after the file is written; it alone is racy.
    quota_error = await _document_quota_error(db, current_user.id)
    if quota_error is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=quota_error,
        )

    # Authentication has already executed its SELECT. End that transaction
    # before reading or writing the file so a pooled PostgreSQL connection is
    # not held during the potentially slow upload. The same request-scoped
    # session is reused for the short document insert below.
    await db.commit()

    doc_id = uuid.uuid4()
    safe_name = _safe_filename(file.filename)
    temp_file_path = os.path.join(settings.UPLOAD_DIR, f"{doc_id}_{safe_name}")

    # The file is written before the row is created. Doing it the other way
    # round left a committed PROCESSING row with no file behind it whenever the
    # write failed, and nothing retries or reaps such a row — it reported
    # PROCESSING forever. A file with no row is harmless: the upload directory
    # is temporary and the background task removes what it is given.
    try:
        await _persist_upload_stream(
            file,
            settings.UPLOAD_DIR,
            temp_file_path,
            settings.MAX_UPLOAD_BYTES,
        )
    except UploadTooLargeError:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=(f"File exceeds the {settings.MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit."),
        )
    except asyncio.CancelledError:
        # The streaming helper removes the partial file before re-raising.
        raise
    except Exception as e:
        logger.exception("Failed to persist upload to disk")
        _discard_partial_upload(temp_file_path)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not save file to disk.",
        ) from e

    # The lease is created with the row. The background worker renews it while
    # it is alive; if the process dies, recovery can safely claim the row after
    # the lease expires. The attempt id fences every later status write.
    attempt_id = uuid.uuid4()
    new_doc = Document(
        id=doc_id,
        user_id=current_user.id,
        filename=safe_name,
        file_type=file_ext.replace(".", ""),
        status=DocumentStatus.PROCESSING.value,
        ingestion_attempt_id=attempt_id,
        # Use the database clock so an application clock skew cannot create an
        # already-expired (or far-future) lease. Heartbeats and recovery use the
        # same clock.
        ingestion_lease_expires_at=func.now()
        + func.make_interval(0, 0, 0, 0, 0, 0, settings.INGEST_LEASE_SECONDS),
    )
    try:
        # The preflight counts ran in a transaction that was committed before
        # the file was streamed. Re-check under a transaction-scoped advisory
        # lock so two uploads for one user cannot both observe free capacity.
        # The lock is released by this commit/rollback; no connection is held
        # during the slow part of the upload.
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:lock_key AS text), 0))"),
            {"lock_key": f"memora:upload-quota:{current_user.id}"},
        )
        quota_error = await _document_quota_error(db, current_user.id)
        if quota_error is not None:
            await db.rollback()
            _discard_partial_upload(temp_file_path)
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=quota_error,
            )

        db.add(new_doc)
        await db.commit()
    except asyncio.CancelledError:
        # The commit may have reached PostgreSQL before cancellation. Keep the
        # source: deleting it could strand a committed PROCESSING row. If the
        # commit did not happen, the file is an orphan; a leaked temporary file
        # is safer than deleting the input of a live row.
        raise
    except HTTPException:
        # The final quota check already removed the file and rolled back.
        raise
    except SQLAlchemyError:
        # Connectivity failures must reach the app-level handler so they become
        # a retryable 503 rather than being rewritten as an opaque 500 here.
        _discard_partial_upload(temp_file_path)
        raise
    except Exception as e:
        # Without this the temp file survives a row that will never be created,
        # so the reverse ordering only moves the leak rather than removing it.
        logger.exception("Failed to record the uploaded document")
        _discard_partial_upload(temp_file_path)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not record the upload. Please try again.",
        ) from e

    processor = ProcessFile()
    # The document id is passed explicitly rather than re-parsed from the
    # on-disk filename, so a name that does not begin with a UUID cannot break
    # ingestion.
    background_tasks.add_task(
        processor.upload_file,
        file_path=temp_file_path,
        document_id=doc_id,
        attempt_id=attempt_id,
    )

    return DocumentUploadResponse(
        document_id=doc_id,
        filename=safe_name,
        status=DocumentStatus.PROCESSING,
        message="Document uploaded successfully. Background processing started.",
    )


@router.get(
    "/",
    response_model=DocumentListResponse,
    summary="List uploaded documents",
)
async def list_documents(
    limit: int = 50,
    offset: int = 0,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Retrieves uploaded documents and their current processing status.
    """
    page_limit, page_offset = clamp_page(limit, offset, 100)
    stmt = (
        select(Document)
        .where(
            Document.user_id == current_user.id,
        )
        .order_by(Document.created_at.desc())
        .limit(page_limit)
        .offset(page_offset)
    )
    result = await db.execute(stmt)
    documents = list(result.scalars().all())

    total = await db.scalar(
        select(func.count())
        .select_from(Document)
        .where(
            Document.user_id == current_user.id,
        )
    )

    return DocumentListResponse(
        documents=[DocumentResponse.model_validate(d) for d in documents],
        total=total or 0,
    )


@router.get(
    "/{document_id}",
    response_model=DocumentResponse,
    summary="Get a document's ingestion status",
)
async def get_document_status(
    document_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Fetches status and metadata for a single document by its UUID.
    """
    result = await db.execute(
        select(Document).where(
            Document.id == document_id,
            Document.user_id == current_user.id,
        )
    )
    document = result.scalar_one_or_none()

    if not document:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Document with ID {document_id} not found.",
        )

    return DocumentResponse.model_validate(document)


@router.get(
    "/{document_id}/chunks",
    summary="List a document's stored chunks",
    response_model=DocumentChunksResponse,
)
async def list_document_chunks(
    document_id: uuid.UUID,
    limit: int = 50,
    offset: int = 0,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DocumentChunksResponse:
    """
    Returns the ingested chunks for a document so ingestion output can be
    inspected without a separate database client.
    """

    page_limit, page_offset = clamp_page(limit, offset, 200)
    result = await db.execute(
        select(Document).where(
            Document.id == document_id,
            Document.user_id == current_user.id,
        )
    )
    if not result.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Document with ID {document_id} not found.",
        )

    chunks = await db.execute(
        select(DocumentChunk)
        .where(DocumentChunk.document_id == document_id)
        .order_by(DocumentChunk.chunk_index)
        .limit(page_limit)
        .offset(page_offset)
    )

    total = await db.scalar(
        select(func.count())
        .select_from(DocumentChunk)
        .where(DocumentChunk.document_id == document_id)
    )

    return DocumentChunksResponse(
        document_id=document_id,
        total=total or 0,
        chunks=[DocumentChunkResponse.model_validate(c) for c in chunks.scalars().all()],
    )


@router.delete(
    "/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a document and its chunks",
)
async def delete_document(
    document_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Deletes a document from PostgreSQL.
    The ON DELETE CASCADE relationship automatically deletes associated chunks in pgvector.
    """
    result = await db.execute(
        select(Document).where(
            Document.id == document_id,
            Document.user_id == current_user.id,
        )
    )
    document = result.scalar_one_or_none()

    if not document:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Document with ID '{document_id}' not found.",
        )

    # The relationship uses passive_deletes, so the ON DELETE CASCADE removes
    # the chunks in the database rather than loading every row into memory.
    document_id_for_cleanup = document.id
    filename_for_cleanup = document.filename
    await db.delete(document)
    await db.commit()

    # A deleted PROCESSING document would otherwise leave its upload behind
    # until (or unless) a worker cleans it. This is best effort: a worker that
    # still has the file open is not disturbed, and it removes the remainder
    # itself once fenced writes confirm the row is gone.
    await asyncio.to_thread(
        ProcessFile.cleanup_document_files,
        document_id_for_cleanup,
        filename_for_cleanup,
    )
