"""Chat orchestration and SSE streaming."""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Dict, List, Optional

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from core.database import SessionLocal
from core.security import utcnow
from models import Conversation, Message, Provider, ProviderModel, User
from providers.base import ChatSettings, ProviderError
from providers.registry import build_adapter
from services import provider_service

logger = logging.getLogger("sara.chat")

# Finalisation scheduled after a client disconnect must not be cancelled with the
# request task. Hold a reference so the task is not garbage-collected mid-write.
_BACKGROUND_FINALIZERS: set[asyncio.Task] = set()


def _track_finalizer(task: asyncio.Task) -> None:
    _BACKGROUND_FINALIZERS.discard(task)
    if task.cancelled():
        return
    error = task.exception()
    if error is not None:
        logger.error("Could not persist a stopped reply: %s", error, exc_info=error)


@dataclass
class PreparedChat:
    conversation_id: uuid.UUID
    provider_name: str
    provider_type: str
    provider_id: uuid.UUID
    model: str
    system: Optional[str]
    history: List[Dict[str, str]]
    user_message_id: Optional[uuid.UUID]
    assistant_message_id: uuid.UUID
    temperature: Optional[float]
    max_tokens: Optional[int]
    provider_config: Any = None
    extra: Dict[str, Any] = field(default_factory=dict)


def sse(event: str, data: Dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


def _title_from(text: str) -> str:
    clean = " ".join(text.split())
    return (clean[:57] + "…") if len(clean) > 58 else clean or "New chat"


async def prepare_chat(session: AsyncSession, user: User, payload) -> PreparedChat:
    """Authorise the request and persist the user/assistant message pair."""

    if payload.conversation_id is None:
        raise HTTPException(
            status_code=422,
            detail={"error": "conversation_required", "message": "conversation_id is required."},
        )

    result = await session.execute(
        select(Conversation)
        .where(Conversation.id == payload.conversation_id, Conversation.user_id == user.id)
        .options(selectinload(Conversation.messages))
    )
    conversation = result.scalar_one_or_none()
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")

    query = (
        select(ProviderModel, Provider)
        .join(Provider, Provider.id == ProviderModel.provider_id)
        .where(
            ProviderModel.model_id == payload.model,
            ProviderModel.is_enabled.is_(True),
            Provider.is_enabled.is_(True),
        )
    )
    if payload.provider:
        query = query.where(Provider.name == payload.provider)
    query = query.order_by(Provider.is_default.desc(), Provider.name)
    resolved = (await session.execute(query)).first()
    if resolved is None:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "model_unavailable",
                "message": (
                    f"No enabled provider offers the model '{payload.model}'. "
                    "Run model discovery on a provider first."
                ),
            },
        )
    provider_model, provider = resolved
    if (provider_model.verification_status or "unverified") == "unavailable":
        raise HTTPException(
            status_code=400,
            detail={
                "error": "model_unavailable",
                "message": (
                    f"The model '{provider_model.model_id}' failed a real inference test and is "
                    "marked unavailable. Re-verify it on Connections or choose another model."
                ),
            },
        )

    ordered: List[Message] = list(conversation.messages)
    user_message: Optional[Message] = None

    if payload.edit_message_id is not None:
        index = next(
            (i for i, message in enumerate(ordered) if message.id == payload.edit_message_id),
            -1,
        )
        if index < 0:
            raise HTTPException(status_code=404, detail="Message to edit was not found.")
        if ordered[index].role != "user":
            raise HTTPException(status_code=400, detail="Only user messages can be edited.")
        for message in ordered[index:]:
            await session.delete(message)
        ordered = ordered[:index]
        content = (payload.content or "").strip()
        if not content:
            raise HTTPException(status_code=422, detail="Edited message content is empty.")
        user_message = Message(
            conversation_id=conversation.id,
            role="user",
            content=content,
            status="complete",
            client_id=payload.client_message_id,
        )
        session.add(user_message)
        ordered.append(user_message)

    elif payload.regenerate_message_id is not None:
        index = next(
            (i for i, message in enumerate(ordered) if message.id == payload.regenerate_message_id),
            -1,
        )
        if index < 0:
            raise HTTPException(status_code=404, detail="Message to regenerate was not found.")
        for message in ordered[index:]:
            await session.delete(message)
        ordered = ordered[:index]
    else:
        content = (payload.content or "").strip()
        if not content:
            raise HTTPException(status_code=422, detail="Message content is empty.")
        if payload.client_message_id:
            existing = next(
                (
                    message
                    for message in ordered
                    if message.role == "user" and message.client_id == payload.client_message_id
                ),
                None,
            )
            if existing is not None:
                user_message = existing
        if user_message is None:
            user_message = Message(
                conversation_id=conversation.id,
                role="user",
                content=content,
                status="complete",
                client_id=payload.client_message_id,
            )
            session.add(user_message)
            ordered.append(user_message)

    history = [
        {"role": message.role, "content": message.content}
        for message in ordered
        if message.role in {"user", "assistant"}
        and message.content.strip()
        and message.status != "error"
    ][-40:]

    if not history:
        raise HTTPException(
            status_code=400,
            detail={"error": "empty_conversation", "message": "There is nothing to send."},
        )

    assistant = Message(
        conversation_id=conversation.id,
        role="assistant",
        content="",
        status="streaming",
        provider=provider.name,
        model=provider_model.model_id,
        meta={"reply_to": str(user_message.id) if user_message is not None else None},
    )
    session.add(assistant)

    if user_message is not None and conversation.title in {"", "New chat"}:
        conversation.title = _title_from(user_message.content)
    conversation.model = provider_model.model_id
    conversation.provider = provider.name
    conversation.last_message_at = utcnow()
    conversation.updated_at = utcnow()

    await session.flush()

    return PreparedChat(
        conversation_id=conversation.id,
        provider_name=provider.name,
        provider_type=provider.provider_type,
        provider_id=provider.id,
        model=provider_model.model_id,
        system=(payload.system or "").strip() or None,
        history=history,
        user_message_id=user_message.id if user_message is not None else None,
        assistant_message_id=assistant.id,
        temperature=payload.temperature,
        max_tokens=payload.max_tokens,
        provider_config=provider_service.build_config(provider),
    )


