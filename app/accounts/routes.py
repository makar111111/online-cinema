import asyncio
import hashlib
import secrets
import smtplib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.responses import HTMLResponse
from pwdlib import PasswordHash
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounts.email import send_activation_email
from app.accounts.models import ActivationToken, Role, User, UserGroup
from app.accounts.schemas import (
    ActivationRequest,
    RegisteredUser,
    RegistrationRequest,
    ResendActivationRequest,
)
from app.database import get_session

router = APIRouter(prefix="/api/v1/accounts", tags=["accounts"])
Session = Annotated[AsyncSession, Depends(get_session)]
password_hash = PasswordHash.recommended()
activation_lifetime = timedelta(hours=24)


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def issue_activation(session: AsyncSession, user: User) -> None:
    token = secrets.token_urlsafe(32)
    activation = ActivationToken(
        user_id=user.id,
        token_digest=token_digest(token),
        expires_at=datetime.now(timezone.utc) + activation_lifetime,
    )
    session.add(activation)
    await session.commit()

    try:
        await send_activation_email(user.email, token)
    except (OSError, smtplib.SMTPException) as exc:
        await session.execute(
            delete(ActivationToken).where(ActivationToken.token_digest == activation.token_digest)
        )
        await session.commit()
        raise HTTPException(
            status_code=503, detail="Activation email unavailable. Request a new link."
        ) from exc


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    responses={
        409: {"description": "The email is already registered"},
        503: {"description": "The activation email could not be sent"},
    },
)
async def register(payload: RegistrationRequest, session: Session) -> RegisteredUser:
    """Register an inactive account and send a confirmation link valid for 24 hours."""
    email = payload.email.casefold()
    group_id = await session.scalar(select(UserGroup.id).where(UserGroup.name == Role.USER.value))
    if group_id is None:
        raise RuntimeError("Default account group is missing; apply the database migrations")
    hashed_password = await asyncio.to_thread(password_hash.hash, payload.password.get_secret_value())
    user = User(email=email, hashed_password=hashed_password, group_id=group_id)
    session.add(user)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        if await session.scalar(select(User.id).where(User.email == email)) is None:
            raise
        raise HTTPException(status_code=409, detail="Email is already registered") from exc

    await issue_activation(session, user)
    return RegisteredUser(id=user.id, email=user.email, is_active=user.is_active)


@router.post(
    "/activation/resend",
    status_code=status.HTTP_202_ACCEPTED,
    responses={503: {"description": "The activation email could not be sent"}},
)
async def resend_activation(payload: ResendActivationRequest, session: Session) -> Response:
    """Send a new link for an inactive account without a valid activation token."""
    user = await session.scalar(
        select(User).where(User.email == payload.email.casefold(), User.is_active.is_(False)).with_for_update()
    )
    if user is not None:
        current_token = await session.scalar(
            select(ActivationToken.id).where(
                ActivationToken.user_id == user.id,
                ActivationToken.expires_at > func.now(),
            )
        )
        if current_token is None:
            await session.execute(delete(ActivationToken).where(ActivationToken.user_id == user.id))
            await issue_activation(session, user)
    return Response(status_code=status.HTTP_202_ACCEPTED)


@router.get("/activate", response_class=HTMLResponse, include_in_schema=False)
async def activation_page() -> HTMLResponse:
    page = Path(__file__).with_name("activation.html").read_text(encoding="utf-8")
    return HTMLResponse(page, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@router.post(
    "/activate",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={400: {"description": "The activation token is invalid, expired, or already used"}},
)
async def activate(payload: ActivationRequest, session: Session) -> Response:
    """Activate an account and consume its one-time email token."""
    digest = token_digest(payload.token)
    user_id = await session.scalar(
        select(ActivationToken.user_id).where(ActivationToken.token_digest == digest)
    )
    user = await session.get(User, user_id, with_for_update=True) if user_id is not None else None
    if user is None or user.is_active:
        raise HTTPException(status_code=400, detail="Activation token is invalid or expired")
    deleted_token = await session.scalar(
        delete(ActivationToken)
        .where(ActivationToken.token_digest == digest, ActivationToken.expires_at > func.now())
        .returning(ActivationToken.id)
    )
    if deleted_token is None:
        raise HTTPException(status_code=400, detail="Activation token is invalid or expired")
    user.is_active = True
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
