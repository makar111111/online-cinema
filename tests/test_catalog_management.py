import asyncio

import httpx
from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.accounts.models import Role, User, UserGroup
from app.accounts.sessions import current_user
from app.database import Base, get_session
from app.main import app


def test_catalog_dictionaries_have_moderator_controls(monkeypatch) -> None:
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
                groups = [UserGroup(name=role.value) for role in (Role.USER, Role.MODERATOR)]
                session.add_all(groups)
                await session.flush()
                session.add_all([
                    User(email=f"{group.name}@example.com", hashed_password="hash",
                         is_active=True, group_id=group.id)
                    for group in groups
                ])
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                assert (await client.post("/api/v1/catalog/genres", json={"name": "Drama"})).status_code == 403
                current_id = 2
                for kind, name in (("genres", "Drama"), ("stars", "Actor"),
                                   ("directors", "Director"), ("certifications", "PG-13")):
                    url = f"/api/v1/catalog/{kind}"
                    created = await client.post(url, json={"name": name})
                    assert created.status_code == 201, created.text
                    item_id = created.json()["id"]
                    assert (await client.post(url, json={"name": name})).status_code == 409
                    assert (await client.get(url)).json()[0]["name"] == name
                    assert (await client.get(f"{url}/{item_id}")).json()["name"] == name
                    assert (await client.get(f"{url}/999")).status_code == 404
                    updated = await client.put(f"{url}/{item_id}", json={"name": f"{name} updated"})
                    assert updated.status_code == 200
                    assert updated.json()["name"] == f"{name} updated"
                    if kind != "certifications":
                        assert (await client.delete(f"{url}/{item_id}")).status_code == 204
                        assert (await client.delete(f"{url}/{item_id}")).status_code == 404
                    else:
                        assert (await client.delete(f"{url}/{item_id}")).status_code == 409
                        assert (await client.post(url, json={"name": "A" * 51})).status_code == 422
                assert (await client.get("/api/v1/catalog/unknown")).status_code == 404
        finally:
            await engine.dispose()

    asyncio.run(scenario())
