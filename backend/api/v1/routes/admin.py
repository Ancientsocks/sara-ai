"""Administration endpoints (admin-only)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import get_db
from core.dependencies import require_admin
from models import AgentRecord, Provider, ProviderModel, UploadedFile, User
from schemas import AdminStatsOut, AdminStatsResponse, AdminUserUpdate, AdminUsersResponse
from services import audit_service
from services.file_service import upload_root

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/stats", response_model=AdminStatsResponse)
async def stats(
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminStatsResponse:
    async def count(query) -> int:
        return int((await db.execute(query)).scalar_one())

    payload = AdminStatsOut(
        users=await count(select(func.count()).select_from(User)),
        pending_users=await count(
            select(func.count()).select_from(User).where(User.is_approved.is_(False))
        ),
        disabled_users=await count(
            select(func.count()).select_from(User).where(User.is_disabled.is_(True))
        ),
        admins=await count(select(func.count()).select_from(User).where(User.is_admin.is_(True))),
        providers=await count(select(func.count()).select_from(Provider)),
        enabled_providers=await count(
            select(func.count()).select_from(Provider).where(Provider.is_enabled.is_(True))
        ),
        models=await count(select(func.count()).select_from(ProviderModel)),
        agents=await count(select(func.count()).select_from(AgentRecord)),
    )
    return AdminStatsResponse(stats=payload)


@router.get("/users", response_model=AdminUsersResponse)
async def list_users(
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminUsersResponse:
    result = await db.execute(select(User).order_by(User.created_at))
    return AdminUsersResponse(users=list(result.scalars().all()))


@router.patch("/users/{user_id}", response_model=AdminUsersResponse)
async def update_user(
    user_id: uuid.UUID,
    payload: AdminUserUpdate,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    target = await db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")

    if target.id == admin.id:
        if payload.is_admin is False:
            raise HTTPException(status_code=400, detail="You cannot remove your own administrator role.")
        if payload.is_disabled is True:
            raise HTTPException(status_code=400, detail="You cannot disable your own account.")

    if payload.is_approved is True:
        target.is_approved = True
        target.is_active = True
    if payload.is_disabled is not None:
        target.is_disabled = payload.is_disabled
        target.is_active = not payload.is_disabled
    if payload.is_active is not None and payload.is_disabled is None:
        target.is_active = payload.is_active
        target.is_disabled = not payload.is_active
    if payload.is_admin is not None:
        target.is_admin = payload.is_admin

    await audit_service.record(
        db,
        action="admin.user_update",
        actor_id=admin.id,
        target=str(target.id),
        detail=payload.model_dump(exclude_none=True),
    )
    await db.commit()

    result = await db.execute(select(User).order_by(User.created_at))
    return AdminUsersResponse(users=list(result.scalars().all()))


@router.delete("/users/{user_id}", response_model=AdminUsersResponse)
async def delete_user(
    user_id: uuid.UUID,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminUsersResponse:
    target = await db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found.")

    if target.id == admin.id:
        raise HTTPException(status_code=400, detail="You cannot delete your own account.")

    admin_count = int(
        (await db.execute(select(func.count()).select_from(User).where(User.is_admin.is_(True)))).scalar_one()
    )
    if target.is_admin and admin_count <= 1:
        raise HTTPException(
            status_code=400, detail="You cannot delete the last administrator."
        )

    file_rows = (
        await db.execute(select(UploadedFile).where(UploadedFile.owner_id == target.id))
    ).scalars().all()
    for row in file_rows:
        try:
            (upload_root() / row.stored_name).unlink(missing_ok=True)
        except OSError:
            pass

    await audit_service.record(
        db,
        action="admin.user_delete",
        actor_id=admin.id,
        target=str(target.id),
        detail={"email": target.email},
    )
    await db.delete(target)
    await db.commit()

    result = await db.execute(select(User).order_by(User.created_at))
    return AdminUsersResponse(users=list(result.scalars().all()))
