import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from secrets import token_hex
from typing import Annotated

import jwt
from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm

from app.db import connect

LOGIN_PATH = "/auth/login"
router = APIRouter()
bearer = OAuth2PasswordBearer(tokenUrl=LOGIN_PATH.lstrip("/"))
password_hasher = PasswordHasher(type=Type.ID)
_dummy_hash = password_hasher.hash(token_hex(32))


@dataclass(frozen=True)
class Actor:
    id: int
    role: str


def _jwt_secret() -> bytes:
    secret = os.environ.get("JWT_SECRET", "").encode("utf-8")
    if len(secret) < 32:
        raise RuntimeError("JWT_SECRET must be set to a random secret of at least 32 bytes")
    return secret


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(401, detail=detail, headers={"WWW-Authenticate": "Bearer"})


@router.post(LOGIN_PATH)
def login(
    form: Annotated[OAuth2PasswordRequestForm, Depends()], response: Response,
) -> dict[str, str]:
    secret = _jwt_secret()
    user = None
    if "\x00" not in form.username:
        with connect() as conn:
            user = conn.execute(
                "SELECT id, password_hash FROM public.users WHERE username = %s", (form.username,),
            ).fetchone()

    password_hash = user["password_hash"] if user else _dummy_hash
    try:
        valid = password_hash.startswith("$argon2id$") and password_hasher.verify(
            password_hash, form.password,
        )
    except (InvalidHashError, VerificationError):
        valid = False
    if user is None or not valid:
        raise _unauthorized("Invalid username or password")

    token = jwt.encode(
        {"sub": str(user["id"]), "exp": datetime.now(UTC) + timedelta(minutes=15)},
        secret,
        algorithm="HS256",
    )
    response.headers["Cache-Control"] = "no-store"
    return {"access_token": token, "token_type": "bearer"}


def current_user(token: Annotated[str, Depends(bearer)]) -> Actor:
    try:
        claims = jwt.decode(token, _jwt_secret(), algorithms=["HS256"],
                            options={"require": ["sub", "exp"]})
        sub = claims["sub"]
        if not (
            isinstance(sub, str) and 1 <= len(sub) <= 19 and sub.isascii() and sub.isdecimal()
            and 0 < int(sub) < 2**63 and type(claims["exp"]) is int
        ):
            raise ValueError("Invalid access token claims")
    except (jwt.InvalidTokenError, ValueError, TypeError, OverflowError):
        raise _unauthorized("Invalid access token") from None

    with connect() as conn:
        user = conn.execute("SELECT id, role FROM public.users WHERE id = %s", (int(sub),)).fetchone()
    if user is None:
        raise _unauthorized("Invalid access token")
    return Actor(id=user["id"], role=user["role"])


def require_role(*roles: str):
    def check(actor: Annotated[Actor, Depends(current_user)]) -> Actor:
        if actor.role not in roles:
            raise HTTPException(403, detail="Forbidden")
        return actor

    return check
