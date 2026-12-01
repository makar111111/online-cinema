import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.accounts import email
from app.accounts.models import ActivationToken, Role, User, UserGroup
from app.database import Base, get_session
from app.main import app


@pytest.mark.parametrize(
    "payload",
    [
        {"email": "viewer@example.com"},
        {"email": "invalid", "password": "StrongPassword2026"},
        {"email": "viewer@example.com", "password": "weakpassword"},
    ],
)
def test_registration_rejects_invalid_data_without_returning_password(payload) -> None:
    async def register() -> httpx.Response:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.post(
                "/api/v1/accounts/register",
                json=payload,
            )

    response = asyncio.run(register())

    assert response.status_code == 422
    if "password" in payload:
        assert payload["password"] not in response.text


def test_registration_activation_and_resend(monkeypatch) -> None:
    async def scenario() -> None:
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        activation_messages: list[tuple[str, str]] = []

        def collect_message(message) -> None:
            link = message.get_content().splitlines()[1]
            token = parse_qs(urlsplit(link).fragment)["token"][0]
            activation_messages.append((str(message["To"]), token))

        async def get_test_session():
            async with sessions() as session:
                yield session

        smtp = MagicMock()
        smtp.return_value.__enter__.return_value.send_message.side_effect = collect_message
        monkeypatch.setattr(email.smtplib, "SMTP", smtp)
        monkeypatch.setitem(app.dependency_overrides, get_session, get_test_session)

        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with sessions.begin() as session:
                session.add_all(UserGroup(name=role.value) for role in Role)

            transport = httpx.ASGITransport(app=app)
            prefix = "/api/v1/accounts"
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                payload = {"email": "Viewer@example.com", "password": "CinemaPass2026"}
                registered = await client.post(f"{prefix}/register", json=payload)
                assert registered.status_code == 201, registered.text
                assert registered.json()["email"] == "viewer@example.com"
                assert registered.json()["is_active"] is False
                assert "hashed_password" not in registered.json()
                recipient, initial_token = activation_messages[0]
                assert recipient == "viewer@example.com"
                page = await client.get(f"{prefix}/activate")
                assert page.status_code == 200
                assert page.headers["Cache-Control"] == "no-store"

                duplicate = await client.post(f"{prefix}/register", json=payload)
                assert duplicate.status_code == 409
                assert len(activation_messages) == 1

                async with sessions.begin() as session:
                    user = await session.scalar(select(User))
                    assert user is not None
                    assert user.hashed_password != payload["password"]
                    stored_token = await session.scalar(select(ActivationToken))
                    assert stored_token is not None
                    assert stored_token.token_digest != initial_token
                    await session.execute(
                        update(ActivationToken).values(
                            expires_at=datetime.now(timezone.utc) - timedelta(minutes=1)
                        )
                    )

                expired = await client.post(f"{prefix}/activate", json={"token": initial_token})
                assert expired.status_code == 400
                resent = await client.post(
                    f"{prefix}/activation/resend", json={"email": "viewer@example.com"}
                )
                assert resent.status_code == 202
                assert len(activation_messages) == 2
                new_token = activation_messages[-1][1]
                assert new_token != initial_token

                activated = await client.post(f"{prefix}/activate", json={"token": new_token})
                assert activated.status_code == 204
                reused = await client.post(f"{prefix}/activate", json={"token": new_token})
                assert reused.status_code == 400

            async with sessions() as session:
                user = await session.scalar(select(User))
                assert user is not None and user.is_active
                assert await session.scalar(select(ActivationToken)) is None
        finally:
            await engine.dispose()

    asyncio.run(scenario())
