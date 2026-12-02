"""User model-usage preferences and cost controls."""

from __future__ import annotations

from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models import UserPreference


VALID_MODES = {"free_only", "free_first", "balanced", "best_quality", "manual"}


async def get_preferences(session: AsyncSession, user_id) -> UserPreference:
    row = await session.get(UserPreference, user_id)
    if row is None:
        row = UserPreference(user_id=user_id, usage_mode="balanced")
        session.add(row)
        await session.flush()
    return row


async def update_preferences(session: AsyncSession, user_id, **fields) -> UserPreference:
    row = await get_preferences(session, user_id)
    for key, value in fields.items():
        if hasattr(row, key) and value is not None:
            setattr(row, key, value)
    if "usage_mode" in fields and fields["usage_mode"] not in VALID_MODES:
        row.usage_mode = "balanced"
    await session.flush()
    return row


def preference_to_dict(row: UserPreference) -> dict:
    return {
        "usage_mode": row.usage_mode,
        "preferred_providers": row.preferred_providers or [],
        "max_cost_per_task_usd": row.max_cost_per_task_usd,
        "max_monthly_cost_usd": row.max_monthly_cost_usd,
        "paid_approval_required": row.paid_approval_required,
        "auto_fallback": row.auto_fallback,
        "preferred_coding_model": row.preferred_coding_model,
        "preferred_reasoning_model": row.preferred_reasoning_model,
        "preferred_fast_model": row.preferred_fast_model,
    }