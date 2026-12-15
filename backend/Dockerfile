FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /backend

RUN pip install --no-cache-dir uv

COPY pyproject.toml uv.lock ./

RUN uv sync --locked --no-dev

COPY . .

ENV PATH="/backend/.venv/bin:$PATH"

# Uploads and logs live outside the application layer so they survive a
# container restart and can be mounted as named volumes. The parent
# directories must be writable by (and therefore owned by) the unprivileged
# user below; a root-owned named volume would make LOG_FILE and the
# unsettled-usage log unwritable at startup.
RUN useradd --create-home --uid 1000 memora \
    && mkdir -p /data/uploads /data/logs \
    && chown -R memora:memora /data/uploads /data/logs

USER memora

ENV UPLOAD_DIR=/data/uploads
ENV FORWARDED_ALLOW_IPS=127.0.0.1

# The health check runs in the container's own network namespace and never
# goes through the reverse proxy. It targets liveness, not readiness, so a
# temporarily unavailable database does not make the orchestrator kill a
# process that can recover.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/live', timeout=4)"]

VOLUME ["/data/uploads"]

EXPOSE 8000

# Exactly one Uvicorn worker: SessionLock, the ingestion limiter and the
# recovery loop assume a single process. Scale with more containers, and read
# "Deployment constraints" in README.md before changing this.
# Uvicorn expects whole seconds, so the shutdown timeout is truncated after
# the decimal point while staying aligned with INGEST_SHUTDOWN_TIMEOUT_SECONDS.
CMD ["sh", "-c", "timeout=\"${INGEST_SHUTDOWN_TIMEOUT_SECONDS:-10}\"; exec uvicorn server:app --host 0.0.0.0 --port 8000 --workers 1 --proxy-headers --forwarded-allow-ips=\"${FORWARDED_ALLOW_IPS:-127.0.0.1}\" --timeout-graceful-shutdown=\"${timeout%.*}\""]
