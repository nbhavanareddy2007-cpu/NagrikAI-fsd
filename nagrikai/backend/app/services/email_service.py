from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage
from typing import Dict

from app.config import get_settings

logger = logging.getLogger("nagrikai.email")


def is_smtp_configured() -> bool:
    settings = get_settings()
    return bool(
        settings.smtp_host.strip()
        and settings.smtp_user.strip()
        and settings.smtp_pass.strip()
    )


def send_reminder_email(
    to: str,
    full_name: str,
    title: str,
    document_label: str,
    deadline_date: str,
    notes: str = "",
) -> Dict[str, str]:
    settings = get_settings()
    # A line break in a header raises an error (and could inject headers): flatten them.
    title = " ".join(str(title).split())
    subject = f"NagrikAI Reminder: {title}"
    lines = [
        f"Hello {full_name},",
        "",
        "This is your scheduled NagrikAI reminder (Asia/Kolkata):",
        f"Task: {title}",
        f"Document: {document_label}",
        f"Deadline Date: {deadline_date}",
    ]
    if notes:
        lines.append(f"Notes: {notes}")
    lines.extend(
        [
            "",
            "Please verify any payment or response action directly on the official government portal.",
        ]
    )
    body = "\n".join(lines)

    if not is_smtp_configured():
        logger.info("[Email Preview] To=%s | Subject=%s", to, subject)
        return {
            "status": "preview_logged",
            "note": "SMTP not configured; reminder notification logged.",
        }

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.smtp_from.strip() or settings.smtp_user.strip()
    msg["To"] = to
    msg.set_content(body)

    try:
        if settings.smtp_port == 465:
            with smtplib.SMTP_SSL(settings.smtp_host.strip(), settings.smtp_port, timeout=15) as server:
                server.login(settings.smtp_user.strip(), settings.smtp_pass.strip())
                server.send_message(msg)
        else:
            with smtplib.SMTP(settings.smtp_host.strip(), settings.smtp_port, timeout=15) as server:
                if settings.smtp_use_tls:
                    server.starttls()
                server.login(settings.smtp_user.strip(), settings.smtp_pass.strip())
                server.send_message(msg)
        return {"status": "sent", "note": "Delivered via SMTP."}
    except Exception as exc:
        logger.warning("SMTP reminder send failed for %s: %s", to, exc)
        return {"status": "failed", "note": str(exc)}


def send_auth_code_email(
    to: str, full_name: str, verification_code: str, purpose: str
) -> None:
    settings = get_settings()
    if not is_smtp_configured():
        raise RuntimeError("Email verification requires SMTP settings.")

    if purpose == "email_verification":
        subject = "Verify your NagrikAI email"
        action = "verify your email address"
    elif purpose == "password_reset":
        subject = "Reset your NagrikAI password"
        action = "reset your password"
    else:
        raise ValueError("Unsupported email verification purpose.")

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.smtp_from.strip() or settings.smtp_user.strip()
    msg["To"] = to
    msg.set_content(
        f"Hello {full_name},\n\n"
        f"Use this code to {action}: {verification_code}\n\n"
        "This code expires in 15 minutes. If you did not request this, you can ignore this email."
    )

    try:
        if settings.smtp_port == 465:
            with smtplib.SMTP_SSL(
                settings.smtp_host.strip(), settings.smtp_port, timeout=15
            ) as server:
                server.login(settings.smtp_user.strip(), settings.smtp_pass.strip())
                server.send_message(msg)
        else:
            with smtplib.SMTP(
                settings.smtp_host.strip(), settings.smtp_port, timeout=15
            ) as server:
                if settings.smtp_use_tls:
                    server.starttls()
                server.login(settings.smtp_user.strip(), settings.smtp_pass.strip())
                server.send_message(msg)
    except (OSError, smtplib.SMTPException) as exc:
        logger.warning("SMTP auth message delivery failed: %s", exc)
        raise RuntimeError("Could not deliver the requested authentication email.") from exc
