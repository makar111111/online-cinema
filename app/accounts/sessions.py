import asyncio
from typing import Annotated, Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounts.models import PasswordResetToken, RefreshToken, Role, User, UserGroup
from app.accounts.schemas import (
    AccountResponse, LoginRequest, PasswordChangeRequest, RefreshRequest, TokenPair,
)
from app.accounts.security import (
    dummy_password_hash,
    issue_token_pair,
    password_hash,
    read_token,
    token_digest,
    unauthorized,
)
from app.database import get_session

router = APIRouter(prefix="/api/v1/accounts", tags=["accounts"])
Session = Annotated[AsyncSession, Depends(get_session)]
bearer = HTTPBearer(auto_error=False)
invalid_session_response: dict[int | str, dict[str, Any]] = {
    401: {"description": "Invalid credentials or an expired or revoked session"}
}


@router.post("/login", responses=invalid_session_response)
async def login(payload: LoginRequest, session: Session) -> TokenPair:
    """Sign in using an activated account. Access tokens last 15 minutes."""
    user = await session.scalar(
        select(User).where(User.email == payload.email.casefold()).with_for_update()
    )
    digest = user.hashed_password if user is not None else dummy_password_hash
    password_matches = await asyncio.to_thread(
        password_hash.verify, payload.password.get_secret_value(), digest
    )
    if user is None or not password_matches or not user.is_active:
        raise unauthorized()

    session_id = uuid4()
    pair, expiration = issue_token_pair(user.id, session_id)
    session.add(
        RefreshToken(
            id=session_id,
            user_id=user.id,
            token_digest=token_digest(pair.refresh_token),
            expires_at=expiration,
        )
    )
    await session.commit()
    return pair


async def get_refresh_session(session: AsyncSession, token: str) -> RefreshToken:
    claims = read_token(token, "refresh")
    record = await session.scalar(
        select(RefreshToken)
        .join(User)
        .where(
            RefreshToken.id == claims.session_id,
            RefreshToken.user_id == claims.user_id,
            RefreshToken.token_digest == token_digest(token),
            RefreshToken.expires_at > func.now(),
            User.is_active.is_(True),
        )
        .with_for_update(of=RefreshToken)
    )
    if record is None:
        raise unauthorized()
    return record


@router.post("/refresh", responses=invalid_session_response)
async def refresh(payload: RefreshRequest, session: Session) -> TokenPair:
    """Exchange a valid refresh token for a new pair and invalidate the old refresh token."""
    record = await get_refresh_session(session, payload.refresh_token.get_secret_value())
    pair, expiration = issue_token_pair(record.user_id, record.id)
    record.token_digest = token_digest(pair.refresh_token)
    record.expires_at = expiration
    await session.commit()
    return pair


@router.post(
    "/logout", status_code=status.HTTP_204_NO_CONTENT, responses=invalid_session_response
)
async def logout(payload: RefreshRequest, session: Session) -> Response:
    """Revoke this session and prevent further use of its access or refresh tokens."""
    record = await get_refresh_session(session, payload.refresh_token.get_secret_value())
    await session.delete(record)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


async def current_user(
    authorization: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    session: Session,
) -> User:
    if authorization is None:
        raise unauthorized()
    claims = read_token(authorization.credentials, "access")
    user = await session.scalar(
        select(User)
        .join(RefreshToken)
        .where(
            User.id == claims.user_id,
            User.is_active.is_(True),
            RefreshToken.id == claims.session_id,
            RefreshToken.expires_at > func.now(),
        )
    )
    if user is None:
        raise unauthorized()
    return user


AuthenticatedUser = Annotated[User, Depends(current_user)]


@router.post(
    "/password/change",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        **invalid_session_response,
        400: {"description": "Current password is incorrect"},
    },
)
async def change_password(
    payload: PasswordChangeRequest, user: AuthenticatedUser, session: Session
) -> Response:
    """Change a known password and revoke the user's existing sessions."""
    user_id = user.id
    locked_user = await session.scalar(
        select(User).where(User.id == user_id).with_for_update().execution_options(populate_existing=True)
    )
    if locked_user is None or not locked_user.is_active:
        raise unauthorized()
    valid = await asyncio.to_thread(
        password_hash.verify, payload.old_password.get_secret_value(), locked_user.hashed_password
    )
    if not valid:
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    locked_user.hashed_password = await asyncio.to_thread(
        password_hash.hash, payload.new_password.get_secret_value()
    )
    await session.execute(delete(RefreshToken).where(RefreshToken.user_id == user_id))
    await session.execute(delete(PasswordResetToken).where(PasswordResetToken.user_id == user_id))
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me", responses=invalid_session_response)
async def get_account(user: AuthenticatedUser, session: Session) -> AccountResponse:
    """Return the authenticated user's account and role."""
    group = await session.get(UserGroup, user.group_id)
    if group is None:
        raise RuntimeError("The account's group is missing")
    return AccountResponse(id=user.id, email=user.email, is_active=user.is_active, role=Role(group.name))
