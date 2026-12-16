"""Agent API (envelope responses match the surviving frontend)."""

from __future__ import annotations

import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agents.base import AgentContext, AgentError, agent_types, get_agent
from core.database import get_db
from core.dependencies import get_current_user
from core.security import utcnow
from models import AgentRecord, Project, User
from schemas import AgentCreate, AgentUpdate

router = APIRouter(prefix="/agents", tags=["agents"])


def _envelope(message: str, data: Dict[str, Any], success: bool = True) -> dict:
    return {"success": success, "message": message, "data": data}


def _agent_dict(record: AgentRecord) -> dict:
    return {
        "agent_id": str(record.id),
        "name": record.name,
        "description": record.description,
        "system_prompt": record.system_prompt,
        "created_at": record.created_at,
        "last_active": record.last_active,
        "capabilities": record.capabilities or [],
        "context": record.context or {},
        "project_id": str(record.project_id) if record.project_id else None,
    }


async def _require_agent(db: AsyncSession, agent_id: str, user: User) -> AgentRecord:
    try:
        identifier = uuid.UUID(agent_id)
    except (ValueError, TypeError):
        raise HTTPException(status_code=404, detail="Agent not found.") from None
    record = await db.get(AgentRecord, identifier)
    if record is None or record.owner_id != user.id:
        raise HTTPException(status_code=404, detail="Agent not found.")
    return record


@router.get("")
@router.get("/")
async def list_agents(
    project_id: Optional[str] = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    # Agents are always private to their owner, including for administrators.
    query = (
        select(AgentRecord)
        .where(AgentRecord.owner_id == user.id)
        .order_by(AgentRecord.created_at.desc())
    )
    if project_id is not None:
        if project_id in {"", "none", "null"}:
            query = query.where(AgentRecord.project_id.is_(None))
        else:
            try:
                query = query.where(AgentRecord.project_id == uuid.UUID(project_id))
            except (ValueError, TypeError):
                raise HTTPException(status_code=400, detail="Invalid project_id.") from None
    result = await db.execute(query)
    records = list(result.scalars().all())
    return _envelope("Agents loaded.", {"agents": [_agent_dict(record) for record in records]})


@router.get("/types")
async def list_agent_types(user: User = Depends(get_current_user)) -> dict:
    return _envelope("Agent types loaded.", {"types": agent_types()})


@router.post("", status_code=status.HTTP_201_CREATED)
@router.post("/", status_code=status.HTTP_201_CREATED)
async def create_agent(
    agent_type: str = "file",
    name: str = "",
    description: str = "",
    system_prompt: str = "",
    project_id: str = "",
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    implementation = get_agent(agent_type)
    if implementation is None:
        raise HTTPException(status_code=400, detail="Unknown agent type.")
    cleaned_name = " ".join(name.split())[:255]
    if not cleaned_name:
        raise HTTPException(status_code=400, detail="An agent name is required.")

    project_uuid = None
    if project_id:
        try:
            project_uuid = uuid.UUID(project_id)
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail="Invalid project_id.") from None
        project = await db.get(Project, project_uuid)
        if project is None or project.owner_id != user.id:
            raise HTTPException(status_code=404, detail="Project not found.")

    record = AgentRecord(
        owner_id=user.id,
        agent_type=agent_type,
        name=cleaned_name,
        description=description[:2000],
        system_prompt=system_prompt[:8000],
        capabilities=list(implementation.capabilities),
        context={},
        project_id=project_uuid,
    )
    db.add(record)
    await db.commit()
    await db.refresh(record)
    return _envelope("Agent created.", {"agent": _agent_dict(record)})


@router.patch("/{agent_id}")
async def update_agent(
    agent_id: str,
    payload: AgentUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    record = await _require_agent(db, agent_id, user)
    if payload.name is not None:
        cleaned = " ".join(payload.name.split())[:255]
        if not cleaned:
            raise HTTPException(status_code=400, detail="An agent name is required.")
        record.name = cleaned
    if payload.description is not None:
        record.description = payload.description[:2000]
    if payload.system_prompt is not None:
        record.system_prompt = payload.system_prompt[:8000]
    record.updated_at = utcnow()
    await db.commit()
    await db.refresh(record)
    return _envelope("Agent updated.", {"agent": _agent_dict(record)})


@router.delete("/{agent_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_agent(
    agent_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    from fastapi import Response

    record = await _require_agent(db, agent_id, user)
    await db.delete(record)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{agent_id}/execute")
async def execute_agent(
    agent_id: str,
    task: str = "",
    payload: Optional[Dict[str, Any]] = Body(default=None),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    record = await _require_agent(db, agent_id, user)
    implementation = get_agent(record.agent_type)
    if implementation is None:
        raise HTTPException(status_code=400, detail="This agent type is unavailable.")
    if not task.strip():
        raise HTTPException(status_code=400, detail="A task description is required.")

    context = AgentContext(session=db, user=user)
    try:
        result = await implementation.execute(task.strip(), payload or {}, context)
    except AgentError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "agent_failed", "message": str(exc)},
        ) from exc

    record.last_active = utcnow()
    await db.commit()
    return _envelope(
        "Agent completed the task.",
        {"result": result, "agent": record.name},
    )
