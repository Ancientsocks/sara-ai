"""Agent task orchestration endpoints."""

from __future__ import annotations

import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import SessionLocal, get_db
from core.dependencies import get_current_user
from models import User
from services import agent_task_service

router = APIRouter(prefix="/agents/tasks", tags=["agent-tasks"])


class TaskStepIn(BaseModel):
    agent_type: str
    name: str
    payload: Dict[str, Any] = Field(default_factory=dict)


class TaskCreateIn(BaseModel):
    agent_type: str = "file"
    task: str
    payload: Dict[str, Any] = Field(default_factory=dict)
    steps: Optional[List[TaskStepIn]] = None


class TaskStepOut(BaseModel):
    id: str
    step_index: int
    name: str
    agent_type: str
    status: str
    output: Optional[dict] = None
    error: Optional[str] = None


class TaskOut(BaseModel):
    id: str
    agent_type: str
    task: str
    status: str
    progress: int
    current_step: Optional[str] = None
    result: Optional[dict] = None
    error: Optional[str] = None
    cancelled: bool
    steps: List[TaskStepOut] = Field(default_factory=list)


async def _task_to_out(db: AsyncSession, task) -> TaskOut:
    from sqlalchemy import select
    from models import AgentTaskStep

    result = await db.execute(
        select(AgentTaskStep).where(AgentTaskStep.task_id == task.id).order_by(AgentTaskStep.step_index)
    )
    steps = [
        TaskStepOut(
            id=str(s.id),
            step_index=s.step_index,
            name=s.name,
            agent_type=s.agent_type,
            status=s.status,
            output=s.output,
            error=s.error,
        )
        for s in result.scalars().all()
    ]
    return TaskOut(
        id=str(task.id),
        agent_type=task.agent_type,
        task=task.task,
        status=task.status,
        progress=task.progress,
        current_step=task.current_step,
        result=task.result,
        error=task.error,
        cancelled=task.cancelled,
        steps=steps,
    )


@router.post("", response_model=TaskOut)
async def create_task(
    payload: TaskCreateIn,
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TaskOut:
    steps = [s.model_dump() for s in payload.steps] if payload.steps else None
    task = await agent_task_service.create_task(
        db, user, payload.agent_type, payload.task, steps=steps, payload=payload.payload
    )
    await db.commit()
    background_tasks.add_task(agent_task_service.run_task, SessionLocal, task.id, user.id)
    return await _task_to_out(db, task)


@router.get("", response_model=List[TaskOut])
async def list_tasks(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> List[TaskOut]:
    tasks = await agent_task_service.list_tasks(db, user.id)
    return [await _task_to_out(db, t) for t in tasks]


@router.get("/{task_id}", response_model=TaskOut)
async def get_task(task_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> TaskOut:
    task = await agent_task_service.get_task(db, uuid.UUID(task_id), user.id)
    if task is None:
        from fastapi import HTTPException

        raise HTTPException(status_code=404, detail="Task not found")
    return await _task_to_out(db, task)


@router.post("/{task_id}/cancel", response_model=TaskOut)
async def cancel_task(task_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)) -> TaskOut:
    await agent_task_service.cancel_task(db, uuid.UUID(task_id), user.id)
    await db.commit()
    task = await agent_task_service.get_task(db, uuid.UUID(task_id), user.id)
    return await _task_to_out(db, task)