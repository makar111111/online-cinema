import asyncio
import io
import logging
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import Response
from PIL import Image, UnidentifiedImageError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounts.avatar_storage import AvatarStorage, get_avatar_storage
from app.accounts.models import User, UserProfile
from app.accounts.schemas import ProfileInput, ProfileResponse
from app.accounts.sessions import AuthenticatedUser
from app.database import get_session

router = APIRouter(prefix="/api/v1/accounts/profile", tags=["profiles"])
Session = Annotated[AsyncSession, Depends(get_session)]
Storage = Annotated[AvatarStorage, Depends(get_avatar_storage)]
AVATAR_URL = "/api/v1/accounts/profile/avatar"
MAX_AVATAR_BYTES = 5 * 1024 * 1024
MAX_AVATAR_PIXELS = 20_000_000
AVATAR_FORMATS = {
    "JPEG": ("image/jpeg", "jpg"),
    "PNG": ("image/png", "png"),
    "WEBP": ("image/webp", "webp"),
}
logger = logging.getLogger(__name__)


def inspect_avatar(data: bytes, declared_type: str | None) -> tuple[str, str]:
    if len(data) > MAX_AVATAR_BYTES:
        raise HTTPException(status_code=413, detail="Avatar must be 5 MiB or smaller")
    try:
        with Image.open(io.BytesIO(data)) as image:
            image_format = image.format
            width, height = image.size
            if width * height > MAX_AVATAR_PIXELS:
                raise HTTPException(status_code=422, detail="Avatar image dimensions are too large")
            image.verify()
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError):
        raise HTTPException(status_code=422, detail="Upload a valid JPEG, PNG, or WebP image") from None
    if image_format not in AVATAR_FORMATS:
        raise HTTPException(status_code=422, detail="Upload a valid JPEG, PNG, or WebP image")
    content_type, _extension = AVATAR_FORMATS[image_format]
    if declared_type != content_type:
        raise HTTPException(status_code=422, detail="Image content does not match its media type")
    return content_type, AVATAR_FORMATS[image_format][1]


def profile_response(profile: UserProfile) -> ProfileResponse:
    result = ProfileResponse.model_validate(profile)
    if profile.avatar_object_key:
        result.avatar = AVATAR_URL
    return result


async def delete_object(storage: AvatarStorage, key: str) -> None:
    try:
        await asyncio.to_thread(storage.delete, key)
    except Exception:
        logger.exception("Could not remove obsolete profile avatar object")


@router.get("", responses={404: {"description": "Profile not found"}})
async def get_profile(user: AuthenticatedUser, session: Session) -> ProfileResponse:
    """Return the current user's profile. Uploaded avatars use the authenticated avatar URL."""
    profile = await session.scalar(select(UserProfile).where(UserProfile.user_id == user.id))
    if profile is None:
        raise HTTPException(status_code=404, detail="Profile not found")
    return profile_response(profile)


@router.put("")
async def save_profile(
    payload: ProfileInput, user: AuthenticatedUser, session: Session
) -> ProfileResponse:
    """Create or replace the current user's optional profile details."""
    user_id = user.id
    await session.scalar(select(User.id).where(User.id == user_id).with_for_update())
    profile = await session.scalar(select(UserProfile).where(UserProfile.user_id == user_id))
    if profile is None:
        profile = UserProfile(user_id=user_id)
        session.add(profile)
        old_key = None
    else:
        old_key = profile.avatar_object_key
    keep_uploaded_avatar = payload.avatar == AVATAR_URL and old_key is not None
    for name, value in payload.model_dump().items():
        setattr(profile, name, value)
    if not keep_uploaded_avatar:
        profile.avatar_object_key = None
    await session.flush()
    response = profile_response(profile)
    await session.commit()
    if old_key and not keep_uploaded_avatar:
        try:
            await delete_object(get_avatar_storage(), old_key)
        except Exception:
            logger.exception("Could not initialize storage to remove obsolete profile avatar")
    return response


@router.put(
    "/avatar",
    responses={
        401: {"description": "Authentication required"},
        413: {"description": "Image exceeds 5 MiB"},
        422: {"description": "Unsupported or invalid image"},
        503: {"description": "Avatar storage is unavailable"},
    },
)
async def upload_avatar(
    user: AuthenticatedUser,
    session: Session,
    storage: Storage,
    file: Annotated[UploadFile, File(description="JPEG, PNG, or WebP image; up to 5 MiB")],
) -> ProfileResponse:
    """Upload or replace the authenticated user's private profile avatar."""
    data = await file.read(MAX_AVATAR_BYTES + 1)
    content_type, extension = inspect_avatar(data, file.content_type)
    key = f"avatars/{user.id}/{uuid4().hex}.{extension}"
    try:
        await asyncio.to_thread(storage.put, key, data, content_type)
    except Exception:
        logger.exception("Could not store profile avatar")
        raise HTTPException(
            status_code=503, detail="Avatar storage is unavailable"
        ) from None

    old_key: str | None = None
    try:
        await session.scalar(select(User.id).where(User.id == user.id).with_for_update())
        profile = await session.scalar(
            select(UserProfile).where(UserProfile.user_id == user.id)
        )
        if profile is None:
            profile = UserProfile(user_id=user.id)
            session.add(profile)
        old_key = profile.avatar_object_key
        profile.avatar_object_key = key
        profile.avatar = AVATAR_URL
        await session.flush()
        result = profile_response(profile)
        await session.commit()
    except Exception:
        await session.rollback()
        await delete_object(storage, key)
        logger.exception("Could not save profile avatar reference")
        raise HTTPException(
            status_code=503, detail="Avatar storage is unavailable"
        ) from None
    if old_key:
        await delete_object(storage, old_key)
    return result


@router.get(
    "/avatar",
    responses={401: {"description": "Authentication required"}, 404: {"description": "Avatar not found"}},
)
async def get_avatar(user: AuthenticatedUser, session: Session, storage: Storage) -> Response:
    """Stream the current user's private avatar; images are never served from public MinIO URLs."""
    profile = await session.scalar(select(UserProfile).where(UserProfile.user_id == user.id))
    if profile is None or profile.avatar_object_key is None:
        raise HTTPException(status_code=404, detail="Avatar not found")
    try:
        body, content_type = await asyncio.to_thread(
            storage.get, profile.avatar_object_key
        )
    except Exception:
        logger.exception("Could not retrieve profile avatar")
        raise HTTPException(
            status_code=503, detail="Avatar storage is unavailable"
        ) from None
    return Response(
        content=body,
        media_type=content_type,
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )
