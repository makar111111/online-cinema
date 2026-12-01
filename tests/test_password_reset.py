import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlsplit

import httpx
from pwdlib import PasswordHash
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.accounts import email
from app.accounts.models import PasswordResetToken, Role, User, UserGroup
from app.database import Base, get_session
from app.main import app


def test_password_reset_revokes_old_password_and_sessions(monkeypatch) -> None:
    async def scenario() -> None:
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        sent_tokens: list[str] = []

        def capture_message(message) -> None:
            link = message.get_content().splitlines()[1]
            sent_tokens.append(parse_qs(urlsplit(link).fragment)["token"][0])

        smtp = MagicMock()
        smtp.return_value.__enter__.return_value.send_message.side_effect = capture_message
        monkeypatch.setattr(email.smtplib, "SMTP", smtp)

        async def test_session():
            async with sessions() as session:
                yield session

        monkeypatch.setitem(app.dependency_overrides, get_session, test_session)
        old_password = "CinemaPass2026"
        new_password = "NewCinemaPass2027"
        credentials = {"email": "viewer@example.com", "password": old_password}
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with sessions.begin() as session:
                group = UserGroup(name=Role.USER.value)
                session.add(group)
                await session.flush()
                digest = PasswordHash.recommended().hash(old_password)
                session.add_all(
                    [
                        User(email=credentials["email"], hashed_password=digest, is_active=True, group_id=group.id),
                        User(email="pending@example.com", hashed_password=digest, is_active=False, group_id=group.id),
                    ]
                )

            transport = httpx.ASGITransport(app=app)
            prefix = "/api/v1/accounts"
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                signed_in = await client.post(f"{prefix}/login", json=credentials)
                assert signed_in.status_code == 200
                prior_session = signed_in.json()
                for address in ("missing@example.com", "pending@example.com", credentials["email"]):
                    requested = await client.post(f"{prefix}/password/reset/request", json={"email": address})
                    assert requested.status_code == 202
                    assert requested.content == b""
                assert len(sent_tokens) == 1
                async with sessions.begin() as session:
                    stored = await session.scalar(select(PasswordResetToken))
                    assert stored is not None
                    assert stored.token_digest != sent_tokens[0]
                    stored.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
                expired = await client.post(
                    f"{prefix}/password/reset",
                    json={"token": sent_tokens[0], "new_password": new_password},
                )
                assert expired.status_code == 400
                requested_again = await client.post(
                    f"{prefix}/password/reset/request", json={"email": credentials["email"]}
                )
                assert requested_again.status_code == 202
                assert len(sent_tokens) == 2 and sent_tokens[0] != sent_tokens[1]

                page = await client.get(f"{prefix}/password/reset")
                assert page.status_code == 200
                assert page.headers["Cache-Control"] == "no-store"
                token_body = {"token": sent_tokens[1], "new_password": new_password}
                weak = await client.post(f"{prefix}/password/reset", json={**token_body, "new_password": "weak"})
                assert weak.status_code == 422
                assert sent_tokens[1] not in weak.text
                confirmed = await client.post(f"{prefix}/password/reset", json=token_body)
                assert confirmed.status_code == 204
                repeated = await client.post(f"{prefix}/password/reset", json=token_body)
                assert repeated.status_code == 400

                old_auth = {"Authorization": f"Bearer {prior_session['access_token']}"}
                assert (await client.get(f"{prefix}/me", headers=old_auth)).status_code == 401
                old_refresh = await client.post(
                    f"{prefix}/refresh", json={"refresh_token": prior_session["refresh_token"]}
                )
                assert old_refresh.status_code == 401
                assert (await client.post(f"{prefix}/login", json=credentials)).status_code == 401
                updated = await client.post(f"{prefix}/login", json={**credentials, "password": new_password})
                assert updated.status_code == 200
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_change_password_checks_old_password_and_revokes_sessions(monkeypatch) -> None:
    async def scenario() -> None:
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        sessions = async_sessionmaker(engine, expire_on_commit=False)

        async def test_session():
            async with sessions() as session:
                yield session

        monkeypatch.setitem(app.dependency_overrides, get_session, test_session)
        email_address = "viewer@example.com"
        original_password = "CinemaPass2026"
        replacement_password = "CinemaFresh2027"
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with sessions.begin() as session:
                group = UserGroup(name=Role.USER.value)
                session.add(group)
                await session.flush()
                session.add(User(
                    email=email_address,
                    hashed_password=PasswordHash.recommended().hash(original_password),
                    is_active=True,
                    group_id=group.id,
                ))
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                login = await client.post(
                    "/api/v1/accounts/login",
                    json={"email": email_address, "password": original_password},
                )
                headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
                endpoint = "/api/v1/accounts/password/change"
                payload = {"old_password": original_password, "new_password": replacement_password}
                assert (await client.post(endpoint, json=payload)).status_code == 401
                wrong = await client.post(
                    endpoint, headers=headers, json={**payload, "old_password": "WrongPassword2026"}
                )
                assert wrong.status_code == 400
                weak = await client.post(endpoint, headers=headers, json={**payload, "new_password": "weak"})
                assert weak.status_code == 422
                assert (await client.get("/api/v1/accounts/me", headers=headers)).status_code == 200
                changed = await client.post(endpoint, headers=headers, json=payload)
                assert changed.status_code == 204
                assert (await client.get("/api/v1/accounts/me", headers=headers)).status_code == 401
                old_login = await client.post(
                    "/api/v1/accounts/login",
                    json={"email": email_address, "password": original_password},
                )
                assert old_login.status_code == 401
                new_login = await client.post(
                    "/api/v1/accounts/login",
                    json={"email": email_address, "password": replacement_password},
                )
                assert new_login.status_code == 200
        finally:
            await engine.dispose()

    asyncio.run(scenario())
