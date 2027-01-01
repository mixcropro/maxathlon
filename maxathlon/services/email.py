"""Outgoing email (verification and password reset).

Backends (EMAIL_BACKEND):
- "console" (default outside production): prints the message; nothing is sent.
- "smtp": any mail provider (SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD; STARTTLS).
- "resend": Resend API (RESEND_API_KEY).
Production refuses to start sending with the console backend.

Links are built from PUBLIC_BASE_URL (never from the request's Host header), so an attacker
can't make the app email a link pointing to their own site.
"""

import os
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage

import httpx

from maxathlon.security import is_production


@dataclass(frozen=True, slots=True)
class Mail:
    to: str
    subject: str
    text: str


# Messages captured by the console backend (useful for development and tests).
OUTBOX: list[Mail] = []


class EmailError(RuntimeError):
    pass


class EmailNotConfigured(EmailError):
    pass


class EmailDeliveryError(EmailError):
    pass


def public_base_url(fallback: str = "http://127.0.0.1:8000") -> str:
    url = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")
    if not url:
        if is_production():
            raise EmailNotConfigured("PUBLIC_BASE_URL must be set in production")
        return fallback.rstrip("/")
    return url


def send(mail: Mail) -> None:
    backend = os.environ.get("EMAIL_BACKEND", "smtp" if is_production() else "console")
    sender = os.environ.get("EMAIL_FROM", "Maxathlon <no-reply@localhost>")
    if backend == "console":
        if is_production():
            raise EmailNotConfigured("Configure EMAIL_BACKEND=smtp or resend in production")
        OUTBOX.append(mail)
        print(f"[email to {mail.to}] {mail.subject}\n{mail.text}\n", flush=True)
        return
    if backend == "resend":
        key = os.environ.get("RESEND_API_KEY", "")
        if not key:
            raise EmailNotConfigured("RESEND_API_KEY is missing")
        try:
            resp = httpx.post(
                "https://api.resend.com/emails",
                headers={"Authorization": f"Bearer {key}"},
                json={"from": sender, "to": [mail.to], "subject": mail.subject, "text": mail.text},
                timeout=15,
            )
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise EmailDeliveryError("Could not send email; check email configuration.") from exc
        return
    host = os.environ.get("SMTP_HOST", "")
    if not host:
        raise EmailNotConfigured("SMTP_HOST is missing")
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = sender, mail.to, mail.subject
    msg.set_content(mail.text)
    try:
        port = int(os.environ.get("SMTP_PORT", "587"))
        with smtplib.SMTP(host, port, timeout=15) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            user = os.environ.get("SMTP_USER", "")
            if user:
                smtp.login(user, os.environ.get("SMTP_PASSWORD", ""))
            smtp.send_message(msg)
    except (smtplib.SMTPException, OSError, ValueError) as exc:
        raise EmailDeliveryError("Could not send email; check email configuration.") from exc
