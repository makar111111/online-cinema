import asyncio
import os

from celery import Celery
from celery.schedules import crontab

from app.accounts.token_cleanup import remove_expired_activation_tokens
from app.database import engine, session_factory

celery_app = Celery(
    "online_cinema",
    broker=os.getenv("CELERY_BROKER_URL", "redis://127.0.0.1:6379/0"),
)
celery_app.conf.update(
    timezone="UTC",
    beat_schedule={
        "remove-expired-activation-tokens": {
            "task": "accounts.remove_expired_activation_tokens",
            "schedule": crontab(minute=0, hour="*"),
        },
    },
)


@celery_app.task(name="accounts.remove_expired_activation_tokens", ignore_result=True)
def cleanup_activation_tokens() -> None:
    async def run() -> None:
        try:
            await remove_expired_activation_tokens(session_factory)
        finally:
            await engine.dispose()

    asyncio.run(run())
