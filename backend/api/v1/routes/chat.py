"""Chat streaming endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from core.database import get_db
from core.dependencies import get_current_user
from core.rate_limit import client_key, rate_limiter
from models import User
from schemas import ChatRequest
from services import chat_service

router = APIRouter(prefix="/chat", tags=["chat"])

SSE_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}


@router.post("/stream")
async def stream(
    payload: ChatRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    rate_limiter.check(
        "chat", client_key(request, str(user.id)), settings.rate_limit_chat_per_minute
    )
    prepared = await chat_service.prepare_chat(db, user, payload)
    await db.commit()

    return StreamingResponse(
        chat_service.stream_chat(prepared, payload, request),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )
