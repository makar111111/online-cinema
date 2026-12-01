from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounts.models import User, UserProfile
from app.accounts.schemas import ProfileInput, ProfileResponse
from app.accounts.sessions import AuthenticatedUser
from app.database import get_session

router = APIRouter(prefix="/api/v1/accounts/profile", tags=["profiles"])
Session = Annotated[AsyncSession, Depends(get_session)]


@router.get("", responses={404: {"description": "Profile not found"}})
async def get_profile(user: AuthenticatedUser, session: Session) -> ProfileResponse:
    """Return the current user's profile."""
    profile = await session.scalar(select(UserProfile).where(UserProfile.user_id == user.id))
    if profile is None:
        raise HTTPException(status_code=404, detail="Profile not found")
    return ProfileResponse.model_validate(profile)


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
    for name, value in payload.model_dump().items():
        setattr(profile, name, value)
    await session.flush()
    response = ProfileResponse.model_validate(profile)
    await session.commit()
    return response
