"""Server hardening: request ids, logging, docs and CORS allow-lists."""

from __future__ import annotations

import json
import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI

from core import settings
from core.request_context import (
    RequestIDLogFilter,
    RequestIDMiddleware,
    normalise_request_id,
)
from server import app as server_app
from server import build_handlers, _log_formatter


def _request_id_app() -> FastAPI:
    app = FastAPI()

    @app.get("/ping")
    async def ping() -> dict[str, bool]:
        return {"ok": True}

    app.add_middleware(RequestIDMiddleware)
    return app


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


async def test_request_id_is_generated_and_echoed():
    async with _client(_request_id_app()) as client:
        first = await client.get("/ping")
        second = await client.get("/ping")

    first_id = first.headers["x-request-id"]
    second_id = second.headers["x-request-id"]
    assert re.fullmatch(r"[0-9a-f]{32}", first_id)
    assert first_id != second_id


async def test_sane_inbound_request_id_is_preserved():
    async with _client(_request_id_app()) as client:
        response = await client.get("/ping", headers={"X-Request-ID": "client-123"})

    assert response.headers["x-request-id"] == "client-123"


async def test_unsafe_inbound_request_id_is_replaced():
    async with _client(_request_id_app()) as client:
        response = await client.get("/ping", headers={"X-Request-ID": "not safe"})

    assert response.headers["x-request-id"] != "not safe"
    assert re.fullmatch(r"[0-9a-f]{32}", response.headers["x-request-id"])


def test_normalise_request_id_rules():
    assert normalise_request_id("abc.DEF_123-~") == "abc.DEF_123-~"
    assert normalise_request_id("  padded-id  ") == "padded-id"
    assert re.fullmatch(r"[0-9a-f]{32}", normalise_request_id("bad id"))
    assert re.fullmatch(r"[0-9a-f]{32}", normalise_request_id("x" * 129))
    assert re.fullmatch(r"[0-9a-f]{32}", normalise_request_id(None))


def test_log_filter_supplies_a_default_request_id():
    record = logging.LogRecord(
        "memora.test", logging.INFO, __file__, 1, "hello", (), None
    )

    assert RequestIDLogFilter().filter(record) is True
    assert record.request_id == "-"


def test_json_formatter_emits_one_object_with_the_request_id(monkeypatch):
    monkeypatch.setattr(settings, "LOG_FORMAT", "json")
    record = logging.LogRecord(
        "memora.test", logging.INFO, __file__, 1, "hello %s", ("world",), None
    )
    record.request_id = "req-123"

    payload = json.loads(_log_formatter().format(record))

    assert payload["level"] == "INFO"
    assert payload["logger"] == "memora.test"
    assert payload["message"] == "hello world"
    assert payload["request_id"] == "req-123"


def test_stdout_is_the_default_and_a_file_is_opt_in(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "LOG_FILE", "")
    default_handlers = build_handlers()

    try:
        assert len(default_handlers) == 1
        assert isinstance(default_handlers[0], logging.StreamHandler)
        assert not isinstance(default_handlers[0], logging.FileHandler)
    finally:
        for handler in default_handlers:
            handler.close()

    target = tmp_path / "app.log"
    monkeypatch.setattr(settings, "LOG_FILE", str(target))
    file_handlers = build_handlers()

    try:
        rotating = [h for h in file_handlers if isinstance(h, RotatingFileHandler)]
        assert len(rotating) == 1
        assert Path(rotating[0].baseFilename) == target
        assert rotating[0].maxBytes == 10 * 1024 * 1024
        assert rotating[0].backupCount == 5
    finally:
        for handler in file_handlers:
            handler.close()


async def test_docs_and_openapi_routes_are_disabled_by_default():
    assert settings.ENABLE_API_DOCS is False

    async with _client(server_app) as client:
        for path in ("/docs", "/redoc", "/openapi.json"):
            response = await client.get(path)
            assert response.status_code == 404


async def test_cors_allows_only_the_methods_and_headers_the_frontend_uses():
    origin = settings.CORS_ORIGINS[0]

    async with _client(server_app) as client:
        allowed = await client.options(
            "/api/v1/documents/",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type, x-request-id",
            },
        )
        blocked = await client.options(
            "/api/v1/documents/",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "PUT",
            },
        )

    assert allowed.status_code == 200
    methods = allowed.headers["access-control-allow-methods"].lower()
    assert "post" in methods
    assert "get" in methods
    assert "delete" in methods
    assert "patch" in methods
    assert "put" not in methods

    headers = allowed.headers["access-control-allow-headers"].lower()
    assert "content-type" in headers
    assert "x-request-id" in headers
    assert "*" not in headers

    assert blocked.status_code == 400
