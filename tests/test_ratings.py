import asyncio
from decimal import Decimal

import httpx
from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.accounts.models import Role, User, UserGroup
from app.accounts.sessions import current_user
from app.database import Base, get_session
from app.main import app
from app.movies.models import Movie


def test_ratings_create_update_and_summary(monkeypatch) -> None:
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
                ])

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                url = "/api/v1/movies/1/rating"
                empty = await client.get(url)
                assert empty.json() == {"count": 0, "average": None}
                assert (await client.put(url, json={"score": 8})).status_code == 200
                assert (await client.put(url, json={"score": 6})).status_code == 200
                current_id = 2
                assert (await client.put(url, json={"score": 10})).status_code == 200
                summary = await client.get(url)
                assert summary.json() == {"count": 2, "average": 8.0}
                assert (await client.put(url, json={"score": 11})).status_code == 422
                assert (await client.put("/api/v1/movies/999/rating", json={"score": 5})).status_code == 404
        finally:
            await engine.dispose()

    asyncio.run(scenario())
