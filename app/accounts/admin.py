from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import delete, select

from app.accounts.models import ActivationToken, Role, User, UserGroup
from app.accounts.schemas import AccountResponse
from app.accounts.sessions import AuthenticatedUser, Session

router = APIRouter(prefix="/api/v1/admin/users", tags=["user administration"])


class RoleChange(BaseModel):
    role: Role


async def administrator(user: AuthenticatedUser, session: Session) -> User:
    group = await session.get(UserGroup, user.group_id)
    if group is None or group.name != Role.ADMIN.value:
        raise HTTPException(status_code=403, detail="Administrator access required")
    return user


Administrator = Annotated[User, Depends(administrator)]
errors: dict[int | str, dict[str, Any]] = {
    403: {"description": "Administrator access required"}, 404: {"description": "User not found"}
}


async def target_user(user_id: int, session: Session) -> User:
    user = await session.scalar(select(User).where(User.id == user_id).with_for_update())
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    return user


@router.put("/{user_id}/role", responses=errors)
async def change_role(
    user_id: int, payload: RoleChange, _admin: Administrator, session: Session
) -> AccountResponse:
    """Change a user's role; only administrators may perform this action."""
    target = await target_user(user_id, session)
    group = await session.scalar(select(UserGroup).where(UserGroup.name == payload.role.value))
    if group is None:
        raise HTTPException(status_code=500, detail="Requested role is not configured")
    target.group_id = group.id
    result = AccountResponse(id=target.id, email=target.email, is_active=target.is_active, role=Role(group.name))
    await session.commit()
    return result


@router.post("/{user_id}/activate", responses=errors)
async def activate_user(user_id: int, _admin: Administrator, session: Session) -> AccountResponse:
    """Activate an account manually and remove any unused activation token."""
    target = await target_user(user_id, session)
    group = await session.get(UserGroup, target.group_id)
    if group is None:
        raise HTTPException(status_code=500, detail="User role is not configured")
    target.is_active = True
    await session.execute(delete(ActivationToken).where(ActivationToken.user_id == target.id))
    result = AccountResponse(id=target.id, email=target.email, is_active=True, role=Role(group.name))
    await session.commit()
    return result
