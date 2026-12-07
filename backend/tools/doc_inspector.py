import logging
import uuid

from sqlalchemy import text

from .results import NOT_FOUND, empty, error, ok

logger = logging.getLogger(__name__)

MAX_WINDOW = 10  # Caps how much text one tool call can pull into the context.

DOC_INSPECTOR_SCHEMA = {
    "type": "function",
    "function": {
        "name": "doc_inspector",
        "description": (
            "Retrieves surrounding paragraphs (chunks) for a specific document. "
            "Use this tool when a previous search returns a relevant 'document_id' and 'chunk_index', "
            "but the 'content' seems cut off or you need more surrounding context to answer fully."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "document_id": {
                    "type": "string",
                    "description": "The UUID of the document (retrieved from hybrid_search).",
                },
                "chunk_index": {
                    "type": "integer",
                    "description": "The exact integer index of the chunk you want to inspect.",
                },
                "window_size": {
                    "type": "integer",
                    "description": f"How many chunks before and after to retrieve. Default is 1, maximum is {MAX_WINDOW}.",
                    "default": 1,
                },
            },
            "required": ["document_id", "chunk_index"],
        },
    },
}

INSPECT_SQL = text(
    """
    SELECT c.chunk_index, c.content, d.filename
    FROM document_chunks c
    JOIN documents d ON d.id = c.document_id
    WHERE c.document_id = CAST(:doc_id AS UUID)
      AND d.user_id     = CAST(:user_id AS UUID)
      AND c.chunk_index >= :start_idx
      AND c.chunk_index <= :end_idx
    ORDER BY c.chunk_index ASC;
    """
)


async def execute_doc_inspector(
    document_id: str,
    chunk_index: int,
    window_size: int = 1,
    db_session=None,
    user_id=None,
    **kwargs,
) -> dict:
    if db_session is None:
        return error("doc_inspector", message="The document could not be inspected.")

    if user_id is None:
        return error("doc_inspector", message="The document could not be inspected.")

    try:
        doc_uuid = uuid.UUID(str(document_id))
    except (ValueError, AttributeError, TypeError):
        return error("doc_inspector", message=f"'{document_id}' is not a valid document UUID.")

    try:
        chunk_index = int(chunk_index)
        window_size = max(0, min(int(window_size), MAX_WINDOW))
    except (ValueError, TypeError):
        return error("doc_inspector", message="The chunk index and window size must be integers.")

    # Database failures propagate to the tool executor, which owns rollback.
    result = await db_session.execute(
        INSPECT_SQL,
        {
            "doc_id": str(doc_uuid),
            "user_id": str(user_id),
            "start_idx": max(0, chunk_index - window_size),
            "end_idx": chunk_index + window_size,
        },
    )

    rows = result.mappings().all()

    if not rows:
        return empty(
            "doc_inspector",
            reason=NOT_FOUND,
            message=(
                f"No chunks were found for document {document_id} around index {chunk_index}. "
                "The document may not exist, or the index may be out of range."
            ),
        )

    data = [
        {
            "document_id": str(doc_uuid),
            "source": row["filename"],
            "chunk_index": row["chunk_index"],
            "content": row["content"],
        }
        for row in rows
    ]

    return ok(
        "doc_inspector",
        summary=f"Retrieved {len(data)} excerpt(s) from the document.",
        data=data,
    )
