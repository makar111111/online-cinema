import asyncio

import httpx
from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.accounts.models import Role, User, UserGroup
from app.accounts.sessions import current_user
from app.database import Base, get_session
from app.main import app
from app.movies.models import Certification, Director, Genre, Star


def test_only_moderators_and_admins_manage_movies(monkeypatch) -> None:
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
                groups = [UserGroup(name=role.value) for role in Role]
                session.add_all(groups)
                session.add_all([Certification(id=1, name="Unspecified"), Genre(id=1, name="Drama"),
                                 Star(id=1, name="An Actor"), Director(id=1, name="A Director")])
                await session.flush()
                session.add_all([
                    User(email=f"{group.name}@example.com", hashed_password="hash",
                         is_active=True, group_id=group.id)
                    for group in groups
                ])
            payload = {
                "name": "A Film", "year": 2020, "time": 100,
                "description": "First edition", "price": "5.00", "imdb": 8.0, "votes": 42,
                "genre_ids": [1], "star_ids": [1], "director_ids": [1],
            }
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                assert (await client.post("/api/v1/movies", json=payload)).status_code == 403
                current_id = 2
                created = await client.post("/api/v1/movies", json=payload)
                assert created.status_code == 201, created.text
                movie_id = created.json()["id"]
                assert created.json()["stars"][0]["name"] == "An Actor"
                assert created.json()["genres"][0]["name"] == "Drama"
                assert (await client.post("/api/v1/movies", json={**payload, "genre_ids": [999]})).status_code == 422
                assert (await client.post("/api/v1/movies", json=payload)).status_code == 409
                invalid = await client.post("/api/v1/movies", json={**payload, "price": "-1"})
                assert invalid.status_code == 422
                changed = await client.put(
                    f"/api/v1/movies/{movie_id}", json={**payload, "description": "Updated"}
                )
                assert changed.status_code == 200
                assert changed.json()["description"] == "Updated"
                other = await client.post("/api/v1/movies", json={**payload, "name": "Another Film"})
                assert other.status_code == 201, other.text
                other_id = other.json()["id"]
                duplicate_update = await client.put(f"/api/v1/movies/{other_id}", json=payload)
                assert duplicate_update.status_code == 409, duplicate_update.text
                assert (await client.get(f"/api/v1/movies/{other_id}")).json()["name"] == "Another Film"
                current_id = 3
                assert (await client.delete(f"/api/v1/movies/{movie_id}")).status_code == 204
                assert (await client.get(f"/api/v1/movies/{movie_id}")).status_code == 404
                assert (await client.delete(f"/api/v1/movies/{movie_id}")).status_code == 404
        finally:
            await engine.dispose()

    asyncio.run(scenario())
