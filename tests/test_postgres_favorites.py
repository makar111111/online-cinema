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
from app.movies.models import Certification, Director, Genre, Movie, Star


@pytest.mark.skipif(
    not os.getenv("TEST_POSTGRES_URL"),
    reason="Set TEST_POSTGRES_URL to run PostgreSQL integration tests",
)
def test_concurrent_favorites_and_password_change_with_postgresql(monkeypatch) -> None:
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
                session.add(Certification(id=1, name="Unspecified"))
                genre = Genre(name="Drama")
                star = Star(name="Jane Actor")
                director = Director(name="Sam Director")
                session.add_all([genre, star, director])
                await session.flush()
                session.add_all([
                    User(
                        email="viewer@example.com", hashed_password=password_hash.hash("CinemaPass2026"),
                        is_active=True, group_id=group.id,
                    ),
                    Movie(
                        name="Film", year=2020, time=100, description="Test film",
                        price=Decimal("4.50"), imdb=7.5, votes=20,
                        genres=[genre], stars=[star], directors=[director],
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
                filtered = await client.get("/api/v1/favorites", headers=headers,
                                            params={"search": "jane actor", "genre_id": genre.id})
                assert [movie["name"] for movie in filtered.json()] == ["Film"]
                result = await client.get("/api/v1/movies", params={"search": "sam director"})
                assert result.json()["total"] == 1
                assert (await client.delete("/api/v1/favorites/1", headers=headers)).status_code == 204

                payload = {"old_password": "CinemaPass2026", "new_password": "CinemaFresh2027"}
                first_change, second_change = await asyncio.gather(
                    client.post("/api/v1/accounts/password/change", headers=headers, json=payload),
                    client.post("/api/v1/accounts/password/change", headers=headers, json=payload),
                )
                statuses = [first_change.status_code, second_change.status_code]
                assert statuses.count(204) == 1
                assert any(code in (400, 401) for code in statuses)
                old_login = await client.post(
                    "/api/v1/accounts/login",
                    json={"email": "viewer@example.com", "password": "CinemaPass2026"},
                )
                assert old_login.status_code == 401
                new_login = await client.post(
                    "/api/v1/accounts/login",
                    json={"email": "viewer@example.com", "password": "CinemaFresh2027"},
                )
                assert new_login.status_code == 200
        finally:
            await engine.dispose()
            async with admin_engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            await admin_engine.dispose()

    asyncio.run(scenario())
