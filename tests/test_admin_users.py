import asyncio

import httpx
from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.accounts.models import Role, User, UserGroup
from app.accounts.sessions import current_user
from app.database import Base, get_session
from app.main import app


def test_only_admin_can_change_roles_and_activate_users(monkeypatch) -> None:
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
                await session.flush()
                session.add_all([
                    User(email=f"{group.name}@example.com", hashed_password="hash",
                         is_active=True, group_id=group.id)
                    for group in groups
                ])
                session.add(User(email="pending@example.com", hashed_password="hash",
                                 is_active=False, group_id=groups[0].id))
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                role_url = "/api/v1/admin/users/4/role"
                activate_url = "/api/v1/admin/users/4/activate"
                assert (await client.put(role_url, json={"role": "moderator"})).status_code == 403
                current_id = 2
                assert (await client.post(activate_url)).status_code == 403
                current_id = 3
                assert (await client.put(role_url, json={"role": "invalid"})).status_code == 422
                changed = await client.put(role_url, json={"role": "moderator"})
                assert changed.status_code == 200, changed.text
                assert changed.json()["role"] == "moderator"
                activated = await client.post(activate_url)
                assert activated.status_code == 200, activated.text
                assert activated.json()["is_active"] is True
                assert (await client.post("/api/v1/admin/users/999/activate")).status_code == 404
                async with sessions() as session:
                    target = await session.get(User, 4)
                    group = await session.get(UserGroup, target.group_id)
                    assert target.is_active and group.name == Role.MODERATOR.value
        finally:
            await engine.dispose()

    asyncio.run(scenario())
