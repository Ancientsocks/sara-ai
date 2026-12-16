"""Shared document context builder for chat and voice.

Both text chat and the live voice assistant resolve the user's documents and
retrieve passages through this module, so there is one owner-scoped document
pipeline:

* documents in the conversation's project,
* files the user uploaded in this conversation (found in message attachment
  links, which carry the stored file name),
* documents the user explicitly selected by id.

Every query filters by ``UploadedFile.owner_id == user_id`` and only reads the
conversation when it belongs to that user, so another user's documents can
never enter the context.
"""

from __future__ import annotations

import logging
import re
import uuid
from typing import Any, Dict, Iterable, List, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models import Conversation, Message, UploadedFile
from services import document_index

logger = logging.getLogger("sara.documents.context")

_UPLOAD_PATH = re.compile(r"/uploads/([A-Za-z0-9._-]+)")

# Old assistant replies that wrongly refused document access. They are removed
# from the history sent to a model once document content is available, so the
# model does not copy the refusal.
_REFUSAL_PATTERNS = (
    re.compile(r"can(?:'|no)?t\s+(?:directly\s+)?(?:open|read|access|view)\s+(?:or\s+\w+\s+)?(?:files?|documents?|pdfs?|attachments?)", re.I),
    re.compile(r"cannot\s+(?:directly\s+)?(?:open|read|access|view)\s+(?:files?|documents?|pdfs?|attachments?)", re.I),
    re.compile(r"unable\s+to\s+(?:open|read|access|view)\s+(?:files?|documents?|pdfs?|attachments?)", re.I),
    re.compile(r"don(?:'|no)?t\s+have\s+(?:the\s+)?(?:ability|access)\s+to\s+(?:open|read|access|view)\s+(?:files?|documents?|pdfs?)", re.I),
    re.compile(r"(?:can't|can not|cannot)\s+(?:directly\s+)?(?:read|open|access)\s+(?:the\s+)?(?:attached|uploaded)", re.I),
    re.compile(r"copy\s+and\s+paste\s+sections?\s+of\s+(?:it|the\s+(?:file|document|pdf))", re.I),
)


def looks_like_document_refusal(text: str) -> bool:
    value = text or ""
    return any(pattern.search(value) for pattern in _REFUSAL_PATTERNS)


def strip_attachment_block(text: str) -> str:
    """Remove the frontend's ``Attached file(s): ...`` links from a turn."""

    value = text or ""
    marker = "\n\nAttached file"
    index = value.rfind(marker)
    if index != -1:
        value = value[:index].rstrip()
    elif value.startswith("Attached file"):
        value = ""
    return value


def clean_history(
    history: Iterable[Dict[str, str]], *, documents: bool
) -> List[Dict[str, str]]:
    """Clean history sent to a model.

    Attachment link blocks are removed when the conversation has documents, and
    old assistant refusals to read documents are dropped so the model does not
    repeat them. The stored messages in the database are never changed.
    """

    cleaned: List[Dict[str, str]] = []
    for item in history:
        role = item.get("role")
        content = item.get("content") or ""
        if not content.strip():
            continue
        if role == "user":
            if documents:
                content = strip_attachment_block(content).strip()
            if not content:
                continue
        elif role == "assistant":
            if documents and looks_like_document_refusal(content):
                logger.info("Removed an outdated document refusal from model history")
                continue
        cleaned.append({"role": role, "content": content})
    return cleaned


