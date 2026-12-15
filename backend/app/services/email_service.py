"""Lightweight async email helper (Gmail SMTP with dev console fallback)."""

from __future__ import annotations

import asyncio
import logging
import smtplib
from email.message import EmailMessage

from app.config import settings

logger = logging.getLogger(__name__)


def _send_smtp_sync(to_email: str, subject: str, body_text: str) -> None:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.smtp_from_email or settings.smtp_user
    msg["To"] = to_email
    msg.set_content(body_text)

    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as server:
        server.starttls()
        server.login(settings.smtp_user or "", settings.smtp_password or "")
        server.send_message(msg)


async def send_password_reset_email(to_email: str, reset_link: str) -> bool:
    """Send password reset confirmation link via SMTP, or log in dev if SMTP is unset."""
    subject = "Attendify — Password Reset Confirmation"
    body = (
        "Hello,\n\n"
        "We received a request to reset your Attendify password.\n"
        "Click the link below to set a new password (expires in 15 minutes):\n\n"
        f"{reset_link}\n\n"
        "If you did not request this, you can safely ignore this email.\n"
    )

    if not settings.smtp_user or not settings.smtp_password:
        logger.warning(
            "SMTP_USER/SMTP_PASSWORD not configured. Password reset link for %s: %s",
            to_email,
            reset_link,
        )
        print(f"[DEV EMAIL] Password reset link for {to_email}: {reset_link}")
        return False

    await asyncio.to_thread(_send_smtp_sync, to_email, subject, body)
    return True
