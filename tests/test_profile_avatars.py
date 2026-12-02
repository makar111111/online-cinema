import asyncio
import io

import httpx
from PIL import Image
from pwdlib import PasswordHash
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.accounts.avatar_storage import get_avatar_storage
from app.accounts.models import Role, User, UserGroup
from app.database import Base, get_session
from app.main import app


class FakeAvatarStorage:
    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}

    def put(self, key: str, body: bytes, content_type: str) -> None:
        self.objects[key] = (body, content_type)

    def get(self, key: str) -> tuple[bytes, str]:
        return self.objects[key]

    def delete(self, key: str) -> None:
        self.objects.pop(key, None)


def png_image() -> bytes:
    image = Image.new("RGB", (4, 4), color="orange")
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def test_avatar_upload_is_validated_private_and_replaced(monkeypatch) -> None:
    async def scenario() -> None:
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        storage = FakeAvatarStorage()

        async def test_session():
            async with sessions() as session:
                yield session

        monkeypatch.setitem(app.dependency_overrides, get_session, test_session)
        monkeypatch.setitem(app.dependency_overrides, get_avatar_storage, lambda: storage)
        try:
            async with engine.begin() as connection:
                await connection.run_sync(Base.metadata.create_all)
            async with sessions.begin() as session:
                group = UserGroup(name=Role.USER.value)
                session.add(group)
                await session.flush()
                hashed = PasswordHash.recommended().hash("CinemaPass2026")
                session.add_all([
                    User(email="owner@example.com", hashed_password=hashed, is_active=True, group_id=group.id),
                    User(email="other@example.com", hashed_password=hashed, is_active=True, group_id=group.id),
                ])
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                owner_login = await client.post(
                    "/api/v1/accounts/login",
                    json={"email": "owner@example.com", "password": "CinemaPass2026"},
                )
                other_login = await client.post(
                    "/api/v1/accounts/login",
                    json={"email": "other@example.com", "password": "CinemaPass2026"},
                )
                owner_headers = {"Authorization": f"Bearer {owner_login.json()['access_token']}"}
                other_headers = {"Authorization": f"Bearer {other_login.json()['access_token']}"}
                route = "/api/v1/accounts/profile/avatar"
                image = png_image()
                unauthenticated = await client.get(route)
                assert unauthenticated.status_code == 401
                wrong_media_type = await client.put(
                    route, headers=owner_headers,
                    files={"file": ("avatar.png", image, "image/jpeg")},
                )
                assert wrong_media_type.status_code == 422
                malformed = await client.put(
                    route, headers=owner_headers,
                    files={"file": ("avatar.png", b"not an image", "image/png")},
                )
                assert malformed.status_code == 422
                first = await client.put(
                    route, headers=owner_headers,
                    files={"file": ("avatar.png", image, "image/png")},
                )
                assert first.status_code == 200, first.text
                assert first.json()["avatar"] == route
                first_key = next(iter(storage.objects))
                profile = await client.get("/api/v1/accounts/profile", headers=owner_headers)
                assert profile.json()["avatar"] == route
                assert (await client.get(route, headers=other_headers)).status_code == 404
                private_image = await client.get(route, headers=owner_headers)
                assert private_image.content == image
                assert private_image.headers["cache-control"] == "private, no-store"
                second = await client.put(
                    route, headers=owner_headers,
                    files={"file": ("avatar.png", image, "image/png")},
                )
                assert second.status_code == 200
                assert first_key not in storage.objects
                assert len(storage.objects) == 1
                round_trip = await client.put(
                    "/api/v1/accounts/profile", headers=owner_headers, json=profile.json()
                )
                assert round_trip.status_code == 200
                assert round_trip.json()["avatar"] == route
                assert (await client.get(route, headers=owner_headers)).status_code == 200
        finally:
            app.dependency_overrides.pop(get_session, None)
            app.dependency_overrides.pop(get_avatar_storage, None)
            await engine.dispose()

    asyncio.run(scenario())