async def resolve_documents(
    session: AsyncSession,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    document_ids: Optional[Sequence[Any]] = None,
) -> List[UploadedFile]:
    """Return the owner-scoped documents linked to one conversation."""

    conversation = await session.get(Conversation, conversation_id)
    if conversation is None or conversation.user_id != user_id:
        return []

    rows: List[UploadedFile] = []
    seen: set[uuid.UUID] = set()

    def add(items: Iterable[UploadedFile]) -> None:
        for row in items:
            if row.owner_id != user_id or row.id in seen:
                continue
            seen.add(row.id)
            rows.append(row)

    if conversation.project_id is not None:
        project_files = await session.execute(
            select(UploadedFile)
            .where(
                UploadedFile.project_id == conversation.project_id,
                UploadedFile.owner_id == user_id,
            )
            .order_by(UploadedFile.created_at)
        )
        add(project_files.scalars().all())

    stored_names: List[str] = []
    contents = await session.execute(
        select(Message.content).where(Message.conversation_id == conversation.id)
    )
    for content in contents.scalars().all():
        for name in _UPLOAD_PATH.findall(content or ""):
            if name not in stored_names:
                stored_names.append(name)
    if stored_names:
        referenced = await session.execute(
            select(UploadedFile)
            .where(
                UploadedFile.stored_name.in_(stored_names),
                UploadedFile.owner_id == user_id,
            )
            .order_by(UploadedFile.created_at)
        )
        add(referenced.scalars().all())

    wanted: List[uuid.UUID] = []
    for item in document_ids or []:
        try:
            wanted.append(item if isinstance(item, uuid.UUID) else uuid.UUID(str(item)))
        except (ValueError, TypeError):
            continue
    if wanted:
        explicit = await session.execute(
            select(UploadedFile)
            .where(
                UploadedFile.id.in_(wanted),
                UploadedFile.owner_id == user_id,
            )
            .order_by(UploadedFile.created_at)
        )
        add(explicit.scalars().all())

    # Re-uploading the same file creates a new row. Keep only the newest copy
    # of each file name so duplicate passages do not crowd the context.
    newest: Dict[str, UploadedFile] = {}
    for row in rows:
        key = (row.filename or "").lower()
        previous = newest.get(key)
        if previous is None:
            newest[key] = row
        elif row.created_at and previous.created_at and row.created_at > previous.created_at:
            newest[key] = row
    deduped: List[UploadedFile] = []
    seen_names: set[str] = set()
    for row in rows:
        key = (row.filename or "").lower()
        if key in seen_names:
            continue
        seen_names.add(key)
        deduped.append(newest[key])
    return deduped


async def ensure_documents_ready(
    session: AsyncSession, rows: Sequence[UploadedFile]
) -> List[Dict[str, Any]]:
    """Make sure every resolved document is indexed and report its status."""

    statuses: List[Dict[str, Any]] = []
    for row in rows:
        result = await document_index.ensure_indexed(session, row)
        ok = bool(result.get("ok"))
        statuses.append(
            {
                "file_id": str(row.id),
                "filename": row.filename,
                "ok": ok,
                "page_count": row.page_count,
                "method": row.extraction_method,
                "message": None
                if ok
                else (result.get("message") or row.extraction_message or "Extraction failed."),
            }
        )
    return statuses


async def build_context(
    session: AsyncSession,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    query: str,
    *,
    document_ids: Optional[Sequence[Any]] = None,
    max_chars: Optional[int] = None,
    max_chunks: int = 8,
    page_number: Optional[int] = None,
) -> Dict[str, Any]:
    """Resolve documents and return retrieval context plus source metadata."""

    rows = await resolve_documents(session, user_id, conversation_id, document_ids)
    if not rows:
        return {
            "context": "",
            "files": 0,
            "file_names": [],
            "chunks": 0,
            "total_chunks": 0,
            "chars": 0,
            "errors": [],
            "failures": [],
            "sources": [],
            "has_documents": False,
            "has_context": False,
        }

    retrieval = await document_index.retrieve_context(
        session,
        rows,
        query,
        max_chars=max_chars,
        max_chunks=max_chunks,
        page_number=page_number,
    )
    failures = [
        {"filename": row.filename, "message": row.extraction_message}
        for row in rows
        if not row.extracted_text and row.extraction_message
    ]
    context = retrieval.get("context") or ""
    return {
        "context": context,
        "files": len(rows),
        "file_names": [row.filename for row in rows],
        "chunks": retrieval.get("chunks", 0),
        "total_chunks": retrieval.get("total_chunks", 0),
        "chars": len(context),
        "errors": retrieval.get("errors") or [],
        "failures": failures,
        "sources": retrieval.get("sources") or [],
        "has_documents": True,
        "has_context": bool(context),
    }
