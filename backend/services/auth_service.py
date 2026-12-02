"""Refresh-token lifecycle."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Optional, Tuple

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from core.security import (
    generate_refresh_token,
    hash_refresh_token,
    utcnow,
)
from models import RefreshToken, User


async def issue_refresh_token(
    session: AsyncSession, user: User, rotation_count: int = 0
) -> Tuple[str, RefreshToken]:
    token = generate_refresh_token()
    row = RefreshToken(
        user_id=user.id,
        token_hash=hash_refresh_token(token),
        expires_at=utcnow() + timedelta(days=settings.refresh_token_expire_days),
        rotation_count=rotation_count,
    )
    session.add(row)
    await session.flush()
    return token, row


async def find_refresh_token(session: AsyncSession, token: str) -> Optional[RefreshToken]:
    if not token:
        return None
    result = await session.execute(
        select(RefreshToken).where(RefreshToken.token_hash == hash_refresh_token(token))
    )
    return result.scalar_one_or_none()


async def rotate_refresh_token(
    session: AsyncSession, existing: RefreshToken, user: User
) -> str:
    rotation_count = existing.rotation_count + 1
    await session.delete(existing)
    token, _ = await issue_refresh_token(session, user, rotation_count)
    return token


async def revoke_all_for_user(session: AsyncSession, user_id: uuid.UUID) -> None:
    await session.execute(delete(RefreshToken).where(RefreshToken.user_id == user_id))


async def revoke_token(session: AsyncSession, row: RefreshToken) -> None:
    await session.delete(row)
