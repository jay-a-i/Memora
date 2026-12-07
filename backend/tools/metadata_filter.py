import logging
import uuid

from sqlalchemy import Integer, String, bindparam, text

from .results import NO_DOCUMENTS, NO_MATCHES, empty, error, ok

logger = logging.getLogger(__name__)

VALID_STATUSES = ("PROCESSING", "COMPLETED", "FAILED")

METADATA_FILTER_SCHEMA = {
    "type": "function",
    "function": {
        "name": "metadata_filter",
        "description": (
            "Lists documents in the knowledge base with their ingestion status and chunk counts, "
            "optionally filtered by filename, file type, or status. Use this tool when the user asks "
            "what has been uploaded ('what documents do you have?', 'is my file processed?') or when "
            "you need document IDs to pass to doc_inspector."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "filename_contains": {
                    "type": "string",
                    "description": "Case-insensitive substring to match against the filename. Omit for all files.",
                },
                "file_type": {
                    "type": "string",
                    "description": "File extension without the dot, e.g. 'pdf'. Omit for all types.",
                },
                "status": {
                    "type": "string",
                    "enum": ["PROCESSING", "COMPLETED", "FAILED"],
                    "description": "Ingestion status to filter on. Omit for all statuses.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum number of documents to return. Defaults to 100, and values are capped at 100.",
                },
            },
            "required": [],
        },
    },
}


FILTER_SQL = text(
    """
    SELECT d.id::text        AS document_id,
           d.filename,
           d.file_type,
           d.status,
           d.error_message,
           count(c.id) AS chunk_count
    FROM documents d
    LEFT JOIN document_chunks c ON c.document_id = d.id
    WHERE d.user_id = CAST(:user_id AS UUID)
      AND (:filename IS NULL OR d.filename ILIKE '%' || :filename || '%')
      AND (:file_type IS NULL OR d.file_type = :file_type)
      AND (:status IS NULL OR d.status = :status)
    GROUP BY d.id
    ORDER BY d.created_at DESC
    LIMIT :limit;
    """
).bindparams(
    bindparam("user_id", type_=String()),
    bindparam("filename", type_=String()),
    bindparam("file_type", type_=String()),
    bindparam("status", type_=String()),
    bindparam("limit", type_=Integer()),
)

COUNT_DOCUMENTS_SQL = text(
    """
    SELECT count(*)
    FROM documents
    WHERE user_id = CAST(:user_id AS UUID);
    """
)


async def execute_metadata_filter(
    filename_contains: str | None = None,
    file_type: str | None = None,
    status: str | None = None,
    db_session=None,
    user_id=None,
    limit: int | None = 100,
    **kwargs,
) -> dict:
    if db_session is None:
        return error("metadata_filter", message="The document list could not be retrieved.")

    if user_id is None:
        return error("metadata_filter", message="The document list could not be retrieved.")

    if status is not None and status not in VALID_STATUSES:
        return error("metadata_filter", message=f"'{status}' is not a valid document status.")

    try:
        limit = max(1, min(int(limit or 100), 100))
    except (ValueError, TypeError):
        return error("metadata_filter", message="Limit must be an integer between 1 and 100.")

    # Database failures are intentionally not caught here. The tool executor
    # owns the request session and rolls it back once, centrally, so a failed
    # transaction is never left open and a failure can never look like an
    # empty result.
    result = await db_session.execute(
        FILTER_SQL,
        {
            "user_id": str(user_id),
            "filename": filename_contains,
            "file_type": file_type.lstrip(".").lower() if file_type else None,
            "status": status,
            "limit": limit,
        },
    )

    rows = result.mappings().all()

    if not rows:
        # Distinguish "this account has no documents at all" from "documents
        # exist but none match the supplied filters". The count is scoped to
        # the same user, so it cannot reveal another account's data.
        total = (await db_session.execute(COUNT_DOCUMENTS_SQL, {"user_id": str(user_id)})).scalar_one()

        if total == 0:
            return empty(
                "metadata_filter",
                reason=NO_DOCUMENTS,
                message="The user has not uploaded any documents yet.",
            )

        return empty(
            "metadata_filter",
            reason=NO_MATCHES,
            message="Documents exist, but none match the supplied filters.",
        )

    documents = []
    for row in rows:
        try:
            uuid.UUID(row["document_id"])
        except (ValueError, TypeError):
            continue
        documents.append(
            {
                "document_id": row["document_id"],
                "filename": row["filename"],
                "file_type": row["file_type"],
                "status": row["status"],
                "chunk_count": row["chunk_count"],
                **(
                    {"error_message": row["error_message"]} if row["status"] == "FAILED" else {}
                ),
            }
        )

    if not documents:
        return empty(
            "metadata_filter",
            reason=NO_MATCHES,
            message="Documents exist, but none match the supplied filters.",
        )

    return ok(
        "metadata_filter",
        summary=f"Found {len(documents)} document(s).",
        data=documents,
    )
