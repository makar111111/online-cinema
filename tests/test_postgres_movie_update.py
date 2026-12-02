import asyncio
import os
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.accounts.models import Role, User, UserGroup
from app.accounts.security import password_hash
from app.database import Base, get_session
from app.main import app
from app.movies.models import Certification


@pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="Set TEST_POSTGRES_URL for PostgreSQL integration")
def test_duplicate_movie_update_returns_conflict_with_postgresql(monkeypatch) -> None:
    async def scenario() -> None:
        url = os.environ["TEST_POSTGRES_URL"]
        schema = f"test_movie_update_{uuid4().hex}"
        admin_engine = create_async_engine(url)
        engine = create_async_engine(url, connect_args={"server_settings": {"search_path": schema}})
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        created_schema = False

        async def test_session():
            async with sessions() as session:
                yield session

        monkeypatch.setitem(app.dependency_overrides, get_session, test_session)
        try:
            async with admin_engine.begin() as connection:
                await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            created_schema = True
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with sessions.begin() as session:
                group = UserGroup(name=Role.MODERATOR.value)
                session.add_all([group, Certification(id=1, name="Unspecified")])
                await session.flush()
                session.add(User(email="moderator@example.com", hashed_password=password_hash.hash("CinemaPass2026"),
                                 is_active=True, group_id=group.id))
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                login = await client.post("/api/v1/accounts/login", json={
                    "email": "moderator@example.com", "password": "CinemaPass2026"
                })
                assert login.status_code == 200
                headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
                payload = {"name": "First", "year": 2020, "time": 100, "description": "Film",
                           "price": "5.00", "imdb": 8.0, "votes": 1}
                assert (await client.post("/api/v1/movies", json=payload, headers=headers)).status_code == 201
                second = await client.post("/api/v1/movies", json={**payload, "name": "Second"}, headers=headers)
                assert second.status_code == 201
                movie_id = second.json()["id"]
                result = await client.put(f"/api/v1/movies/{movie_id}", json=payload, headers=headers)
                assert result.status_code == 409, result.text
                assert (await client.get(f"/api/v1/movies/{movie_id}")).json()["name"] == "Second"
        finally:
            await engine.dispose()
            if created_schema:
                async with admin_engine.begin() as connection:
                    await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
            await admin_engine.dispose()

    asyncio.run(scenario())
