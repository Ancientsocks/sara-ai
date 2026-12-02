"""Audit logging for sensitive administrative actions."""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from sqlalchemy.ext.asyncio import AsyncSession

from models import AuditEvent

logger = logging.getLogger("sara.audit")


async def record(
    session: AsyncSession,
    *,
    action: str,
    actor_id: Optional[object] = None,
    target: Optional[str] = None,
    detail: Optional[Dict[str, Any]] = None,
) -> None:
    session.add(
        AuditEvent(
            action=action,
            actor_id=actor_id,
            target=target,
            detail=detail or {},
        )
    )
    logger.info("audit action=%s target=%s actor=%s", action, target, actor_id)
