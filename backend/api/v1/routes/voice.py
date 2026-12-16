"""Voice session endpoints.

Two voice paths exist:

* ``/voice/sessions`` — bookkeeping for the browser's Web Speech voice mode.
* ``/voice/live`` — a real-time speech-to-speech WebSocket. The browser streams
  16 kHz PCM to this server, which relays it to Gemini Live and relays 24 kHz
  PCM back. The provider key never leaves the server.

A browser cannot send an Authorization header on a WebSocket, and a token in a
query string ends up in access logs. The client therefore asks for a random,
single-use ticket over authenticated HTTP, then opens the socket with it.
"""

from __future__ import annotations

import asyncio
import logging

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from core.database import SessionLocal, get_db
from core.dependencies import get_current_user
from core.rate_limit import client_key, rate_limiter
from models import Conversation, User
from schemas import (
    LiveTicketOut,
    LiveTicketRequest,
    LiveVoiceOptionsOut,
    LiveVoiceOptionsUpdate,
    VoiceSessionCreate,
    VoiceSessionOut,
)
from services import live_voice, voice_service

logger = logging.getLogger("sara.voice")

router = APIRouter(prefix="/voice", tags=["voice"])


def _to_out(session) -> VoiceSessionOut:
    return VoiceSessionOut(
        id=session.id,
        conversation_id=session.conversation_id,
        model=session.model,
        provider=session.provider,
        transport=session.transport,
        started_at=session.created_at,
    )


@router.post(
    "/sessions", response_model=VoiceSessionOut, status_code=status.HTTP_201_CREATED
)
async def create_voice_session(
    payload: VoiceSessionCreate,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> VoiceSessionOut:
    rate_limiter.check(
        "voice_session", client_key(request, str(user.id)), 30
    )
    conversation = await db.get(Conversation, payload.conversation_id)
    if conversation is None or conversation.user_id != user.id:
        raise HTTPException(status_code=404, detail="Conversation not found.")

    # One live session per conversation keeps overlapping turns impossible.
    for existing in voice_service.registry.active(user.id):
        if existing.conversation_id == conversation.id:
            voice_service.registry.close(existing.id, user.id)

    session = voice_service.registry.create(
        user.id, conversation.id, payload.model, payload.provider
    )
    return _to_out(session)


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def close_voice_session(
    session_id: str,
    user: User = Depends(get_current_user),
) -> Response:
    voice_service.registry.close(session_id, user.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/sessions", response_model=list[VoiceSessionOut])
async def list_voice_sessions(
    user: User = Depends(get_current_user),
) -> list[VoiceSessionOut]:
    return [_to_out(item) for item in voice_service.registry.active(user.id)]


@router.get("/options", response_model=LiveVoiceOptionsOut)
async def get_voice_options(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> LiveVoiceOptionsOut:
    """Voice model and voice choices, separate from the text chat models."""

    return LiveVoiceOptionsOut(**await live_voice.voice_options(db, user.id))


@router.put("/options", response_model=LiveVoiceOptionsOut)
async def update_voice_options(
    payload: LiveVoiceOptionsUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> LiveVoiceOptionsOut:
    """Save the user's voice model and voice choices for their Google connection."""

    try:
        saved = await live_voice.save_voice_options(
            db, user.id, model=payload.model, voice=payload.voice
        )
    except live_voice.LiveVoiceError as exc:
        raise HTTPException(status_code=400, detail=exc.message) from exc
    return LiveVoiceOptionsOut(**saved)


# --- Real-time speech-to-speech ------------------------------------------------------


async def _reject(websocket: WebSocket, message: str, code: int) -> None:
    try:
        await websocket.send_json({"type": "error", "message": message})
    except Exception:  # noqa: BLE001 - the browser may already be gone
        pass
    try:
        await websocket.close(code=code)
    except Exception:  # noqa: BLE001 - already closed
        pass


@router.post(
    "/live/ticket",
    response_model=LiveTicketOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_live_ticket(
    payload: LiveTicketRequest,
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> LiveTicketOut:
    """Issue a one-time ticket for the live voice WebSocket."""

    rate_limiter.check("voice_live_ticket", client_key(request, str(user.id)), 30)
    conversation = await db.get(Conversation, payload.conversation_id)
    if conversation is None or conversation.user_id != user.id:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    ticket = live_voice.tickets.issue(user.id, conversation.id)
    return LiveTicketOut(ticket=ticket, expires_in=live_voice.TICKET_TTL_SECONDS)


@router.websocket("/live")
async def live_voice_socket(
    websocket: WebSocket,
    ticket: str | None = Query(default=None),
) -> None:
    """Relay a live voice session between the browser and the provider."""

    await websocket.accept()

    if not settings.live_voice_enabled:
        await _reject(websocket, "Live voice is turned off on this server.", 4403)
        return

    grant = live_voice.tickets.consume(ticket or "")
    if grant is None:
        await _reject(websocket, "The voice ticket expired. Start live voice again.", 4401)
        return

    async with SessionLocal() as db:
        user = await db.get(User, grant.user_id)
        if user is None or user.is_disabled or not user.is_active:
            await _reject(websocket, "This account cannot use voice chat.", 4403)
            return

    try:
        rate_limiter.check("voice_live", f"user:{grant.user_id}", 20)
    except HTTPException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {}
        await _reject(
            websocket,
            str(detail.get("message") or "Too many voice sessions. Wait a minute."),
            4429,
        )
        return

    try:
        first = await asyncio.wait_for(websocket.receive_json(), timeout=15)
    except Exception:  # noqa: BLE001 - timeout or a closed socket
        await websocket.close(code=4400)
        return

    if not isinstance(first, dict) or first.get("type") != "start":
        await _reject(websocket, "The voice session did not start correctly.", 4400)
        return

    raw_document_ids = first.get("document_ids")
    document_ids = (
        [str(item) for item in raw_document_ids][:50]
        if isinstance(raw_document_ids, list)
        else []
    )
    try:
        await live_voice.run_session(
            websocket,
            grant.user_id,
            grant.conversation_id,
            str(first.get("system") or ""),
            voice_model=str(first.get("model") or "") or None,
            voice_name=str(first.get("voice") or "") or None,
            document_ids=document_ids,
        )
    except WebSocketDisconnect:
        pass
    except Exception:  # noqa: BLE001 - logged, never leaked to the browser
        logger.exception("Live voice session failed")
    finally:
        try:
            await websocket.close()
        except Exception:  # noqa: BLE001 - already closed
            pass
