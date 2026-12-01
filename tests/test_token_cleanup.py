import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.accounts.models import ActivationToken, Role, User, UserGroup
from app.accounts.token_cleanup import remove_expired_activation_tokens
from app.database import Base


def test_cleanup_removes_only_expired_activation_tokens() -> None:
    async def scenario() -> None:
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with sessions.begin() as session:
                group = UserGroup(name=Role.USER.value)
                session.add(group)
                await session.flush()
                first = User(email="one@example.com", hashed_password="hash", group_id=group.id)
                second = User(email="two@example.com", hashed_password="hash", group_id=group.id)
                session.add_all([first, second])
                await session.flush()
                now = datetime.now(timezone.utc)
                session.add_all([
                    ActivationToken(user_id=first.id, token_digest="expired", expires_at=now - timedelta(hours=1)),
                    ActivationToken(user_id=second.id, token_digest="valid", expires_at=now + timedelta(hours=1)),
                ])
            assert await remove_expired_activation_tokens(sessions) == 1
            async with sessions() as session:
                remaining = list(await session.scalars(select(ActivationToken.token_digest)))
                assert remaining == ["valid"]
            assert await remove_expired_activation_tokens(sessions) == 0
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_scheduled_task_runs_cleanup_and_disposes_engine(monkeypatch) -> None:
    from app import celery_app

    cleanup = AsyncMock(return_value=1)
    dispose = AsyncMock()
    monkeypatch.setattr(celery_app, "remove_expired_activation_tokens", cleanup)
    monkeypatch.setattr(celery_app, "engine", SimpleNamespace(dispose=dispose))

    celery_app.cleanup_activation_tokens.run()

    cleanup.assert_awaited_once_with(celery_app.session_factory)
    dispose.assert_awaited_once()
    schedule = celery_app.celery_app.conf.beat_schedule["remove-expired-activation-tokens"]
    assert schedule["task"] == "accounts.remove_expired_activation_tokens"
