import asyncio

import httpx
from pwdlib import PasswordHash
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.accounts.models import Role, User, UserGroup
from app.database import Base, get_session
from app.main import app


def test_login_refresh_and_logout(monkeypatch) -> None:
    async def scenario() -> None:
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        sessions = async_sessionmaker(engine, expire_on_commit=False)

        async def test_session():
            async with sessions() as session:
                yield session

        monkeypatch.setitem(app.dependency_overrides, get_session, test_session)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with sessions.begin() as session:
                group = UserGroup(name=Role.USER.value)
                session.add(group)
                await session.flush()
                password = "CinemaPass2026"
                password_digest = PasswordHash.recommended().hash(password)
                session.add_all(
                    [
                        User(
                            email="active@example.com",
                            hashed_password=password_digest,
                            is_active=True,
                            group_id=group.id,
                        ),
                        User(
                            email="pending@example.com",
                            hashed_password=password_digest,
                            is_active=False,
                            group_id=group.id,
                        ),
                    ]
                )

            prefix = "/api/v1/accounts"
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                unverified = await client.post(
                    f"{prefix}/login", json={"email": "pending@example.com", "password": password}
                )
                assert unverified.status_code == 401
                for email, attempt in [
                    ("active@example.com", "WrongPassword2026"),
                    ("missing@example.com", password),
                ]:
                    invalid = await client.post(f"{prefix}/login", json={"email": email, "password": attempt})
                    assert invalid.status_code == 401
                    assert invalid.json() == unverified.json()

                unauthorized = await client.get(f"{prefix}/me")
                assert unauthorized.status_code == 401
                login = await client.post(
                    f"{prefix}/login", json={"email": "Active@example.com", "password": password}
                )
                assert login.status_code == 200, login.text
                first = login.json()
                assert first["token_type"] == "bearer"

                access_headers = {"Authorization": f"Bearer {first['access_token']}"}
                profile = await client.get(f"{prefix}/me", headers=access_headers)
                assert profile.status_code == 200
                assert profile.json()["email"] == "active@example.com"
                assert profile.json()["role"] == "user"
                refresh_as_access = {"Authorization": f"Bearer {first['refresh_token']}"}
                assert (await client.get(f"{prefix}/me", headers=refresh_as_access)).status_code == 401
                bad_bearer = {"Authorization": "Bearer invalid"}
                assert (await client.get(f"{prefix}/me", headers=bad_bearer)).status_code == 401

                wrong_token = await client.post(
                    f"{prefix}/refresh", json={"refresh_token": first["access_token"]}
                )
                assert wrong_token.status_code == 401
                refreshed = await client.post(
                    f"{prefix}/refresh", json={"refresh_token": first["refresh_token"]}
                )
                assert refreshed.status_code == 200, refreshed.text
                second = refreshed.json()
                assert second["refresh_token"] != first["refresh_token"]
                replay = await client.post(
                    f"{prefix}/refresh", json={"refresh_token": first["refresh_token"]}
                )
                assert replay.status_code == 401

                active_headers = {"Authorization": f"Bearer {second['access_token']}"}
                assert (await client.get(f"{prefix}/me", headers=active_headers)).status_code == 200
                logout = await client.post(
                    f"{prefix}/logout", json={"refresh_token": second["refresh_token"]}
                )
                assert logout.status_code == 204
                assert (await client.get(f"{prefix}/me", headers=active_headers)).status_code == 401
                ended = await client.post(
                    f"{prefix}/refresh", json={"refresh_token": second["refresh_token"]}
                )
                assert ended.status_code == 401
        finally:
            await engine.dispose()

    asyncio.run(scenario())
