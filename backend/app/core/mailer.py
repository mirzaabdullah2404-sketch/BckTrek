"""Transactional email helpers for account verification and password recovery."""

from email.message import EmailMessage
import html
import logging
import smtplib
from urllib.parse import quote

from app.core.config import get_settings

logger = logging.getLogger(__name__)


def _sanitize_header(value: str) -> str:
    return value.replace("\r", "").replace("\n", "").strip()


def build_frontend_link(path: str, token: str) -> str:
    settings = get_settings()
    clean_path = path if path.startswith("/") else f"/{path}"
    return f"{settings.FRONTEND_BASE_URL.rstrip('/')}{clean_path}?token={quote(token, safe='')}"


def send_transactional_email(
    *,
    to_email: str,
    subject: str,
    text_body: str,
    html_body: str | None = None,
) -> bool:
    """Send an email via configured SMTP, or log safely when SMTP is not configured."""
    settings = get_settings()
    recipient = _sanitize_header(to_email)
    safe_subject = _sanitize_header(subject)

    if not settings.SMTP_HOST:
        domain = recipient.split("@", 1)[-1] if "@" in recipient else "unknown"
        logger.info(
            "SMTP_HOST not configured; skipping email dispatch (subject=%r, domain=%s)",
            safe_subject,
            domain,
        )
        return False

    msg = EmailMessage()
    msg["From"] = _sanitize_header(settings.SMTP_FROM_EMAIL)
    msg["To"] = recipient
    msg["Subject"] = safe_subject
    msg.set_content(text_body)
    if html_body:
        msg.add_alternative(html_body, subtype="html")

    try:
        if settings.SMTP_USE_SSL:
            with smtplib.SMTP_SSL(settings.SMTP_HOST, settings.SMTP_PORT, timeout=10) as client:
                if settings.SMTP_USERNAME and settings.SMTP_PASSWORD:
                    client.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD)
                client.send_message(msg)
        else:
            with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=10) as client:
                if settings.SMTP_USE_TLS:
                    client.starttls()
                if settings.SMTP_USERNAME and settings.SMTP_PASSWORD:
                    client.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD)
                client.send_message(msg)
        return True
    except Exception:
        logger.exception("Failed to send transactional email (subject=%r)", safe_subject)
        return False


def send_verification_email(to_email: str, verify_url: str) -> bool:
    """Send workspace email verification link."""
    safe_url = html.escape(verify_url, quote=True)
    text_body = (
        "Verify your BckTrek email address\n\n"
        "Click the link below to verify your email address:\n"
        f"{verify_url}\n\n"
        "If you did not create a workspace, you can ignore this email.\n"
    )
    html_body = (
        "<p><strong>Verify your BckTrek email address</strong></p>"
        f'<p>Click <a href="{safe_url}">this verification link</a> to confirm your email:</p>'
        f"<p><code>{safe_url}</code></p>"
        "<p>If you did not create a workspace, you can ignore this email.</p>"
    )
    return send_transactional_email(
        to_email=to_email,
        subject="Verify your BckTrek email address",
        text_body=text_body,
        html_body=html_body,
    )


def send_password_reset_email(to_email: str, reset_url: str) -> bool:
    """Send single-use password recovery link."""
    safe_url = html.escape(reset_url, quote=True)
    text_body = (
        "Reset your BckTrek password\n\n"
        "Use the link below to set a new password (this link expires shortly and works once):\n"
        f"{reset_url}\n\n"
        "If you did not request a password reset, you can safely ignore this email.\n"
    )
    html_body = (
        "<p><strong>Reset your BckTrek password</strong></p>"
        "<p>Use the link below to set a new password (it expires shortly and works once):</p>"
        f'<p><a href="{safe_url}">Reset your password</a></p>'
        f"<p><code>{safe_url}</code></p>"
        "<p>If you did not request a password reset, you can safely ignore this email.</p>"
    )
    return send_transactional_email(
        to_email=to_email,
        subject="Reset your BckTrek password",
        text_body=text_body,
        html_body=html_body,
    )
