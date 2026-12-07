import logging

from sqlalchemy import text

from services import embed_query

from .results import NO_MATCHES, empty, error, ok

logger = logging.getLogger(__name__)

TOP_K = 5
CANDIDATES = 20
RRF_K = 60

HYBRID_SEARCH_SCHEMA = {
    "type": "function",
    "function": {
        "name": "hybrid_search",
        "description": (
            "Searches the internal knowledge base for highly relevant document snippets. "
            "Use this tool FIRST when the user asks questions about uploaded documents, internal data, "
            "or context-specific information. It combines conceptual meaning (vector search) "
            "with exact keyword matching (full-text search)."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "The search query to look for in the database.",
                }
            },
            "required": ["query"],
        },
    },
}

HYBRID_SEARCH_SQL = text(
    f"""
    WITH vector_search AS (
        SELECT c.document_id,
               c.chunk_index,
               c.content,
               d.filename,
               row_number() OVER (ORDER BY c.embedding <=> :vector) AS rank
        FROM document_chunks c
        JOIN documents d ON d.id = c.document_id
        WHERE c.embedding IS NOT NULL
            AND d.user_id = CAST(:user_id AS UUID)
        ORDER BY c.embedding <=> :vector
        LIMIT :candidates
    ),
    fts_search AS (
        SELECT c.document_id,
               c.chunk_index,
               c.content,
               d.filename,
               row_number() OVER (
                   ORDER BY ts_rank_cd(c.fts_content, websearch_to_tsquery('english', :query)) DESC
               ) AS rank
        FROM document_chunks c
        JOIN documents d ON d.id = c.document_id
        WHERE c.fts_content @@ websearch_to_tsquery('english', :query)
            AND d.user_id = CAST(:user_id AS UUID)
        ORDER BY ts_rank_cd(c.fts_content, websearch_to_tsquery('english', :query)) DESC
        LIMIT :candidates
    )
    SELECT COALESCE(v.document_id, f.document_id) AS document_id,
           COALESCE(v.chunk_index, f.chunk_index) AS chunk_index,
           COALESCE(v.filename, f.filename)       AS source,
           COALESCE(v.content, f.content)         AS content,
           COALESCE(1.0 / ({RRF_K} + v.rank), 0.0)
             + COALESCE(1.0 / ({RRF_K} + f.rank), 0.0) AS rrf_score
    FROM vector_search v
    FULL OUTER JOIN fts_search f
        ON v.document_id = f.document_id AND v.chunk_index = f.chunk_index
    ORDER BY rrf_score DESC
    LIMIT :top_k;
    """
)


async def execute_hybrid_search(
    query: str,
    db_session=None,
    user_id=None,
    **kwargs,
) -> dict:
    if db_session is None:
        return error("hybrid_search", message="The document search could not be completed.")

    if user_id is None:
        return error("hybrid_search", message="The document search could not be completed.")

    if not query or not query.strip():
        return error("hybrid_search", message="The search query was empty.")

    # Database and embedding failures propagate to the tool executor, which
    # rolls the request session back once and reports a real failure. Catching
    # them here would leave a failed transaction open and make the failure look
    # like a legitimate empty search.
    query_vector = await embed_query(query)

    result = await db_session.execute(
        HYBRID_SEARCH_SQL,
        {
            "vector": str(query_vector),
            "query": query,
            "user_id": str(user_id),
            "candidates": CANDIDATES,
            "top_k": TOP_K,
        },
    )

    rows = result.mappings().all()

    if not rows:
        return empty(
            "hybrid_search",
            reason=NO_MATCHES,
            message="No documents in the knowledge base matched this query.",
        )

    data = [
        {
            "source": row["source"],
            "document_id": str(row["document_id"]),
            "chunk_index": row["chunk_index"],
            "content": row["content"],
            "relevance_score": round(float(row["rrf_score"]), 4),
        }
        for row in rows
    ]

    return ok(
        "hybrid_search",
        summary=f"Found {len(data)} relevant excerpt(s).",
        data=data,
    )
