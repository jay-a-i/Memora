import asyncio
import hashlib
import logging
import random
from email.message import EmailMessage

import aiosmtplib

from core import settings

logger = logging.getLogger(__name__)

# A module-level alias so tests can replace the sleep without patching the
# global asyncio module.
_sleep = asyncio.sleep


def recipient_hash(address: str) -> str:
    """Stable pseudonym for logs; never log the raw recipient address."""
    normalized = address.strip().lower().encode("utf-8")
    return hashlib.sha256(normalized).hexdigest()[:12]


def _connection_kwargs() -> dict:
    """Map SMTP_SECURITY onto aiosmtplib's `use_tls` / `start_tls` pair."""
    kwargs = {
        "hostname": settings.SMTP_HOST,
        "port": settings.SMTP_PORT,
        "username": settings.SMTP_USER,
        "password": settings.SMTP_PASSWORD,
        "timeout": settings.SMTP_TIMEOUT_SECONDS,
        "use_tls": False,
        "start_tls": False,
    }

    if settings.SMTP_SECURITY == "ssl":
        # Implicit TLS, normally port 465.
        kwargs["use_tls"] = True
    elif settings.SMTP_SECURITY == "starttls":
        # Explicit upgrade, normally port 587.
        kwargs["start_tls"] = True

    return kwargs


def _retry_delay(failed_attempt: int) -> float:
    ceiling = min(
        settings.SMTP_RETRY_MAX_SECONDS,
        settings.SMTP_RETRY_BASE_SECONDS * (2**failed_attempt),
    )
    return random.uniform(0, ceiling)


async def send_email(to: str, subject: str, html: str) -> bool:
    """
    Sends an HTML email, retrying transient failures with backoff.

    Returns True when the SMTP server accepted the message and False after the
    configured attempts are exhausted. Never raises: callers are background
    tasks, where an exception would only reach the log after the response has
    already been sent. The recipient is logged only as a hash.
    """
    message = EmailMessage()
    message["From"] = settings.SMTP_FROM
    message["To"] = to
    message["Subject"] = subject
    message.set_content(html, subtype="html")

    hashed_recipient = recipient_hash(to)
    attempts = settings.SMTP_MAX_ATTEMPTS

    for attempt in range(attempts):
        try:
            await aiosmtplib.send(message, **_connection_kwargs())
            return True
        except Exception as e:  # noqa: BLE001 - failures are returned, not raised
            if attempt == attempts - 1:
                # SMTP errors can echo the recipient address, so log only the
                # exception type and the hashed address.
                logger.error(
                    "Failed to send %r email to %s after %s attempts (%s)",
                    subject,
                    hashed_recipient,
                    attempts,
                    type(e).__name__,
                )
                return False

            delay = _retry_delay(attempt)
            logger.warning(
                "Failed to send %r email to %s (%s); retry %s/%s in %.2fs",
                subject,
                hashed_recipient,
                type(e).__name__,
                attempt + 1,
                attempts - 1,
                delay,
            )
            if delay > 0:
                await _sleep(delay)

    return False
