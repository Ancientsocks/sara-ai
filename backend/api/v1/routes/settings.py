"""User settings endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import get_db
from core.dependencies import get_current_user
from models import User
from schemas import UserPreferenceOut, UserPreferenceUpdate
from services import preference_service

router = APIRouter(prefix="/settings", tags=["settings"])


@router.get("/preferences", response_model=UserPreferenceOut)
async def get_preferences(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> UserPreferenceOut:
    row = await preference_service.get_preferences(db, user.id)
    await db.commit()
    return UserPreferenceOut(**preference_service.preference_to_dict(row))


@router.put("/preferences", response_model=UserPreferenceOut)
async def update_preferences(
    payload: UserPreferenceUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> UserPreferenceOut:
    fields = payload.model_dump(exclude_unset=True)
    row = await preference_service.update_preferences(db, user.id, **fields)
    await db.commit()
    return UserPreferenceOut(**preference_service.preference_to_dict(row))