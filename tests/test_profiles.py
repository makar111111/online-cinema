import asyncio
from datetime import date

import httpx
from pwdlib import PasswordHash
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.accounts.models import Role, User, UserGroup
from app.database import Base, get_session
from app.main import app


def test_user_profile_is_private_and_can_be_updated(monkeypatch) -> None:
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
                hashed = PasswordHash.recommended().hash("CinemaPass2026")
                session.add_all([
                    User(email="one@example.com", hashed_password=hashed, is_active=True, group_id=group.id),
                    User(email="two@example.com", hashed_password=hashed, is_active=True, group_id=group.id),
                ])
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                first_login = await client.post(
                    "/api/v1/accounts/login",
                    json={"email": "one@example.com", "password": "CinemaPass2026"},
                )
                second_login = await client.post(
                    "/api/v1/accounts/login",
                    json={"email": "two@example.com", "password": "CinemaPass2026"},
                )
                first_headers = {"Authorization": f"Bearer {first_login.json()['access_token']}"}
                second_headers = {"Authorization": f"Bearer {second_login.json()['access_token']}"}
                endpoint = "/api/v1/accounts/profile"
                assert (await client.get(endpoint)).status_code == 401
                assert (await client.get(endpoint, headers=first_headers)).status_code == 404
                profile = {
                    "first_name": "Alex",
                    "last_name": "Viewer",
                    "avatar": "avatars/example.png",
                    "gender": "MAN",
                    "date_of_birth": date(1990, 5, 10).isoformat(),
                    "info": "I like films.",
                }
                saved = await client.put(endpoint, headers=first_headers, json=profile)
                assert saved.status_code == 200, saved.text
                assert saved.json()["first_name"] == "Alex"
                assert saved.json()["gender"] == "MAN"
                assert (await client.get(endpoint, headers=second_headers)).status_code == 404
                updated = await client.put(
                    endpoint, headers=first_headers, json={**profile, "first_name": "Max"}
                )
                assert updated.status_code == 200
                assert updated.json()["id"] == saved.json()["id"]
                assert (await client.get(endpoint, headers=first_headers)).json()["first_name"] == "Max"
                invalid = await client.put(
                    endpoint, headers=first_headers, json={**profile, "gender": "INVALID"}
                )
                assert invalid.status_code == 422
        finally:
            await engine.dispose()

    asyncio.run(scenario())
