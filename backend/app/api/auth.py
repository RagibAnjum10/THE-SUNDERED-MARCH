"""Minimal auth: pbkdf2 password hashing + signed bearer tokens."""
from __future__ import annotations

import hashlib
import os

from fastapi import APIRouter, Depends, HTTPException, Request
from itsdangerous import BadSignature, URLSafeTimedSerializer
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User
from app.db.session import get_session

router = APIRouter(prefix="/api/auth", tags=["auth"])

_SECRET = os.environ.get("AUTH_SECRET", "dev-secret-change-me")
_serializer = URLSafeTimedSerializer(_SECRET, salt="dm-auth")
TOKEN_MAX_AGE = 60 * 60 * 24 * 14


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 200_000)
    return salt.hex() + ":" + digest.hex()


def verify_password(password: str, stored: str) -> bool:
    try:
        salt_hex, digest_hex = stored.split(":")
    except ValueError:
        return False
    check = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), 200_000)
    return check.hex() == digest_hex


def make_token(user_id: str) -> str:
    return _serializer.dumps(user_id)


class Credentials(BaseModel):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=255)
    password: str = Field(min_length=8, max_length=128)


@router.post("/register")
async def register(creds: Credentials, session: AsyncSession = Depends(get_session)):
    existing = (await session.execute(
        select(User).where(User.email == creds.email))).scalar_one_or_none()
    if existing:
        raise HTTPException(409, "Email already registered")
    user = User(email=creds.email, password_hash=hash_password(creds.password))
    session.add(user)
    await session.commit()
    return {"token": make_token(user.id), "user_id": user.id}


@router.post("/login")
async def login(creds: Credentials, session: AsyncSession = Depends(get_session)):
    user = (await session.execute(
        select(User).where(User.email == creds.email))).scalar_one_or_none()
    if not user or not verify_password(creds.password, user.password_hash):
        raise HTTPException(401, "Invalid credentials")
    return {"token": make_token(user.id), "user_id": user.id}


async def current_user(request: Request,
                       session: AsyncSession = Depends(get_session)) -> User:
    auth = request.headers.get("authorization", "")
    token = auth.removeprefix("Bearer ").strip() or request.query_params.get("token", "")
    if not token:
        raise HTTPException(401, "Missing token")
    try:
        user_id = _serializer.loads(token, max_age=TOKEN_MAX_AGE)
    except BadSignature as e:
        raise HTTPException(401, "Invalid token") from e
    user = await session.get(User, user_id)
    if not user:
        raise HTTPException(401, "Unknown user")
    return user
