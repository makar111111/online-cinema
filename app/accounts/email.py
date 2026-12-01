import asyncio
import os
import smtplib
from email.message import EmailMessage
from urllib.parse import urlencode


async def send_activation_email(recipient: str, token: str) -> None:
    public_url = os.getenv("PUBLIC_API_URL", "http://127.0.0.1:8000").rstrip("/")
    link = f"{public_url}/api/v1/accounts/activate#{urlencode({'token': token})}"
    message = EmailMessage()
    message["From"] = os.getenv("SMTP_FROM", "online-cinema@example.com")
    message["To"] = recipient
    message["Subject"] = "Activate your Online Cinema account"
    message.set_content(f"Activate your account using this link within 24 hours:\n{link}\n")
    await asyncio.to_thread(send_message, message)


def send_message(message: EmailMessage) -> None:
    host = os.getenv("SMTP_HOST", "127.0.0.1")
    port = int(os.getenv("SMTP_PORT", "1025"))
    with smtplib.SMTP(host, port, timeout=6) as server:
        server.send_message(message)
