import asyncio
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from sqlalchemy import select

from app.accounts.models import User
from app.accounts.security import dummy_password_hash, password_hash
from app.accounts.sessions import Session

router = APIRouter(include_in_schema=False)
basic = HTTPBasic(auto_error=False)


async def docs_user(credentials: Annotated[HTTPBasicCredentials | None, Depends(basic)], session: Session) -> User:
    denied = HTTPException(status_code=401, detail="Active account required", headers={"WWW-Authenticate": "Basic"})
    if credentials is None:
        raise denied
    user = await session.scalar(select(User).where(User.email == credentials.username.casefold()))
    digest = user.hashed_password if user is not None else dummy_password_hash
    matches = await asyncio.to_thread(password_hash.verify, credentials.password, digest)
    if user is None or not matches or not user.is_active:
        raise denied
    return user


DocsUser = Annotated[User, Depends(docs_user)]


@router.get("/docs")
async def swagger(_user: DocsUser) -> HTMLResponse:
    return get_swagger_ui_html(openapi_url="/openapi.json", title="Online Cinema API")


@router.get("/redoc")
async def redoc(_user: DocsUser) -> HTMLResponse:
    return get_redoc_html(openapi_url="/openapi.json", title="Online Cinema API")


@router.get("/openapi.json")
async def openapi(_user: DocsUser) -> JSONResponse:
    from app.main import app

    return JSONResponse(app.openapi())
