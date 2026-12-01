import asyncio
import os
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.accounts.models import Role, User, UserGroup
from app.accounts.security import password_hash
from app.database import Base, get_session
from app.main import app
from app.movies.models import Movie


@pytest.mark.skipif(
    not os.getenv("TEST_POSTGRES_URL"),
    reason="Set TEST_POSTGRES_URL to run PostgreSQL integration tests",
)
def test_concurrent_favorites_with_real_postgresql(monkeypatch) -> None:
    async def scenario() -> None:
        url = os.environ["TEST_POSTGRES_URL"]
        schema = f"test_favorites_{uuid4().hex}"
        admin_engine = create_async_engine(url)
        engine = create_async_engine(url, connect_args={"server_settings": {"search_path": schema}})
        sessions = async_sessionmaker(engine, expire_on_commit=False)

        async def test_session():
            async with sessions() as session:
                yield session

        monkeypatch.setitem(app.dependency_overrides, get_session, test_session)
        try:
            async with admin_engine.begin() as connection:
                await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with sessions.begin() as session:
                group = UserGroup(name=Role.USER.value)
                session.add(group)
                await session.flush()
                session.add_all([
                    User(
                        email="viewer@example.com", hashed_password=password_hash.hash("CinemaPass2026"),
                        is_active=True, group_id=group.id,
                    ),
                    Movie(
                        name="Film", year=2020, time=100, description="Test film",
                        price=Decimal("4.50"), imdb=7.5, votes=20,
                    ),
                ])

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                login = await client.post(
                    "/api/v1/accounts/login",
                    json={"email": "viewer@example.com", "password": "CinemaPass2026"},
                )
                assert login.status_code == 200
                headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
                first, second = await asyncio.gather(
                    client.post("/api/v1/favorites/1", headers=headers),
                    client.post("/api/v1/favorites/1", headers=headers),
                )
                assert sorted([first.status_code, second.status_code]) == [201, 409]
                duplicate = await client.post("/api/v1/favorites/1", headers=headers)
                assert duplicate.status_code == 409
                favorites = await client.get("/api/v1/favorites", headers=headers)
                assert [movie["name"] for movie in favorites.json()] == ["Film"]
                assert (await client.delete("/api/v1/favorites/1", headers=headers)).status_code == 204
        finally:
            await engine.dispose()
            async with admin_engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            await admin_engine.dispose()

    asyncio.run(scenario())
