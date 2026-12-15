import logging

from fastapi import APIRouter, Response, status

from core import settings
from db import check_db_health
from schemas import HealthCheckResponse

logger = logging.getLogger(__name__)

router = APIRouter()


def liveness_payload() -> dict[str, str]:
    """Process-only probe: it never touches PostgreSQL or Redis."""
    return {
        "status": "alive",
        "version": settings.BACKEND_VERSION,
    }


async def build_readiness(response: Response) -> HealthCheckResponse:
    """Shared readiness implementation for both probe paths.

    A liveness probe answers "is this process running"; readiness answers "can
    this process serve requests that need PostgreSQL". Only the latter looks at
    the database, and it returns 503 when the check fails so orchestrators stop
    routing traffic to an instance that cannot serve it.
    """
    db_info = await check_db_health()
    healthy = db_info.get("status") == "healthy"

    if not healthy:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        logger.warning(
            "Readiness check failed: %s",
            db_info.get("reason", "database_unavailable"),
        )

    return HealthCheckResponse(
        status="healthy" if healthy else "unhealthy",
        database=db_info,
        version=settings.BACKEND_VERSION,
    )


@router.get(
    "/",
    response_model=HealthCheckResponse,
    summary="Service and database readiness",
)
async def check_health(response: Response) -> HealthCheckResponse:
    return await build_readiness(response)


async def _check_redis() -> bool:
    """True when Redis answers PING quickly; holds no client open."""
    try:
        import redis.asyncio as aioredis

        client = aioredis.from_url(
            settings.REDIS_URL,
            socket_connect_timeout=2,
            socket_timeout=2,
        )
        try:
            return bool(await client.ping())
        finally:
            await client.aclose()
    except Exception:
        return False


@router.get(
    "",
    summary="Unauthenticated readiness probe (database + Redis)",
)
async def check_health_status(response: Response) -> dict[str, str]:
    """Deployment health contract: 200 {"status": "ok"} or 503.

    Deliberately minimal: no versions, paths or driver detail for
    unauthenticated callers, and no auth, rate-limit or credit dependency,
    so external monitors and container healthchecks can poll it freely.
    Success needs both PostgreSQL (SELECT 1) and Redis (PING) answering;
    the older detailed probes above stay for operator use.
    """
    db_ok = (await check_db_health()).get("status") == "healthy"
    redis_ok = await _check_redis()
    if db_ok and redis_ok:
        return {"status": "ok"}
    response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    logger.warning(
        "Health check failed: database_ok=%s redis_ok=%s", db_ok, redis_ok
    )
    return {"status": "error"}


@router.get("/live", summary="Process liveness")
async def check_liveness() -> dict[str, str]:
    return liveness_payload()
