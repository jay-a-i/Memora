"""SMTP delivery: security mapping, retries and recipient-safe logging."""

from __future__ import annotations

import logging

import pytest

from core import settings
from services import email as email_service


class FakeSend:
    def __init__(self, *results) -> None:
        self.results = list(results)
        self.calls: list[dict] = []
        self.messages = []

    async def __call__(self, message, **kwargs):
        self.messages.append(message)
        self.calls.append(kwargs)
        result = self.results.pop(0)
        if isinstance(result, BaseException):
            raise result
        return ({}, "queued")


@pytest.fixture(autouse=True)
def sleeps(monkeypatch):
    delays: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        delays.append(seconds)

    monkeypatch.setattr(email_service, "_sleep", fake_sleep)
    return delays


@pytest.fixture
def fake_send(monkeypatch):
    def install(*results) -> FakeSend:
        stub = FakeSend(*results)
        monkeypatch.setattr(email_service.aiosmtplib, "send", stub)
        return stub

    return install


async def test_starttls_is_the_default_security(fake_send):
    stub = fake_send(({}, "queued"))

    sent = await email_service.send_email(
        "user@example.com", "Subject", "<p>Hello</p>"
    )

    assert sent is True
    assert len(stub.calls) == 1
    call = stub.calls[0]
    assert call["start_tls"] is True
    assert call["use_tls"] is False
    assert call["timeout"] == settings.SMTP_TIMEOUT_SECONDS
    assert call["hostname"] == settings.SMTP_HOST
    assert call["port"] == settings.SMTP_PORT
    assert stub.messages[0]["To"] == "user@example.com"


async def test_ssl_security_uses_implicit_tls(fake_send, monkeypatch):
    monkeypatch.setattr(settings, "SMTP_SECURITY", "ssl")
    monkeypatch.setattr(settings, "SMTP_PORT", 465)
    stub = fake_send(({}, "queued"))

    await email_service.send_email("user@example.com", "Subject", "<p>Hello</p>")

    call = stub.calls[0]
    assert call["use_tls"] is True
    assert call["start_tls"] is False
    assert call["port"] == 465


async def test_none_security_disables_both_tls_modes(fake_send, monkeypatch):
    monkeypatch.setattr(settings, "SMTP_SECURITY", "none")
    stub = fake_send(({}, "queued"))

    await email_service.send_email("user@example.com", "Subject", "<p>Hello</p>")

    call = stub.calls[0]
    assert call["use_tls"] is False
    assert call["start_tls"] is False


async def test_transient_failure_is_retried_then_succeeds(fake_send, sleeps, monkeypatch):
    monkeypatch.setattr(settings, "SMTP_RETRY_BASE_SECONDS", 1.0)
    monkeypatch.setattr(settings, "SMTP_RETRY_MAX_SECONDS", 10.0)
    stub = fake_send(OSError("connection reset"), ({}, "queued"))

    sent = await email_service.send_email(
        "user@example.com", "Subject", "<p>Hello</p>"
    )

    assert sent is True
    assert len(stub.calls) == 2
    assert len(sleeps) == 1
    assert 0 <= sleeps[0] <= 1.0


async def test_repeated_failure_returns_false_after_max_attempts(fake_send, sleeps, monkeypatch):
    monkeypatch.setattr(settings, "SMTP_MAX_ATTEMPTS", 3)
    stub = fake_send(
        OSError("first"),
        OSError("second"),
        OSError("third"),
    )

    sent = await email_service.send_email(
        "user@example.com", "Subject", "<p>Hello</p>"
    )

    assert sent is False
    assert len(stub.calls) == 3
    assert len(sleeps) == 2


async def test_failures_log_the_recipient_only_as_a_hash(fake_send, caplog, monkeypatch):
    monkeypatch.setattr(settings, "SMTP_MAX_ATTEMPTS", 1)
    fake_send(OSError("smtp says user@example.com is unknown"))

    with caplog.at_level(logging.WARNING):
        sent = await email_service.send_email(
            "user@example.com", "Subject", "<p>Hello</p>"
        )

    assert sent is False
    assert email_service.recipient_hash("user@example.com") in caplog.text
    assert "user@example.com" not in caplog.text


def test_recipient_hash_is_stable_and_normalised():
    assert email_service.recipient_hash(" User@Example.com ") == (
        email_service.recipient_hash("user@example.com")
    )
