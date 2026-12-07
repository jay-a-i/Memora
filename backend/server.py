import asyncio
import logging
import sys
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from limits.errors import StorageError
from redis.exceptions import RedisError
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from agent import checkpointer_manager, get_graph
from api import router
from core import limiter, settings
from core.security import TrustedOriginMiddleware
from db import check_db_health, engine
from schemas import HealthCheckResponse

log_format = logging.Formatter("%(asctime)s | %(levelname)s | [%(filename)s] | %(message)s")
console_handler = logging.StreamHandler()
file_handler = logging.FileHandler(filename="app_logs.log", mode="a", encoding="utf-8")
console_handler.setFormatter(log_format)
file_handler.setFormatter(log_format)

logging.basicConfig(level=logging.INFO, handlers=[console_handler, file_handler])

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        saver = await checkpointer_manager.start()

        if saver is None:
            raise RuntimeError("PostgreSQL checkpointer initialization failed.")

        app.state.checkpointer = saver
        app.state.graph = get_graph(saver)

        logger.info("Backend successfully started.")

        yield

    finally:
        await checkpointer_manager.stop()
        await engine.dispose()

        logger.info("Backend shutdown complete.")


app = FastAPI(
    title="MEMORA API",
    version=settings.BACKEND_VERSION,
    lifespan=lifespan,
)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


async def _rate_limit_storage_unavailable_handler(
    request: Request,
    exc: Exception,
) -> JSONResponse:
    """Turn a Redis/limits outage into a retryable 503, never a 429 or a bypass."""
    logger.error(
        "Rate-limit storage unavailable on %s %s: %s",
        request.method,
        request.url.path,
        exc,
    )
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"detail": "Rate limiting is temporarily unavailable. Please try again shortly."},
        headers={"Retry-After": "5"},
    )


app.add_exception_handler(StorageError, _rate_limit_storage_unavailable_handler)
app.add_exception_handler(RedisError, _rate_limit_storage_unavailable_handler)

# Registered before CORS so CORS remains the outer middleware and still adds
# its headers to a rejected response.
app.add_middleware(TrustedOriginMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router, prefix="/api/v1")


@app.get("/", tags=["Health"], summary="Service metadata")
async def root():
    """Unauthenticated service banner, useful for confirming the API is up."""
    return {
        "project": settings.PROJECT_NAME,
        "version": settings.BACKEND_VERSION,
    }


@app.get("/health", tags=["Health"], summary="Service and database health")
async def health_root():
    """Root-level health endpoint so external health checkers don't get 404s.

    Mirrors /api/v1/health/ so load balancers and orchestrators can probe
    either path.
    """
    db_info = await check_db_health()
    healthy = db_info.get("status") == "healthy"
    return HealthCheckResponse(
        status="healthy" if healthy else "unhealthy",
        database=db_info,
        version=settings.BACKEND_VERSION,
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    """
    Returns a generic message instead of a stack trace, which would otherwise
    leak connection strings and file paths to API clients.
    """
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "Please try again later."},
    )


def run_server():
    config = uvicorn.Config(
        "server:app",
        host="127.0.0.1",
        port=8000,
        loop="asyncio",
        proxy_headers=True,
        forwarded_allow_ips=settings.FORWARDED_ALLOW_IPS,
    )
    server = uvicorn.Server(config)

    if sys.platform == "win32":
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
            try:
                runner.run(server.serve())
            except (KeyboardInterrupt, asyncio.CancelledError):
                pass
    else:
        try:
            server.run()
        except (KeyboardInterrupt, asyncio.CancelledError):
            pass


if __name__ == "__main__":
    run_server()
