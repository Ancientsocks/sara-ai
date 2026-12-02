"""File management endpoints."""

from __future__ import annotations

import uuid
from typing import List

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import get_db
from core.dependencies import get_current_user
from core.security import verify_download_token
from models import UploadedFile, User
from services import file_service

router = APIRouter(tags=["files"])


@router.get("/files", response_model=List[dict])
async def list_files(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> List[dict]:
    rows = await file_service.list_files(db, user)
    return [file_service.to_dict(row) for row in rows]


@router.post("/files/upload", status_code=status.HTTP_201_CREATED)
async def upload_file(
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    row = await file_service.save_upload(db, user, file)
    await db.commit()
    await db.refresh(row)
    return file_service.to_dict(row)


@router.delete("/files/{file_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_file(
    file_id: uuid.UUID,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    row = await file_service.get_file(db, file_id, user)
    await file_service.delete_file(db, row)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


download_router = APIRouter(tags=["files"])


@download_router.get("/uploads/{stored_name}")
async def download_file(
    stored_name: str,
    token: str = "",
    db: AsyncSession = Depends(get_db),
):
    if not verify_download_token(stored_name, token):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error": "invalid_download_token", "message": "This download link is invalid or expired."},
        )
    path = file_service.resolve_stored_path(stored_name)
    if path is None:
        raise HTTPException(status_code=404, detail="File not found.")
    result = await db.execute(select(UploadedFile).where(UploadedFile.stored_name == stored_name))
    row = result.scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="File not found.")
    return FileResponse(
        path,
        media_type=row.content_type,
        filename=row.filename,
        headers=file_service.download_headers(row.filename),
    )
