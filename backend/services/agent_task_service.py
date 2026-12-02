"""Persistent agent task orchestration."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from agents.base import AgentContext, AgentError, get_agent
from models import AgentTask, AgentTaskStep, User


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def create_task(
    session: AsyncSession,
    user: User,
    agent_type: str,
    task: str,
    steps: Optional[List[dict]] = None,
    payload: Optional[dict] = None,
) -> AgentTask:
    row = AgentTask(
        user_id=user.id,
        agent_type=agent_type,
        task=task,
        payload=payload or {},
        status="pending",
        progress=0,
    )
    session.add(row)
    await session.flush()

    if not steps:
        steps = [{"agent_type": agent_type, "name": task, "payload": payload or {}}]
    for index, step in enumerate(steps):
        session.add(
            AgentTaskStep(
                task_id=row.id,
                step_index=index,
                name=str(step.get("name") or step.get("task") or f"Step {index + 1}"),
                agent_type=str(step.get("agent_type") or agent_type),
                status="pending",
            )
        )
    await session.flush()
    return row


async def get_task(session: AsyncSession, task_id: uuid.UUID, user_id) -> Optional[AgentTask]:
    row = await session.get(AgentTask, task_id)
    if row is None or str(row.user_id) != str(user_id):
        return None
    return row


async def list_tasks(session: AsyncSession, user_id, limit: int = 50) -> List[AgentTask]:
    result = await session.execute(
        select(AgentTask).where(AgentTask.user_id == user_id).order_by(AgentTask.created_at.desc()).limit(limit)
    )
    return list(result.scalars().all())


async def cancel_task(session: AsyncSession, task_id: uuid.UUID, user_id) -> bool:
    row = await get_task(session, task_id, user_id)
    if row is None:
        return False
    row.cancelled = True
    if row.status in {"pending", "running"}:
        row.status = "cancelled"
    await session.flush()
    return True


async def run_task(session_factory, task_id: uuid.UUID, user_id) -> None:
    """Execute a task in the background. Uses its own session."""
    async with session_factory() as session:
        task = await session.get(AgentTask, task_id)
        if task is None or task.cancelled:
            return
        task.status = "running"
        task.progress = 0
        await session.commit()

        steps_result = await session.execute(
            select(AgentTaskStep).where(AgentTaskStep.task_id == task_id).order_by(AgentTaskStep.step_index)
        )
        steps = list(steps_result.scalars().all())
        total = len(steps) or 1
        outputs: List[dict] = []

        for index, step in enumerate(steps):
            async with session_factory() as step_session:
                fresh_task = await step_session.get(AgentTask, task_id)
                if fresh_task is None or fresh_task.cancelled:
                    return
                fresh_step = await step_session.get(AgentTaskStep, step.id)
                if fresh_step is None:
                    continue
                fresh_step.status = "running"
                fresh_step.started_at = _utcnow()
                fresh_task.current_step = fresh_step.name
                await step_session.commit()

            try:
                agent = get_agent(fresh_step.agent_type)
                ctx = AgentContext(user=_user_proxy(user_id), request_id=str(task_id))
                # Payload stored on task; allow per-step payload override.
                step_payload = {}
                if isinstance(task.payload, dict):
                    step_payload = dict(task.payload)
                result = await agent.execute(fresh_step.name, step_payload, ctx)
                async with session_factory() as done_session:
                    done_step = await done_session.get(AgentTaskStep, step.id)
                    done_task = await done_session.get(AgentTask, task_id)
                    if done_step is not None:
                        done_step.status = "completed"
                        done_step.output = result
                        done_step.completed_at = _utcnow()
                    if done_task is not None:
                        done_task.progress = int(((index + 1) / total) * 100)
                        outputs.append(result)
                    await done_session.commit()
            except Exception as exc:  # noqa: BLE001
                async with session_factory() as err_session:
                    err_step = await err_session.get(AgentTaskStep, step.id)
                    err_task = await err_session.get(AgentTask, task_id)
                    if err_step is not None:
                        err_step.status = "failed"
                        err_step.error = str(exc)
                        err_step.completed_at = _utcnow()
                    if err_task is not None:
                        err_task.status = "failed"
                        err_task.error = str(exc)
                        err_task.progress = int(((index) / total) * 100)
                    await err_session.commit()
                return

        async with session_factory() as final_session:
            final_task = await final_session.get(AgentTask, task_id)
            if final_task is not None and not final_task.cancelled:
                final_task.status = "completed"
                final_task.progress = 100
                final_task.result = {"steps": outputs}
                final_task.current_step = None
            await final_session.commit()


class _UserProxy:
    def __init__(self, user_id):
        self.id = user_id


def _user_proxy(user_id):
    return _UserProxy(user_id)