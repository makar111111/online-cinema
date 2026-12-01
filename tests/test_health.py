import asyncio

import httpx
import pytest

from app import database, main


async def get(path: str) -> httpx.Response:
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get(path)


def test_health_endpoint_reports_that_the_api_is_running():
    response = asyncio.run(get("/health"))

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.parametrize("database_available,expected_status", [(True, 200), (False, 503)])
def test_readiness_reflects_database_availability(monkeypatch, database_available, expected_status):
    async def database_is_ready() -> bool:
        return database_available

    monkeypatch.setattr(main, "database_is_ready", database_is_ready, raising=False)

    response = asyncio.run(get("/ready"))

    assert response.status_code == expected_status


def test_readiness_handles_refused_database_connection(monkeypatch):
    def refuse_connection(_engine):
        raise ConnectionRefusedError("PostgreSQL did not accept the connection")

    monkeypatch.setattr(type(database.engine), "connect", refuse_connection)

    response = asyncio.run(get("/ready"))

    assert response.status_code == 503
