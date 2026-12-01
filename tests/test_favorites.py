import asyncio
from decimal import Decimal

import httpx
from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.accounts.models import Role, User, UserGroup
from app.accounts.sessions import current_user
from app.database import Base, get_session
from app.main import app
from app.movies.models import Movie


def test_favorites_are_private_and_unique(monkeypatch) -> None:
    async def scenario() -> None:
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        current_id = 1

        async def test_session():
            async with sessions() as session:
                yield session

        async def test_user(session: AsyncSession = Depends(get_session)):
            return await session.get(User, current_id)

        monkeypatch.setitem(app.dependency_overrides, get_session, test_session)
        monkeypatch.setitem(app.dependency_overrides, current_user, test_user)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with sessions.begin() as session:
                group = UserGroup(name=Role.USER.value)
                session.add(group)
                await session.flush()
                session.add_all([
                    User(email="one@example.com", hashed_password="hash", is_active=True, group_id=group.id),
                    User(email="two@example.com", hashed_password="hash", is_active=True, group_id=group.id),
                    Movie(name="Film", year=2020, time=100, description="A film",
                          price=Decimal("4.50"), imdb=7.5, votes=20),
                    Movie(name="Another Film", year=2021, time=110, description="Space travel",
                          price=Decimal("8.00"), imdb=9.0, votes=10),
                ])
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                assert (await client.post("/api/v1/favorites/1")).status_code == 201
                assert (await client.post("/api/v1/favorites/1")).status_code == 409
                assert (await client.post("/api/v1/favorites/999")).status_code == 404
                mine = await client.get("/api/v1/favorites")
                assert [movie["name"] for movie in mine.json()] == ["Film"]
                assert (await client.post("/api/v1/favorites/2")).status_code == 201
                found = await client.get("/api/v1/favorites", params={"search": "SPACE", "min_imdb": 8})
                assert [movie["name"] for movie in found.json()] == ["Another Film"]
                ordered = await client.get("/api/v1/favorites", params={"sort": "-year"})
                assert [movie["name"] for movie in ordered.json()] == ["Another Film", "Film"]
                filtered = await client.get("/api/v1/favorites", params={"year": 2020})
                assert [movie["name"] for movie in filtered.json()] == ["Film"]
                assert (await client.get("/api/v1/favorites", params={"sort": "unknown"})).status_code == 422
                current_id = 2
                assert (await client.get("/api/v1/favorites")).json() == []
                assert (await client.delete("/api/v1/favorites/1")).status_code == 404
                current_id = 1
                assert (await client.delete("/api/v1/favorites/1")).status_code == 204
                assert (await client.delete("/api/v1/favorites/1")).status_code == 404
        finally:
            await engine.dispose()

    asyncio.run(scenario())
