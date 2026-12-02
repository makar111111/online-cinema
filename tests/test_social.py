import asyncio
import os
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
from fastapi import Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.accounts.models import Role, User, UserGroup
from app.accounts.sessions import current_user
from app.database import Base, get_session
from app.main import app
from app.movies.models import Certification, Favorite, Movie


@pytest.mark.parametrize("backend", ["sqlite", "postgres"])
def test_reactions_comments_and_private_inbox(monkeypatch, backend: str) -> None:
    postgres_url = os.getenv("TEST_POSTGRES_URL") if backend == "postgres" else None
    if backend == "postgres" and postgres_url is None:
        pytest.skip("Set TEST_POSTGRES_URL for PostgreSQL integration")

    async def scenario() -> None:
        schema = f"test_social_{uuid4().hex}"
        admin_engine = create_async_engine(postgres_url) if postgres_url else None
        engine = (
            create_async_engine(postgres_url, connect_args={"server_settings": {"search_path": schema}})
            if postgres_url else create_async_engine("sqlite+aiosqlite:///:memory:")
        )
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        actor_id = 1

        async def test_session():
            async with sessions() as session:
                yield session

        async def test_user(session: AsyncSession = Depends(get_session)):
            return await session.get(User, actor_id)

        monkeypatch.setitem(app.dependency_overrides, get_session, test_session)
        monkeypatch.setitem(app.dependency_overrides, current_user, test_user)
        try:
            if admin_engine is not None:
                async with admin_engine.begin() as conn:
                    await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            async with sessions.begin() as session:
                group = UserGroup(name=Role.USER.value)
                session.add(group)
                session.add(Certification(id=1, name="Unspecified"))
                await session.flush()
                session.add_all([
                    User(email=f"u{i}@example.com", hashed_password="hash", is_active=True, group_id=group.id)
                    for i in range(1, 4)
                ])
                session.add_all([
                    Movie(name=f"Film {i}", year=2020 + i, time=100, description="test",
                          price=Decimal("1.00"), imdb=7.0, votes=1) for i in range(1, 3)
                ])
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
                assert (await c.put("/api/v1/movies/1/reaction", json={"reaction": "like"})).json() == {
                    "likes": 1, "dislikes": 0}
                assert (await c.put("/api/v1/movies/1/reaction", json={"reaction": "dislike"})).json() == {
                    "likes": 0, "dislikes": 1}
                assert (await c.get("/api/v1/movies/1/reactions")).json() == {"likes": 0, "dislikes": 1}
                assert (await c.delete("/api/v1/movies/1/reaction")).status_code == 204
                created = await c.post("/api/v1/movies/1/comments", json={"content": "  hello  "})
                assert created.json()["content"] == "hello"
                actor_id = 2
                reply = await c.post("/api/v1/movies/1/comments", json={"content": "reply", "parent_id": 1})
                assert reply.status_code == 201
                actor_id = 1
                reply_inbox = (await c.get("/api/v1/inbox")).json()
                assert len(reply_inbox) == 1 and reply_inbox[0]["kind"] == "reply"
                actor_id = 3
                assert (await c.post("/api/v1/comments/1/likes")).status_code == 204
                assert (await c.post("/api/v1/comments/1/likes")).status_code == 204
                actor_id = 1
                inbox = (await c.get("/api/v1/inbox", params={"unread_only": True})).json()
                assert len(inbox) == 2 and {n["kind"] for n in inbox} == {"like", "reply"}
                actor_id = 2
                assert (await c.post(f"/api/v1/inbox/{inbox[0]['id']}/read")).status_code == 404
                actor_id = 1
                for notification in inbox:
                    assert (await c.post(f"/api/v1/inbox/{notification['id']}/read")).status_code == 204
                assert (await c.get("/api/v1/inbox", params={"unread_only": True})).json() == []
                actor_id = 2
                assert (await c.get("/api/v1/movies", params={"sort": "-popularity"})).status_code == 200
                async with sessions.begin() as session:
                    session.add_all([Favorite(user_id=2, movie_id=1), Favorite(user_id=2, movie_id=2)])
                favorites = await c.get("/api/v1/favorites", params={"sort": "-popularity"})
                assert [movie["id"] for movie in favorites.json()] == [1, 2]
                wrong_movie = await c.post(
                    "/api/v1/movies/2/comments", json={"content": "wrong film", "parent_id": 1}
                )
                assert wrong_movie.status_code == 422
                if postgres_url:
                    duplicate_writes = await asyncio.gather(*[
                        c.put("/api/v1/movies/2/reaction", json={"reaction": "like"}) for _ in range(2)
                    ])
                    assert all(response.status_code == 200 for response in duplicate_writes)
                    assert (await c.get("/api/v1/movies/2/reactions")).json() == {"likes": 1, "dislikes": 0}
                    ordered = await c.get("/api/v1/movies", params={"sort": "-popularity"})
                    assert ordered.status_code == 200
                    assert [movie["id"] for movie in ordered.json()["items"]] == [2, 1]
        finally:
            app.dependency_overrides.pop(get_session, None)
            app.dependency_overrides.pop(current_user, None)
            await engine.dispose()
            if admin_engine is not None:
                async with admin_engine.begin() as conn:
                    await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
                await admin_engine.dispose()
    asyncio.run(scenario())
