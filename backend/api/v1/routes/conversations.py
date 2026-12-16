"""Conversation persistence API."""

from __future__ import annotations

import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from core.database import get_db
from core.dependencies import get_current_user
from models import Conversation, Message, Project, User
from schemas import (
    ConversationCreate,
    ConversationEnvelope,
    ConversationListResponse,
    ConversationUpdate,
)

router = APIRouter(prefix="/conversations", tags=["conversations"])


def _message_dict(message: Message) -> dict:
    return {
        "id": message.id,
        "role": message.role,
        "content": message.content,
        "status": message.status,
        "provider": message.provider,
        "model": message.model,
        "usage": message.usage or {},
        "finish_reason": message.finish_reason,
        "error": message.error,
        "latency_ms": message.latency_ms,
        "client_id": message.client_id,
        "created_at": message.created_at,
        "updated_at": message.updated_at,
    }


def _summary(conversation: Conversation) -> dict:
    messages = conversation.messages or []
    preview = None
    for message in reversed(messages):
        if message.content.strip():
            preview = " ".join(message.content.split())[:140]
            break
    return {
        "id": conversation.id,
        "title": conversation.title,
        "model": conversation.model,
        "provider": conversation.provider,
        "project_id": conversation.project_id,
        "message_count": len(messages),
        "preview": preview,
        "created_at": conversation.created_at,
        "updated_at": conversation.updated_at,
    }


def _detail(conversation: Conversation) -> dict:
    payload = _summary(conversation)
    payload["messages"] = [_message_dict(message) for message in conversation.messages]
    return payload


async def _load(session: AsyncSession, conversation_id: uuid.UUID, user: User) -> Conversation:
    result = await session.execute(
        select(Conversation)
        .where(Conversation.id == conversation_id, Conversation.user_id == user.id)
        .options(selectinload(Conversation.messages))
    )
    conversation = result.scalar_one_or_none()
    if conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    return conversation


@router.get("", response_model=ConversationListResponse)
async def list_conversations(
    q: Optional[str] = None,
    project_id: Optional[str] = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ConversationListResponse:
    query = select(Conversation).where(Conversation.user_id == user.id)
    if project_id is not None:
        if project_id in {"", "none", "null"}:
            query = query.where(Conversation.project_id.is_(None))
        else:
            try:
                identifier = uuid.UUID(project_id)
            except (ValueError, TypeError):
                raise HTTPException(status_code=400, detail="Invalid project_id.") from None
            query = query.where(Conversation.project_id == identifier)
    result = await db.execute(
        query.options(selectinload(Conversation.messages)).order_by(Conversation.updated_at.desc())
    )
    conversations = list(result.scalars().all())
    rows = [_summary(conversation) for conversation in conversations]
    if q:
        term = q.strip().lower()
        rows = [
            row
            for row in rows
            if term in (row.get("title") or "").lower()
            or term in (row.get("preview") or "").lower()
        ]
    return ConversationListResponse(conversations=rows)


@router.post("", response_model=ConversationEnvelope, status_code=status.HTTP_201_CREATED)
async def create_conversation(
    payload: ConversationCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ConversationEnvelope:
    title = " ".join((payload.title or "New chat").split())[:255] or "New chat"
    project_id: Optional[uuid.UUID] = None
    if payload.project_id is not None:
        project = await db.get(Project, payload.project_id)
        if project is None or project.owner_id != user.id:
            raise HTTPException(status_code=404, detail="Project not found.")
        project_id = project.id
    conversation = Conversation(
        user_id=user.id,
        title=title,
        provider=payload.provider,
        model=payload.model,
        project_id=project_id,
        meta={},
    )
    db.add(conversation)
    await db.commit()
    return ConversationEnvelope(
        conversation={
            "id": conversation.id,
            "title": conversation.title,
            "model": conversation.model,
            "provider": conversation.provider,
            "project_id": conversation.project_id,
            "message_count": 0,
            "preview": None,
            "created_at": conversation.created_at,
            "updated_at": conversation.updated_at,
            "messages": [],
        }
    )


@router.get("/{conversation_id}", response_model=ConversationEnvelope)
async def get_conversation(
    conversation_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ConversationEnvelope:
    conversation = await _load(db, conversation_id, user)
    return ConversationEnvelope(conversation=_detail(conversation))


@router.patch("/{conversation_id}", response_model=ConversationEnvelope)
async def update_conversation(
    conversation_id: uuid.UUID,
    payload: ConversationUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ConversationEnvelope:
    conversation = await _load(db, conversation_id, user)
    if payload.title is not None:
        conversation.title = " ".join(payload.title.split())[:255] or "New chat"
    if payload.provider is not None:
        conversation.provider = payload.provider or None
    if payload.model is not None:
        conversation.model = payload.model or None
    if payload.project_id is not None:
        if payload.project_id == "":
            conversation.project_id = None
        else:
            try:
                identifier = uuid.UUID(payload.project_id)
            except (ValueError, TypeError):
                raise HTTPException(status_code=400, detail="Invalid project_id.") from None
            project = await db.get(Project, identifier)
            if project is None or project.owner_id != user.id:
                raise HTTPException(status_code=404, detail="Project not found.")
            conversation.project_id = project.id
    await db.commit()
    return ConversationEnvelope(conversation=_detail(conversation))


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_conversation(
    conversation_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    conversation = await _load(db, conversation_id, user)
    await db.delete(conversation)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete(
    "/{conversation_id}/messages/{message_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def delete_message(
    conversation_id: uuid.UUID,
    message_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    conversation = await _load(db, conversation_id, user)
    message = next((item for item in conversation.messages if item.id == message_id), None)
    if message is None:
        raise HTTPException(status_code=404, detail="Message not found.")
    await db.delete(message)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
