"""Deployment artifact checks: the image must stay single-process and non-root."""

from __future__ import annotations

from core import settings
from core.config import BACKEND_DIR


def _dockerfile() -> str:
    return (BACKEND_DIR / "Dockerfile").read_text(encoding="utf-8")


def test_dockerfile_runs_as_an_unprivileged_user():
    text = _dockerfile()

    assert "USER memora" in text
    assert "useradd" in text
    assert "USER root" not in text


def test_dockerfile_healthcheck_uses_liveness():
    text = _dockerfile()

    assert "HEALTHCHECK" in text
    assert "/health/live" in text
    assert "127.0.0.1:8000" in text


def test_dockerfile_uses_a_volume_for_uploads():
    text = _dockerfile()

    assert "UPLOAD_DIR=/data/uploads" in text
    assert 'VOLUME ["/data/uploads"]' in text
    assert "mkdir -p /data/uploads" in text


def test_dockerfile_forces_one_worker_and_aligns_the_shutdown_timeout():
    text = _dockerfile()

    assert "--workers 1" in text
    assert "--timeout-graceful-shutdown" in text
    assert "INGEST_SHUTDOWN_TIMEOUT_SECONDS" in text


def test_the_application_assumes_one_worker_by_default():
    assert settings.WEB_CONCURRENCY == 1
