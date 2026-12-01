import asyncio
from decimal import Decimal

import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base, get_session
from app.main import app
from app.movies.models import Movie


def test_empty_catalog(monkeypatch) -> None:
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
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                response = await client.get("/api/v1/movies")
                assert response.status_code == 200
                assert response.json() == {"items": [], "page": 1, "per_page": 10, "total": 0}
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_movie_pagination_and_detail(monkeypatch) -> None:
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
                session.add_all([
                    Movie(name=f"Film {number}", year=2020, time=100, description="A film",
                          price=Decimal("4.50"), imdb=7.5, votes=20)
                    for number in range(1, 4)
                ])

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                first = await client.get("/api/v1/movies", params={"per_page": 2})
                second = await client.get("/api/v1/movies", params={"per_page": 2, "page": 2})
                assert first.status_code == 200 and second.status_code == 200
                assert first.json()["total"] == 3
                assert [film["name"] for film in first.json()["items"]] == ["Film 1", "Film 2"]
                assert [film["name"] for film in second.json()["items"]] == ["Film 3"]
                detail = await client.get("/api/v1/movies/1")
                assert detail.status_code == 200
                assert detail.json()["description"] == "A film"
                assert detail.json()["price"] == "4.50"
                assert (await client.get("/api/v1/movies/999")).status_code == 404
                assert (await client.get("/api/v1/movies", params={"page": 0})).status_code == 422
                assert (await client.get("/api/v1/movies", params={"per_page": 101})).status_code == 422
        finally:
            await engine.dispose()

    asyncio.run(scenario())
