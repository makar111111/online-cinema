import hashlib
import os
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal
from uuid import UUID, uuid4

import jwt
from fastapi import HTTPException
from pwdlib import PasswordHash

from app.accounts.schemas import TokenPair

TokenKind = Literal["access", "refresh"]
password_hash = PasswordHash.recommended()
dummy_password_hash = password_hash.hash(secrets.token_urlsafe(32))
issuer = "online-cinema"
algorithm = "HS256"
configured_secret = os.getenv("JWT_SECRET")
jwt_secret = configured_secret.encode() if configured_secret else secrets.token_bytes(48)
if len(jwt_secret) < 32:
    raise RuntimeError("JWT_SECRET must contain at least 32 bytes")


@dataclass(frozen=True)
class SessionClaims:
    user_id: int
    session_id: UUID


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def unauthorized() -> HTTPException:
    return HTTPException(
        status_code=401, detail="Invalid credentials or session", headers={"WWW-Authenticate": "Bearer"}
    )


def encode_token(
    user_id: int, session_id: UUID, kind: TokenKind, now: datetime, expires_at: datetime
) -> str:
    claims = {
        "iss": issuer,
        "sub": str(user_id),
        "sid": str(session_id),
        "kind": kind,
        "jti": uuid4().hex,
        "iat": now,
        "exp": expires_at,
    }
    return jwt.encode(claims, jwt_secret, algorithm=algorithm)


def issue_token_pair(user_id: int, session_id: UUID) -> tuple[TokenPair, datetime]:
    now = datetime.now(timezone.utc)
    refresh_expires_at = now + timedelta(days=7)
    pair = TokenPair(
        access_token=encode_token(user_id, session_id, "access", now, now + timedelta(minutes=15)),
        refresh_token=encode_token(user_id, session_id, "refresh", now, refresh_expires_at),
    )
    return pair, refresh_expires_at


def read_token(token: str, expected_kind: TokenKind) -> SessionClaims:
    try:
        claims = jwt.decode(
            token,
            jwt_secret,
            algorithms=[algorithm],
            issuer=issuer,
            options={"require": ["iss", "sub", "sid", "kind", "iat", "exp"]},
        )
        if claims["kind"] != expected_kind:
            raise unauthorized()
        return SessionClaims(user_id=int(claims["sub"]), session_id=UUID(claims["sid"]))
    except (jwt.InvalidTokenError, ValueError, TypeError, AttributeError) as exc:
        raise unauthorized() from exc
