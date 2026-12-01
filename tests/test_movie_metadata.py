import asyncio
from decimal import Decimal

import httpx
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.accounts.models import Role, User, UserGroup
from app.database import Base, get_session
from app.main import app
from app.movies.models import Certification, Director, Genre, Movie, Star


def test_movie_metadata_and_search_by_person(monkeypatch) -> None:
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
                genre = Genre(name="Drama")
                star = Star(name="Jane Actor")
                director = Director(name="Sam Director")
                cert = Certification(name="PG-13")
                session.add_all([genre, star, director, cert])
                await session.flush()
                movie = Movie(name="Cinema", year=2020, time=100, description="A film",
                              price=Decimal("4.50"), imdb=7.5, votes=20,
                              certification_id=cert.id, genres=[genre], stars=[star], directors=[director])
                session.add(movie)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                detail = await client.get("/api/v1/movies/1")
                assert detail.status_code == 200
                assert detail.json()["genres"][0]["name"] == "Drama"
                assert detail.json()["certification"]["name"] == "PG-13"
                for name in ("jane actor", "sam director"):
                    result = await client.get("/api/v1/movies", params={"search": name})
                    assert [item["name"] for item in result.json()["items"]] == ["Cinema"]
                assert (await client.get("/api/v1/catalog/genres")).json()[0]["movie_count"] == 1
                assert (await client.get("/api/v1/movies", params={"genre_id": 1})).json()["total"] == 1
                assert (await client.get("/api/v1/movies", params={"genre_id": 999})).json()["total"] == 0
        finally:
            await engine.dispose()

    asyncio.run(scenario())
