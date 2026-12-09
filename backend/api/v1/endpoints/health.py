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


@router.get("/live", summary="Process liveness")
async def check_liveness() -> dict[str, str]:
    return liveness_payload()
