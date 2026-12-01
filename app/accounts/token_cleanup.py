from typing import Any, cast

from sqlalchemy import CursorResult, delete, func
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.accounts.models import ActivationToken


async def remove_expired_activation_tokens(sessions: async_sessionmaker[AsyncSession]) -> int:
    async with sessions.begin() as session:
        result = await session.execute(
            delete(ActivationToken).where(ActivationToken.expires_at <= func.now())
        )
        return cast(CursorResult[Any], result).rowcount
