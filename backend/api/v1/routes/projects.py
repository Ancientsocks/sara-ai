"""Projects: isolated workspaces with their own conversations, files and agents.

Every row is owned by one user, and every child resource (conversation, uploaded
file, agent) carries a ``project_id``. The project endpoints only ever read rows
whose ``project_id`` matches, so one project never sees another's content.
"""

from __future__ import annotations

import uuid
from typing import List, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from core.database import get_db
from core.dependencies import get_current_user
from models import AgentRecord, Conversation, Project, UploadedFile, User
from schemas import (
    ConversationEnvelope,
    ConversationListResponse,
    ProjectCreate,
    ProjectEnvelope,
    ProjectListResponse,
    ProjectUpdate,
)
from services import document_index, file_service

router = APIRouter(prefix="/projects", tags=["projects"])


def _project_dict(project: Project, *, conversations: int = 0, files: int = 0, agents: int = 0) -> dict:
    return {
        "id": project.id,
        "name": project.name,
        "description": project.description,
        "instructions": project.instructions,
        "conversation_count": conversations,
        "file_count": files,
        "agent_count": agents,
        "created_at": project.created_at,
        "updated_at": project.updated_at,
    }


async def _count(db: AsyncSession, model, project_id: uuid.UUID) -> int:
    result = await db.execute(
        select(func.count()).select_from(model).where(model.project_id == project_id)
    )
    return int(result.scalar_one() or 0)


async def _require_project(db: AsyncSession, project_id: uuid.UUID, user: User) -> Project:
    project = await db.get(Project, project_id)
    if project is None or project.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Project not found.")
    return project


@router.get("", response_model=ProjectListResponse)
@router.get("/", response_model=ProjectListResponse)
async def list_projects(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ProjectListResponse:
    result = await db.execute(
        select(Project)
        .where(Project.owner_id == user.id)
        .order_by(Project.updated_at.desc())
    )
    projects = list(result.scalars().all())
    rows = []
    for project in projects:
        rows.append(
            _project_dict(
                project,
                conversations=await _count(db, Conversation, project.id),
                files=await _count(db, UploadedFile, project.id),
                agents=await _count(db, AgentRecord, project.id),
            )
        )
    return ProjectListResponse(projects=rows)


@router.post("", response_model=ProjectEnvelope, status_code=status.HTTP_201_CREATED)
@router.post("/", response_model=ProjectEnvelope, status_code=status.HTTP_201_CREATED)
async def create_project(
    payload: ProjectCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ProjectEnvelope:
    name = " ".join((payload.name or "").split())[:255]
    if not name:
        raise HTTPException(status_code=400, detail="A project name is required.")
    project = Project(
        owner_id=user.id,
        name=name,
        description=payload.description.strip()[:2000],
        instructions=payload.instructions.strip()[:8000],
    )
    db.add(project)
    await db.commit()
    await db.refresh(project)
    return ProjectEnvelope(project=_project_dict(project))


@router.get("/{project_id}", response_model=ProjectEnvelope)
async def get_project(
    project_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ProjectEnvelope:
    project = await _require_project(db, project_id, user)
    return ProjectEnvelope(
        project=_project_dict(
            project,
            conversations=await _count(db, Conversation, project.id),
            files=await _count(db, UploadedFile, project.id),
            agents=await _count(db, AgentRecord, project.id),
        )
    )


@router.patch("/{project_id}", response_model=ProjectEnvelope)
async def update_project(
    project_id: uuid.UUID,
    payload: ProjectUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ProjectEnvelope:
    project = await _require_project(db, project_id, user)
    if payload.name is not None:
        name = " ".join(payload.name.split())[:255]
        if not name:
            raise HTTPException(status_code=400, detail="A project name is required.")
        project.name = name
    if payload.description is not None:
        project.description = payload.description.strip()[:2000]
    if payload.instructions is not None:
        project.instructions = payload.instructions.strip()[:8000]
    await db.commit()
    await db.refresh(project)
    return ProjectEnvelope(
        project=_project_dict(
            project,
            conversations=await _count(db, Conversation, project.id),
            files=await _count(db, UploadedFile, project.id),
            agents=await _count(db, AgentRecord, project.id),
        )
    )


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(
    project_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    project = await _require_project(db, project_id, user)
    # Detach children explicitly: SQLite does not enforce ON DELETE SET NULL
    # unless foreign keys are switched on, so the conversations, files and
    # agents must survive the project row itself.
    for model in (Conversation, UploadedFile, AgentRecord):
        rows = await db.execute(select(model).where(model.project_id == project.id))
        for row in rows.scalars().all():
            row.project_id = None
    await db.delete(project)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{project_id}/conversations", response_model=ConversationListResponse)
async def list_project_conversations(
    project_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ConversationListResponse:
    project = await _require_project(db, project_id, user)
    result = await db.execute(
        select(Conversation)
        .where(Conversation.user_id == user.id, Conversation.project_id == project.id)
        .options(selectinload(Conversation.messages))
        .order_by(Conversation.updated_at.desc())
    )
    rows = []
    for conversation in result.scalars().all():
        messages = conversation.messages or []
        preview = None
        for message in reversed(messages):
            if message.content.strip():
                preview = " ".join(message.content.split())[:140]
                break
        rows.append(
            {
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
        )
    return ConversationListResponse(conversations=rows)


@router.post(
    "/{project_id}/conversations",
    response_model=ConversationEnvelope,
    status_code=status.HTTP_201_CREATED,
)
async def create_project_conversation(
    project_id: uuid.UUID,
    payload: dict | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ConversationEnvelope:
    project = await _require_project(db, project_id, user)
    body = payload or {}
    conversation = Conversation(
        user_id=user.id,
        project_id=project.id,
        title="New chat",
        provider=body.get("provider") or None,
        model=body.get("model") or None,
        meta={},
    )
    db.add(conversation)
    await db.commit()
    await db.refresh(conversation)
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


@router.get("/{project_id}/files", response_model=List[dict])
async def list_project_files(
    project_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> List[dict]:
    project = await _require_project(db, project_id, user)
    rows = await file_service.list_files(db, user, project_id=project.id)
    return [file_service.to_dict(row) for row in rows]


@router.post("/{project_id}/files", status_code=status.HTTP_201_CREATED)
async def upload_project_file(
    project_id: uuid.UUID,
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    project = await _require_project(db, project_id, user)
    row = await file_service.save_upload(db, user, file, project_id=project.id)
    await document_index.index_document(db, row)
    await db.commit()
    await db.refresh(row)
    return file_service.to_dict(row)


@router.get("/{project_id}/agents")
async def list_project_agents(
    project_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    project = await _require_project(db, project_id, user)
    result = await db.execute(
        select(AgentRecord)
        .where(AgentRecord.owner_id == user.id, AgentRecord.project_id == project.id)
        .order_by(AgentRecord.created_at.desc())
    )
    rows = list(result.scalars().all())
    return {
        "success": True,
        "message": "Project agents loaded.",
        "data": {
            "agents": [
                {
                    "agent_id": str(row.id),
                    "name": row.name,
                    "description": row.description,
                    "system_prompt": row.system_prompt,
                    "created_at": row.created_at,
                    "last_active": row.last_active,
                    "capabilities": row.capabilities or [],
                    "context": row.context or {},
                }
                for row in rows
            ]
        },
    }
