import asyncio
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response, status
from fastapi.responses import HTMLResponse
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounts.email import send_password_reset_email
from app.accounts.models import PasswordResetToken, RefreshToken, User
from app.accounts.schemas import PasswordResetConfirmation, PasswordResetRequest
from app.accounts.security import password_hash, token_digest
from app.database import get_session

router = APIRouter(prefix="/api/v1/accounts/password/reset", tags=["accounts"])
Session = Annotated[AsyncSession, Depends(get_session)]
invalid_reset_link = "Password reset token is invalid or expired"


@router.post("/request", status_code=status.HTTP_202_ACCEPTED)
async def request_password_reset(
    payload: PasswordResetRequest, session: Session, background_tasks: BackgroundTasks
) -> Response:
    """Request a one-hour reset link. The response is identical for every address."""
    user = await session.scalar(
        select(User).where(User.email == payload.email.casefold(), User.is_active.is_(True)).with_for_update()
    )
    if user is not None:
        token = secrets.token_urlsafe(32)
        await session.execute(delete(PasswordResetToken).where(PasswordResetToken.user_id == user.id))
        session.add(
            PasswordResetToken(
                user_id=user.id,
                token_digest=token_digest(token),
                expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
            )
        )
        await session.commit()
        background_tasks.add_task(send_password_reset_email, user.email, token)
    return Response(status_code=status.HTTP_202_ACCEPTED)


@router.get("", response_class=HTMLResponse, include_in_schema=False)
async def reset_page() -> HTMLResponse:
    page = Path(__file__).with_name("password_reset.html").read_text(encoding="utf-8")
    return HTMLResponse(page, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@router.post(
    "",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={400: {"description": "The reset token is invalid, expired, or already used"}},
)
async def reset_password(payload: PasswordResetConfirmation, session: Session) -> Response:
    """Set a new password with a one-time token and revoke the account's existing sessions."""
    digest = token_digest(payload.token.get_secret_value())
    user_id = await session.scalar(
        select(PasswordResetToken.user_id).where(PasswordResetToken.token_digest == digest)
    )
    user = await session.get(User, user_id, with_for_update=True) if user_id is not None else None
    if user is None or not user.is_active:
        raise HTTPException(status_code=400, detail=invalid_reset_link)

    consumed = await session.scalar(
        delete(PasswordResetToken)
        .where(PasswordResetToken.token_digest == digest, PasswordResetToken.expires_at > func.now())
        .returning(PasswordResetToken.id)
    )
    if consumed is None:
        raise HTTPException(status_code=400, detail=invalid_reset_link)

    user.hashed_password = await asyncio.to_thread(password_hash.hash, payload.new_password.get_secret_value())
    await session.execute(delete(RefreshToken).where(RefreshToken.user_id == user.id))
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
