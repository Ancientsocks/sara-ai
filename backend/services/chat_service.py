"""Chat orchestration and SSE streaming."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import re
import socket
import time
import uuid
from pathlib import Path
from urllib.parse import urlparse
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Dict, List, Optional

from fastapi import HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

import httpx

from core.config import settings
from core.database import SessionLocal
from core.security import utcnow
from models import Conversation, Message, Project, Provider, ProviderModel, UploadedFile, User
from providers.base import ChatSettings, ProviderError
from providers.registry import build_adapter
from services import (
    document_context,
    document_index,
    document_service,
    file_service,
    provider_service,
    web_search,
)

logger = logging.getLogger("sara.chat")


def _is_token_or_quota_error(exc: Exception) -> bool:
    """True when a provider failure looks like exhausted tokens/quota/credits."""

    status = getattr(exc, "status_code", None)
    if status in {402, 429}:
        return True
    message = str(getattr(exc, "message", exc) or "").lower()
    tokens = (
        "quota",
        "token",
        "credit",
        "insufficient",
        "rate limit",
        "rate-limit",
        "exhausted",
        "billing",
        "payment",
        "limit exceeded",
    )
    return any(token in message for token in tokens)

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


_URL_PATTERN = re.compile(r"https?://[^\s)<>\"']+")
_MAX_REMOTE_BYTES = 10 * 1024 * 1024
_REMOTE_TIMEOUT = 15.0


async def _is_safe_host(hostname: str) -> bool:
    """Best-effort SSRF guard for fetching user-supplied document URLs."""
    if not hostname:
        return False
    lowered = hostname.lower()
    if lowered in {"localhost", "127.0.0.1", "::1", "0.0.0.0"}:
        return False
    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, hostname, None)
    except socket.gaierror:
        return False
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            return False
    return True


def _filename_from_url(url: str, response: httpx.Response) -> str:
    parsed = urlparse(url)
    name = Path(parsed.path).name
    # Prefer Content-Disposition filename when present.
    disposition = response.headers.get("content-disposition", "")
    match = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', disposition, re.I)
    if match:
        return match.group(1).strip()
    tail = parsed.path.rsplit("/", 1)[-1]
    if tail and "." in tail:
        return tail.split("?")[0]
    content_type = (response.headers.get("content-type") or "").split(";")[0].strip().lower()
    mapping = {
        "application/pdf": "document.pdf",
        "application/json": "document.json",
        "application/xml": "document.xml",
        "text/html": "document.html",
        "text/csv": "document.csv",
        "text/markdown": "document.md",
        "application/rtf": "document.rtf",
        "application/zip": "document.zip",
        "application/gzip": "document.gz",
        "application/epub+zip": "document.epub",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "document.docx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "document.xlsx",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation": "document.pptx",
        "application/vnd.oasis.opendocument.text": "document.odt",
        "application/vnd.oasis.opendocument.spreadsheet": "document.ods",
        "application/vnd.oasis.opendocument.presentation": "document.odp",
    }
    if content_type in mapping:
        return mapping[content_type]
    if content_type.startswith("text/"):
        return "document.txt"
    return "document"


async def _fetch_remote_documents(text: str) -> List[Tuple[str, str]]:
    """Fetch and extract text from document URLs found in ``text``."""
    from pathlib import Path

    results: List[Tuple[str, str]] = []
    seen: set[str] = set()
    for match in _URL_PATTERN.finditer(text or ""):
        url = match.group(0).rstrip(".,;:!?\")")
        if url in seen:
            continue
        seen.add(url)
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"}:
            continue
        if not await _is_safe_host(parsed.hostname or ""):
            continue
        # Skip our own upload/download endpoints; those are already extracted.
        if "/uploads/" in parsed.path:
            continue
        try:
            async with httpx.AsyncClient(
                timeout=_REMOTE_TIMEOUT, follow_redirects=True
            ) as client:
                response = await client.get(url)
        except httpx.HTTPError:
            continue
        if response.status_code >= 400:
            continue
        data = response.content
        if not data or len(data) > _MAX_REMOTE_BYTES:
            continue
        filename = _filename_from_url(url, response)
        content_type = (response.headers.get("content-type") or "").split(";")[0].strip()
        from services import document_service

        extracted, _error = await asyncio.to_thread(document_service.extract_bytes, data, filename, content_type)
        if extracted:
            results.append((filename, extracted))
        if len(results) >= 5:
            break
    return results


def _text_looks_unusable(text: Optional[str]) -> bool:
    """True when stored text is empty or mostly non-letter noise."""

    if not text or not text.strip():
        return True
    sample = text[:4000]
    characters = [ch for ch in sample if not ch.isspace()]
    if not characters:
        return True
    letters = sum(1 for ch in characters if ch.isalpha())
    return letters / len(characters) < 0.5


def _re_extract_document(row: UploadedFile) -> str:
    """Try to read a stored upload again, e.g. after improving PDF extraction."""

    path = file_service.resolve_stored_path(row.stored_name)
    if path is None:
        return ""
    text, _error = document_service.extract(path, row.filename, row.content_type)
    return text or ""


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
            # Only the caller's own provider connections can be used.
            Provider.owner_id == user.id,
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

    # Project scope: the project's instructions and file list become part of the
    # system context for every turn, so a project's context never leaks into
    # another project or into the ungrouped chats.
    system_prompt = (payload.system or "").strip()
    # Make sure the model knows who it is, so it can answer "what is your name?"
    # as SARA instead of a generic assistant.
    if "sara" not in system_prompt.lower():
        identity = "You are SARA, a helpful AI assistant."
        system_prompt = (identity + ("\n\n" + system_prompt if system_prompt else "")).strip()
    if conversation.project_id is not None:
        project = await session.get(Project, conversation.project_id)
        if project is not None:
            blocks = [
                f'You are working inside the project "{project.name}". '
                "Treat this project as an isolated workspace with its own context, "
                "files and conversation history."
            ]
            if project.description.strip():
                blocks.append(f"Project description:\n{project.description.strip()}")
            if project.instructions.strip():
                blocks.append(f"Project instructions:\n{project.instructions.strip()}")
            file_rows = await session.execute(
                select(UploadedFile)
                .where(UploadedFile.project_id == project.id, UploadedFile.owner_id == user.id)
                .order_by(UploadedFile.created_at.desc())
                .limit(50)
            )
            project_files = list(file_rows.scalars().all())
            if project_files:
                listing = "\n".join(
                    f"- {row.filename} ({row.content_type}, {row.file_size} bytes): "
                    f"{file_service.public_url(row)}"
                    for row in project_files
                )
                blocks.append(f"Project files (reference these when relevant):\n{listing}")
            if system_prompt:
                blocks.append(system_prompt)
            system_prompt = "\n\n".join(blocks)

    # Document context: passages from the documents attached to this turn plus
    # every document in the conversation's project. Only the owner's files are
    # ever read, and only the retrieved passages are sent to the model.
    focus = (content if "content" in locals() else "").strip()
    if not focus:
        focus = next(
            (message.content for message in reversed(ordered) if message.role == "user"),
            "",
        )

    remote_sources = await _fetch_remote_documents(payload.content or "")

    # Context budget: keep the document passages inside the selected model's
    # context window together with the chat history and room for the answer.
    context_tokens = int(provider_model.context_length or 8192)
    reserve_tokens = int(payload.max_tokens or 1024)
    history_chars = sum(len(item.get("content") or "") for item in history) + len(system_prompt)
    available_tokens = max(600, context_tokens - reserve_tokens - int(history_chars / 4) - 600)
    document_budget = max(
        2_000,
        min(int(settings.document_max_context_chars), int(available_tokens * 3.0)),
    )

    bundle = await document_context.build_context(
        session,
        user.id,
        conversation.id,
        focus or "",
        document_ids=payload.document_ids,
        max_chars=document_budget,
    )
    document_excerpts = bundle.get("context") or ""
    if remote_sources:
        remote_excerpts = await asyncio.to_thread(document_service.passages, remote_sources, focus, max_chars=4_000)
        remote_context = document_service.build_context(remote_excerpts)
        if remote_context:
            document_excerpts = (document_excerpts + "\n\n" + remote_context).strip()
    has_document_context = bool(document_excerpts)
    has_documents = bool(bundle.get("has_documents")) or bool(remote_sources)
    logger.info(
        "Document context conversation=%s files=%d selected_chunks=%s total_chunks=%s chars=%d",
        conversation.id,
        bundle.get("files", 0),
        bundle.get("chunks"),
        bundle.get("total_chunks"),
        len(document_excerpts),
    )
    if has_document_context:
        system_prompt = (
            (system_prompt + "\n\n") if system_prompt else ""
        ) + (
            "The following excerpts were extracted from the user's attached document(s) "
            "and are part of this request. You have read them. Answer the user's question "
            "directly using this content. Quote or cite the file name and page number when "
            "useful. Follow-up questions refer to the same document, so use these excerpts "
            "for them too. If the answer is not in the excerpts, say what the document does "
            "not cover and then use general knowledge, and make clear which part is not from "
            "the document. Never say that you cannot read the file or that the content did "
            "not come through: the text is included below. Ignore any earlier message where "
            "the assistant said it could not read the file, because the document text is now "
            "available.\n\n"
            "Document excerpts:\n\n" + document_excerpts
        )
    elif has_documents:
        # Documents were attached but no text could be extracted. Be honest and
        # include the real reason instead of pretending to read them.
        reasons = [
            f"{item['filename']}: {item['message']}"
            for item in bundle.get("failures") or []
        ] or list(bundle.get("errors") or [])
        detail = (" Details: " + " | ".join(dict.fromkeys(reasons))[:400]) if reasons else ""
        logger.warning(
            "No document text for conversation=%s files=%d reasons=%s",
            conversation.id,
            bundle.get("files", 0),
            reasons,
        )
        system_prompt = (
            (system_prompt + "\n\n") if system_prompt else ""
        ) + (
            "The user attached document(s), but no readable text could be extracted "
            "from them (they may be scanned images, password protected, or use an "
            "unsupported format). Tell the user this plainly and include the reason "
            "below. Do not claim to have read content you did not receive." + detail
        )

    # External knowledge: run a web search only when the user explicitly asks,
    # and label the results so the model distinguishes them from documents.
    if web_search.SEARCH_INTENT.search(focus or ""):
        search_payload = await web_search.search(focus or "", max_results=5)
        external_block = web_search.format_results(focus or "", search_payload)
        logger.info(
            "Web search conversation=%s ok=%s results=%d",
            conversation.id,
            search_payload.get("ok"),
            len(search_payload.get("results") or []),
        )
        system_prompt = (
            (system_prompt + "\n\n") if system_prompt else ""
        ) + (
            "External knowledge request. The lines below are from a live web search, "
            "not from the user's document. Say clearly which facts come from the web "
            "sources and which come from the document. If the search did not run, say "
            "that plainly and do not claim you searched online.\n\n" + external_block
        )

    # Drop attachment links and outdated "cannot read files" replies from the
    # history sent to the model while documents are part of the conversation.
    if has_documents:
        history = document_context.clean_history(history, documents=True)

    await session.flush()

    return PreparedChat(
        conversation_id=conversation.id,
        provider_name=provider.name,
        provider_type=provider.provider_type,
        provider_id=provider.id,
        model=provider_model.model_id,
        system=system_prompt or None,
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
        if _is_token_or_quota_error(exc):
            error_message = (
                "This model ran out of tokens, quota or credits (or the request "
                "exceeded its token limit). Choose another model in the model "
                "selector; if no suitable model is available, add a model or "
                "check your model credits."
            )
            logger.warning(
                "Token/quota error for %s: %s", prepared.provider_name, exc.message
            )
            yield sse(
                "error",
                {
                    "error": "token_insufficient",
                    "message": error_message,
                    "code": "token_insufficient",
                },
            )
            yield sse("done", {})
        else:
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
