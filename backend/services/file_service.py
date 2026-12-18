"""Uploaded-file storage.

Files live outside any static mount. Downloads go through ``/uploads/{name}``
with a short-lived HMAC signature, so a stored file cannot be fetched without
authorisation from the API.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import uuid
from pathlib import Path
from typing import Optional

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from core.security import sign_download_token
from models import Project, UploadedFile, User
from services import document_service

logger = logging.getLogger("sara.files")

SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]")


def upload_root() -> Path:
    root = Path(settings.upload_dir).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def sanitise_filename(name: str) -> str:
    cleaned = Path(name or "file").name
    cleaned = SAFE_NAME.sub("_", cleaned).strip("._") or "file"
    return cleaned[:200]


def public_url(row: UploadedFile) -> str:
    token = sign_download_token(row.stored_name)
    return f"/uploads/{row.stored_name}?token={token}"


def to_dict(row: UploadedFile) -> dict:
    return {
        "file_id": row.id,
        "filename": row.filename,
        "content_type": row.content_type,
        "file_size": row.file_size,
        "url": public_url(row),
        "has_text": bool(row.extracted_text),
        "text_chars": len(row.extracted_text or ""),
        "extraction_message": row.extraction_message,
        "extraction_method": row.extraction_method,
        "page_count": row.page_count,
        "project_id": row.project_id,
        "uploaded_at": row.created_at,
    }


async def save_upload(
    session: AsyncSession,
    owner: User,
    upload: UploadFile,
    project_id: Optional[uuid.UUID] = None,
) -> UploadedFile:
    if project_id is not None:
        project = await session.get(Project, project_id)
        if project is None or project.owner_id != owner.id:
            raise HTTPException(status_code=404, detail="Project not found.")
    original = sanitise_filename(upload.filename or "file")
    suffix = Path(original).suffix[:16]
    stored_name = f"{uuid.uuid4().hex}{suffix}"
    destination = upload_root() / stored_name

    size = 0
    limit = settings.max_upload_bytes
    try:
        with destination.open("wb") as handle:
            while True:
                chunk = await upload.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    raise HTTPException(
                        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        detail={
                            "error": "file_too_large",
                            "message": f"Files may not exceed {settings.max_upload_size_mb} MB.",
                        },
                    )
                await asyncio.to_thread(handle.write, chunk)
    except Exception:
        destination.unlink(missing_ok=True)
        raise

    if size == 0:
        destination.unlink(missing_ok=True)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "empty_file", "message": "The uploaded file is empty."},
        )

    # Text extraction, chunking and embeddings are done by document_index so
    # the stored file, its chunks and the extracted text are always in sync.
    row = UploadedFile(
        owner_id=owner.id,
        stored_name=stored_name,
        filename=original,
        content_type=upload.content_type or "application/octet-stream",
        file_size=size,
        project_id=project_id,
    )
    session.add(row)
    await session.flush()
    logger.info("Stored upload id=%s size=%s bytes", row.id, size)
    return row


async def list_files(
    session: AsyncSession,
    user: User,
    *,
    project_id: Optional[uuid.UUID] = None,
    unassigned: bool = False,
) -> list[UploadedFile]:
    query = (
        select(UploadedFile)
        .where(UploadedFile.owner_id == user.id)
        .order_by(UploadedFile.created_at.desc())
    )
    if project_id is not None:
        query = query.where(UploadedFile.project_id == project_id)
    elif unassigned:
        query = query.where(UploadedFile.project_id.is_(None))
    result = await session.execute(query)
    return list(result.scalars().all())


async def get_file(session: AsyncSession, file_id: uuid.UUID, user: User) -> UploadedFile:
    row = await session.get(UploadedFile, file_id)
    if row is None:
        raise HTTPException(status_code=404, detail="File not found.")
    if row.owner_id != user.id:
        raise HTTPException(status_code=404, detail="File not found.")
    return row


async def delete_file(session: AsyncSession, row: UploadedFile) -> None:
    path = upload_root() / row.stored_name
    await session.delete(row)
    await session.flush()
    try:
        path.unlink(missing_ok=True)
    except OSError:
        logger.warning("Could not remove stored file %s", row.stored_name)


def resolve_stored_path(stored_name: str) -> Optional[Path]:
    if not stored_name or "/" in stored_name or "\\" in stored_name or stored_name.startswith("."):
        return None
    path = (upload_root() / stored_name).resolve()
    if path.parent != upload_root():
        return None
    if not path.is_file():
        return None
    return path


def download_headers(filename: str) -> dict:
    safe = filename.replace('"', "'")
    return {
        "Content-Disposition": f'attachment; filename="{safe}"',
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    }
