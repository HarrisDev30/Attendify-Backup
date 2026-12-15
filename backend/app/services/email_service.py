"""Lightweight async email helper (HTTPS Brevo/Resend -> Gmail SMTP -> dev console)."""

from __future__ import annotations

import asyncio
import logging
import smtplib
from email.message import EmailMessage

import httpx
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


async def _send_via_brevo(to_email: str, subject: str, body_text: str) -> None:
    sender_email = settings.smtp_from_email or settings.smtp_user or "noreply@attendify.edu"
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            "https://api.brevo.com/v3/smtp/email",
            headers={
                "api-key": settings.brevo_api_key or "",
                "Content-Type": "application/json",
            },
            json={
                "sender": {"name": "Attendify", "email": sender_email},
                "to": [{"email": to_email}],
                "subject": subject,
                "textContent": body_text,
            },
        )
        resp.raise_for_status()


async def _send_via_resend(to_email: str, subject: str, body_text: str) -> None:
    sender_email = settings.smtp_from_email or "Attendify <onboarding@resend.dev>"
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.post(
            "https://api.resend.com/emails",
            headers={
                "Authorization": f"Bearer {settings.resend_api_key}",
                "Content-Type": "application/json",
            },
            json={
                "from": sender_email,
                "to": [to_email],
                "subject": subject,
                "text": body_text,
            },
        )
        resp.raise_for_status()


async def send_password_reset_email(to_email: str, reset_link: str) -> bool:
    """Send password reset confirmation link via HTTPS API, SMTP, or dev console fallback."""
    subject = "Attendify — Password Reset Confirmation"
    body = (
        "Hello,\n\n"
        "We received a request to reset your Attendify password.\n"
        "Click the link below to set a new password (expires in 15 minutes):\n\n"
        f"{reset_link}\n\n"
        "If you did not request this, you can safely ignore this email.\n"
    )

    if settings.brevo_api_key:
        await _send_via_brevo(to_email, subject, body)
        return True

    if settings.resend_api_key:
        await _send_via_resend(to_email, subject, body)
        return True

    if settings.smtp_user and settings.smtp_password:
        await asyncio.to_thread(_send_smtp_sync, to_email, subject, body)
        return True

    logger.warning(
        "No email provider configured. Password reset link for %s: %s",
        to_email,
        reset_link,
    )
    print(f"[DEV EMAIL] Password reset link for {to_email}: {reset_link}")
    return False
