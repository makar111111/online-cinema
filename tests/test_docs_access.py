import asyncio

import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.accounts.models import Role, User, UserGroup
from app.accounts.security import password_hash
from app.database import Base, get_session
from app.main import app


def test_api_docs_require_an_active_account(monkeypatch) -> None:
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
                hashed = password_hash.hash("CinemaPass2026")
                session.add_all([
                    User(email="active@example.com", hashed_password=hashed, is_active=True, group_id=group.id),
                    User(email="inactive@example.com", hashed_password=hashed, is_active=False, group_id=group.id),
                ])
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                for path in ("/docs", "/redoc", "/openapi.json"):
                    denied = await client.get(path)
                    assert denied.status_code == 401
                    assert denied.headers["www-authenticate"].startswith("Basic")
                    assert (await client.get(path, auth=("active@example.com", "wrong"))).status_code == 401
                    assert (await client.get(path, auth=("unknown@example.com", "CinemaPass2026"))).status_code == 401
                    assert (await client.get(path, auth=("inactive@example.com", "CinemaPass2026"))).status_code == 401
                    assert (await client.get(path, auth=("active@example.com", "CinemaPass2026"))).status_code == 200
                schema = await client.get("/openapi.json", auth=("active@example.com", "CinemaPass2026"))
                assert "/api/v1/movies" in schema.json()["paths"]
        finally:
            await engine.dispose()

    asyncio.run(scenario())
