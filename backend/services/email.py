import logging
from email.message import EmailMessage

import aiosmtplib

from core import settings

logger = logging.getLogger(__name__)


async def send_email(to: str, subject: str, html: str) -> None:
    message = EmailMessage()
    message["From"] = settings.SMTP_FROM
    message["To"] = to
    message["Subject"] = subject
    message.set_content(html, subtype="html")

    try:
        await aiosmtplib.send(
            message,
            hostname=settings.SMTP_HOST,       
            port=settings.SMTP_PORT,        
            start_tls=True,
            username=settings.SMTP_USER,
            password=settings.SMTP_PASSWORD, 
            timeout=10,
        )
    except Exception:
        logger.exception("Failed to send email to %s", to)