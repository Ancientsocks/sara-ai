"""Shared FastAPI dependencies."""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import get_db
from core.security import decode_access_token
from models import User

bearer_scheme = HTTPBearer(auto_error=False)

CREDENTIALS_ERROR = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail={"error": "not_authenticated", "message": "A valid access token is required."},
    headers={"WWW-Authenticate": "Bearer"},
)


async def _get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
    *,
    allow_pending: bool = False,
) -> User:
    if credentials is None or not credentials.credentials:
        raise CREDENTIALS_ERROR
    subject = decode_access_token(credentials.credentials)
    if not subject:
        raise CREDENTIALS_ERROR
    try:
        user_id = uuid.UUID(subject)
    except (ValueError, TypeError):
        raise CREDENTIALS_ERROR from None
    user = await db.get(User, user_id)
    if user is None:
        raise CREDENTIALS_ERROR
    if user.is_disabled or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"status": "disabled", "message": "This account has been disabled."},
        )
    if not user.is_approved and not allow_pending:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "status": "pending_approval",
                "message": "An administrator must approve your account before you can use SARA.",
            },
        )
    return user


async def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    return await _get_current_user(credentials, db, allow_pending=False)


async def get_current_user_pending_allowed(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    return await _get_current_user(credentials, db, allow_pending=True)


async def require_admin(user: User = Depends(get_current_user)) -> User:
    if not user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error": "forbidden", "message": "Administrator access is required."},
        )
    return user
