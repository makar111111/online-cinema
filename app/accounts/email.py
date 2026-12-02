import asyncio
import logging
import os
import smtplib
from decimal import Decimal
from email.message import EmailMessage
from urllib.parse import urlencode

logger = logging.getLogger(__name__)


async def send_payment_success_email(recipient: str, order_id: int, total: Decimal) -> None:
    message = EmailMessage()
    message["From"] = os.getenv("SMTP_FROM", "online-cinema@example.com")
    message["To"] = recipient
    message["Subject"] = "Your Online Cinema purchase is ready"
    message.set_content(f"Payment for order #{order_id} succeeded. Total: USD {total:.2f}.\n")
    try:
        await asyncio.to_thread(send_message, message)
    except (OSError, smtplib.SMTPException):
        logger.warning("Could not deliver a payment success email")


async def send_activation_email(recipient: str, token: str) -> None:
    await send_account_link(
        recipient,
        token,
        "activate",
        "Activate your Online Cinema account",
        "Activate your account using this link within 24 hours:",
    )


async def send_password_reset_email(recipient: str, token: str) -> None:
    try:
        await send_account_link(
            recipient,
            token,
            "password/reset",
            "Reset your Online Cinema password",
            "Set a new password using this link within one hour:",
        )
    except (OSError, smtplib.SMTPException):
        logger.warning("Could not deliver a password reset email")


async def send_account_link(recipient: str, token: str, path: str, subject: str, instruction: str) -> None:
    public_url = os.getenv("PUBLIC_API_URL", "http://127.0.0.1:8000").rstrip("/")
    link = f"{public_url}/api/v1/accounts/{path}#{urlencode({'token': token})}"
    message = EmailMessage()
    message["From"] = os.getenv("SMTP_FROM", "online-cinema@example.com")
    message["To"] = recipient
    message["Subject"] = subject
    message.set_content(f"{instruction}\n{link}\n")
    await asyncio.to_thread(send_message, message)


def send_message(message: EmailMessage) -> None:
    host = os.getenv("SMTP_HOST", "127.0.0.1")
    port = int(os.getenv("SMTP_PORT", "1025"))
    with smtplib.SMTP(host, port, timeout=6) as server:
        server.send_message(message)