async def _finalize(
    prepared: PreparedChat,
    *,
    content: str,
    status: str,
    usage: Dict[str, Any],
    finish_reason: Optional[str],
    error: Optional[str],
    latency_ms: int,
) -> None:
    async with SessionLocal() as session:
        message = await session.get(Message, prepared.assistant_message_id)
        if message is not None:
            message.content = content
            message.status = status
            message.usage = usage or {}
            message.finish_reason = finish_reason
            message.error = error
            message.latency_ms = latency_ms
            message.updated_at = utcnow()
        conversation = await session.get(Conversation, prepared.conversation_id)
        if conversation is not None:
            conversation.last_message_at = utcnow()
            conversation.updated_at = utcnow()
        await session.commit()


async def stream_chat(
    prepared: PreparedChat,
    payload,
    request: Request,
) -> AsyncIterator[str]:
    """Yield SSE frames and persist the final assistant message."""

    adapter = build_adapter(prepared.provider_config)
    settings = ChatSettings(temperature=prepared.temperature, max_tokens=prepared.max_tokens)
    started = time.perf_counter()
    parts: List[str] = []
    usage: Dict[str, Any] = {}
    finish_reason: Optional[str] = None
    error_message: Optional[str] = None
    final_status = "complete"
    client_disconnected = False

    try:
        yield sse(
            "start",
            {
                "provider": prepared.provider_name,
                "provider_type": prepared.provider_type,
                "model": prepared.model,
                "user_message_id": str(prepared.user_message_id) if prepared.user_message_id else None,
                "assistant_message_id": str(prepared.assistant_message_id),
            },
        )

        if not payload.stream:
            result = await adapter.chat(
                prepared.model, prepared.history, system=prepared.system, settings=settings
            )
            text = result.get("content") or ""
            parts.append(text)
            if text:
                yield sse("delta", {"delta": text})
            usage = result.get("usage") or {}
            finish_reason = result.get("finish_reason")
        else:
            async for event in adapter.stream_chat(
                prepared.model, prepared.history, system=prepared.system, settings=settings
            ):
                if await request.is_disconnected():
                    raise asyncio.CancelledError()
                event_type = event.get("type")
                if event_type == "delta":
                    text = event.get("text") or ""
                    if text:
                        parts.append(text)
                        yield sse("delta", {"delta": text})
                elif event_type == "usage":
                    candidate = event.get("usage") or {}
                    usage = {key: value for key, value in candidate.items() if value is not None}
                elif event_type == "finish":
                    finish_reason = event.get("reason")

        if usage:
            yield sse("usage", usage)
        yield sse("finish", {"finish_reason": finish_reason})
        yield sse("done", {})

    except asyncio.CancelledError:
        final_status = "stopped"
        client_disconnected = True
        logger.info("Stream cancelled for conversation %s", prepared.conversation_id)
        raise
    except ProviderError as exc:
        final_status = "error"
        error_message = exc.message
        logger.warning("Provider error for %s: %s", prepared.provider_name, exc.message)
        yield sse("error", {"error": "provider_error", "message": exc.message})
        yield sse("done", {})
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - surfaced to the client and logged
        final_status = "error"
        error_message = f"Unexpected provider failure ({exc.__class__.__name__})."
        logger.exception("Unhandled chat error for %s", prepared.provider_name)
        yield sse("error", {"error": "provider_error", "message": error_message})
        yield sse("done", {})
    finally:
        latency_ms = int((time.perf_counter() - started) * 1000)
        outcome = {
            "content": "".join(parts),
            "status": final_status,
            "usage": usage,
            "finish_reason": finish_reason,
            "error": error_message,
            "latency_ms": latency_ms,
        }
        if client_disconnected:
            # Awaiting inside a cancelled request would be cancelled again, so
            # persist the partial reply in a detached task.
            finalizer = asyncio.create_task(_finalize(prepared, **outcome))
            _BACKGROUND_FINALIZERS.add(finalizer)
            finalizer.add_done_callback(_track_finalizer)
        else:
            await _finalize(prepared, **outcome)
