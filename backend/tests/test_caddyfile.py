"""Caddy edge config checks and the forwarded-client-IP behaviour.

The backend's per-IP upload limiter keys on the ASGI ``client`` host, which
Uvicorn's ProxyHeadersMiddleware rewrites from ``X-Forwarded-For`` only when
the immediate proxy is in ``FORWARDED_ALLOW_IPS``. In production that trust
is the edge network CIDR, inside which Caddy appends the real client IP.
"""

from __future__ import annotations

import json
import re

from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from core import settings
from core.config import BACKEND_DIR
from core.security import _MULTIPART_OVERHEAD_ALLOWANCE

CADDYFILE = (BACKEND_DIR.parent / "deploy" / "Caddyfile").read_text(encoding="utf-8")


def test_caddyfile_proxies_the_api_without_buffering():
    assert "api.{$DOMAIN}" in CADDYFILE
    assert "reverse_proxy backend:8000" in CADDYFILE
    assert "flush_interval -1" in CADDYFILE


def test_caddyfile_body_limit_covers_the_upload_allowance():
    match = re.search(r"max_size\s+(\d+)([KMG]?B)", CADDYFILE)
    assert match is not None
    value, unit = int(match.group(1)), match.group(2)
    size = value * {"B": 1, "KB": 10**3, "MB": 10**6, "GB": 10**9}[unit]
    assert size >= settings.MAX_UPLOAD_BYTES + _MULTIPART_OVERHEAD_ALLOWANCE


def test_caddyfile_sets_security_headers_and_a_catch_all_404():
    assert 'X-Content-Type-Options "nosniff"' in CADDYFILE
    assert "Strict-Transport-Security" in CADDYFILE
    assert "-Server" in CADDYFILE
    assert ':80 {\n\trespond "Not found" 404' in CADDYFILE


async def _echo_client(scope, receive, send):
    body = json.dumps({"client": scope["client"][0]}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": 200,
            "headers": [(b"content-type", b"application/json")],
        }
    )
    await send({"type": "http.response.body", "body": body})


async def _client_seen_by_app(*, peer: str, forwarded_for: str, trusted: str) -> str:
    app = ProxyHeadersMiddleware(_echo_client, trusted_hosts=[trusted])
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/documents/upload",
        "headers": [(b"x-forwarded-for", forwarded_for.encode())],
        "client": (peer, 54321),
        "server": ("backend", 8000),
        "scheme": "https",
    }
    sent: list[dict] = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    await app(scope, receive, send)
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return json.loads(body)["client"]


async def test_backend_sees_the_forwarded_client_ip_behind_caddy():
    seen = await _client_seen_by_app(
        peer="172.28.0.2",  # Caddy on the edge network
        forwarded_for="203.0.113.7",
        trusted="172.28.0.0/16",
    )
    assert seen == "203.0.113.7"


async def test_forwarded_headers_from_untrusted_peers_are_ignored():
    seen = await _client_seen_by_app(
        peer="198.51.100.9",
        forwarded_for="203.0.113.7",
        trusted="172.28.0.0/16",
    )
    assert seen == "198.51.100.9"
