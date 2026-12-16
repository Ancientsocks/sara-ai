"""Real-time speech-to-speech voice sessions.

The browser streams 16 kHz PCM to this server over a WebSocket. The server
relays it to a real-time provider (Gemini Live API) over a second WebSocket and
relays 24 kHz PCM back. The provider key never leaves the server.

``LiveProvider`` is the interface. ``GeminiLiveProvider`` is the only
implementation today; another provider can be added without changing the route
or the browser protocol.

Browser protocol (JSON text frames):

  client -> server
    {"type": "start", "conversation_id": "...", "system": "...", "voice": "..."}
    {"type": "audio", "data": "<base64 pcm16 16 kHz>"}
    {"type": "text", "text": "..."}
    {"type": "stop"}

  server -> client
    {"type": "ready", "model": "...", "voice": "..."}
    {"type": "audio", "data": "<base64 pcm16 24 kHz>"}
    {"type": "user", "text": "..."}
    {"type": "assistant", "text": "..."}
    {"type": "interrupted"}
    {"type": "turnComplete"}
    {"type": "turn", "user": "...", "assistant": "...", "status": "complete"}
    {"type": "reconnecting"}
    {"type": "error", "message": "..."}
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import websockets
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from core.database import SessionLocal
from core.security import decrypt_secret, utcnow
from models import Conversation, Message, Project, Provider, ProviderModel
from services import document_context, web_search

logger = logging.getLogger("sara.live_voice")

GEMINI_WS_URL = (
    "wss://generativelanguage.googleapis.com/ws/"
    "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
)

# Spoken replies must not read Markdown aloud.
VOICE_INSTRUCTION = (
    "You are SARA in a live voice conversation. Speak naturally, warmly and "
    "conversationally. Keep most answers to two or three sentences unless the "
    "user asks for detail. Never use Markdown, bullet lists, code fences, "
    "tables or emoji: every word you write is spoken aloud. If the user starts "
    "talking, stop and listen.\n\n"
    "When the conversation has uploaded documents, use the search_documents tool "
    "to read the relevant passages before you answer. The documents are readable; "
    "never say that you cannot open, access or read uploaded files, and never ask "
    "the user to copy and paste document text. Use the same documents for follow-up "
    "questions without asking the user to repeat the file name. Mention the file "
    "name and page number naturally when it helps, for example 'on page twelve'. "
    "If a document has no readable text, explain the real reason.\n\n"
    "You may answer general questions from your own knowledge. When the user asks "
    "to search online or wants current information, call the web_search tool. State "
    "clearly what comes from the user's document and what comes from the web or "
    "general knowledge. Never claim that you searched online unless the web_search "
    "tool returned results; if the search failed, say that plainly.\n\n"
    "When the user asks to end or stop the voice chat, says they want to finish "
    "or hang up, call the end_voice tool immediately and stop talking. The app "
    "then returns the user to the text chat."
)

SEARCH_DOCUMENTS_TOOL = {
    "name": "search_documents",
    "description": (
        "Search the user's uploaded documents in this conversation and return the "
        "most relevant passages with file name, page number and section. Call this "
        "before answering any question about a document, including follow-up "
        "questions and requests about a specific page."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "query": {
                "type": "STRING",
                "description": "Short search query from the user's question.",
            },
            "page": {
                "type": "INTEGER",
                "description": "Optional page number to read when the user names a page.",
            },
        },
        "required": ["query"],
    },
}

WEB_SEARCH_TOOL = {
    "name": "web_search",
    "description": (
        "Search the web for current or external information. Use only when the user "
        "asks to search online, compare with current information, or needs facts "
        "beyond the uploaded documents."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "query": {"type": "STRING", "description": "The web search query."},
        },
        "required": ["query"],
    },
}

END_VOICE_TOOL = {
    "name": "end_voice",
    "description": (
        "End the live voice session and return the user to the text chat. Call "
        "this only when the user asks to end or stop voice chat or hang up."
    ),
    "parameters": {"type": "OBJECT", "properties": {}},
}


class LiveVoiceError(Exception):
    """A voice failure with a safe, user-visible message."""

    def __init__(self, message: str, model_rejected: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.model_rejected = model_rejected


@dataclass
class LiveSessionConfig:
    user_id: uuid.UUID
    conversation_id: uuid.UUID
    system: str
    voice: str
    language: str
    history: List[Dict[str, str]] = field(default_factory=list)
    document_ids: List[str] = field(default_factory=list)
    has_documents: bool = False
    max_seconds: int = 15 * 60


@dataclass
class LiveCredentials:
    api_key: str
    model: str
    fallbacks: List[str]
    voice: str


# --- Provider-independent helpers ---------------------------------------------------


def build_setup(
    model: str,
    config: LiveSessionConfig,
    resumption_handle: Optional[str] = None,
) -> Dict[str, Any]:
    """Build the first message of a Gemini Live session."""

    setup: Dict[str, Any] = {
        "model": f"models/{model}",
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "temperature": 1.0,
            "speechConfig": {
                "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": config.voice}},
                "languageCode": config.language,
            },
        },
        "systemInstruction": {"parts": [{"text": config.system}]},
        "inputAudioTranscription": {},
        "outputAudioTranscription": {},
        "realtimeInputConfig": {
            "automaticActivityDetection": {
                "disabled": False,
                "startOfSpeechSensitivity": "START_SENSITIVITY_HIGH",
                "endOfSpeechSensitivity": "END_SENSITIVITY_HIGH",
                "prefixPaddingMs": 100,
                "silenceDurationMs": 600,
            },
            # The user's voice cancels SARA's current answer.
            "activityHandling": "START_OF_ACTIVITY_INTERRUPTS",
            "turnCoverage": "TURN_INCLUDES_AUDIO_ACTIVITY_AND_ALL_VIDEO",
        },
        "contextWindowCompression": {"slidingWindow": {"targetTokens": 20_000}},
    }
    declarations: List[Dict[str, Any]] = []
    if config.has_documents:
        declarations.append(SEARCH_DOCUMENTS_TOOL)
    declarations.append(WEB_SEARCH_TOOL)
    declarations.append(END_VOICE_TOOL)
    if declarations:
        setup["tools"] = [{"functionDeclarations": declarations}]
    if resumption_handle:
        setup["sessionResumption"] = {"handle": resumption_handle}
    return {"setup": setup}


def parse_server_message(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Turn one provider message into provider-independent events."""

    events: List[Dict[str, Any]] = []
    if not isinstance(data, dict):
        return events

    if "setupComplete" in data:
        events.append({"type": "ready"})

    content = data.get("serverContent") or {}
    if isinstance(content, dict):
        for part in ((content.get("modelTurn") or {}).get("parts") or []):
            if not isinstance(part, dict):
                continue
            inline = part.get("inlineData") or {}
            if inline.get("data"):
                events.append(
                    {
                        "type": "audio",
                        "data": inline["data"],
                        "mimeType": inline.get("mimeType"),
                    }
                )
            elif part.get("text"):
                events.append({"type": "assistantText", "text": part["text"]})

        input_transcription = content.get("inputTranscription") or {}
        if input_transcription.get("text"):
            events.append({"type": "userText", "text": input_transcription["text"]})

        output_transcription = content.get("outputTranscription") or {}
        if output_transcription.get("text"):
            events.append({"type": "assistantText", "text": output_transcription["text"]})

        if content.get("interrupted"):
            events.append({"type": "interrupted"})
        if content.get("turnComplete"):
            events.append({"type": "turnComplete"})
        if content.get("generationComplete"):
            events.append({"type": "generationComplete"})

    if data.get("goAway"):
        events.append({"type": "goAway"})

    resumption = data.get("sessionResumptionUpdate") or {}
    if resumption.get("newHandle"):
        events.append({"type": "resumption", "handle": resumption["newHandle"]})

    usage = data.get("usageMetadata")
    if isinstance(usage, dict):
        events.append({"type": "usage", "usage": usage})

    tool_call = data.get("toolCall")
    if isinstance(tool_call, dict):
        calls = tool_call.get("functionCalls") or []
        if calls:
            events.append({"type": "toolCall", "calls": calls})

    error = data.get("error")
    if isinstance(error, dict):
        events.append(
            {
                "type": "providerError",
                "message": str(error.get("message") or "The voice provider reported an error."),
                "status": error.get("code"),
            }
        )
    return events


def compose_system(
    client_system: str, project: Optional[Project], documents: str = ""
) -> str:
    """SARA's voice instructions plus the project scope and document block."""

    blocks: List[str] = []
    if project is not None:
        blocks.append(
            f'You are working inside the project "{project.name}". Treat this '
            "project as an isolated workspace with its own context, files and "
            "conversation history."
        )
        if project.description.strip():
            blocks.append(f"Project description:\n{project.description.strip()}")
        if project.instructions.strip():
            blocks.append(f"Project instructions:\n{project.instructions.strip()}")
    if client_system.strip():
        blocks.append(client_system.strip())
    if documents.strip():
        blocks.append(documents.strip())
    blocks.append(VOICE_INSTRUCTION)
    return "\n\n".join(blocks)


def document_instructions(statuses: List[Dict[str, Any]]) -> str:
    """Spoken-aware instructions for the documents linked to this conversation."""

    if not statuses:
        return ""
    readable = [item for item in statuses if item.get("ok")]
    failed = [item for item in statuses if not item.get("ok")]
    blocks: List[str] = []
    if readable:
        listing = "; ".join(
            item["filename"]
            + (f" ({item['page_count']} pages)" if item.get("page_count") else "")
            for item in readable
        )
        blocks.append(
            "The user uploaded these documents in this conversation and they are "
            f"readable: {listing}. Call search_documents to read relevant passages "
            "before answering about them. Never say that you cannot open or read "
            "files. Follow-up questions refer to the same documents."
        )
    if failed:
        reasons = "; ".join(
            f"{item['filename']}: {item.get('message') or 'extraction failed'}"
            for item in failed
        )
        blocks.append(
            "These documents could not be read: "
            + reasons
            + ". If the user asks about them, explain this real reason plainly and "
            "do not claim to have read them."
        )
    return "\n\n".join(blocks)


def _title_from(text: str) -> str:
    clean = " ".join(text.split())
    return (clean[:57] + "…") if len(clean) > 58 else clean or "New chat"


# --- Persistence --------------------------------------------------------------------


async def persist_turn(
    config: LiveSessionConfig,
    model: str,
    user_text: str,
    assistant_text: str,
    status: str = "complete",
) -> None:
    """Save one spoken turn as normal chat messages.

    The live voice model is stored on the message and in the conversation
    metadata only. It is never written to ``conversation.model`` because that
    field holds the text chat model; writing a voice model there made the chat
    report "model unavailable".
    """

    user_text = user_text.strip()
    assistant_text = assistant_text.strip()
    if not user_text and not assistant_text:
        return

    async with SessionLocal() as session:
        conversation = await session.get(Conversation, config.conversation_id)
        if conversation is None or conversation.user_id != config.user_id:
            return
        if user_text:
            session.add(
                Message(
                    conversation_id=conversation.id,
                    role="user",
                    content=user_text,
                    status="complete",
                    provider="google",
                    model=model,
                )
            )
        if assistant_text:
            session.add(
                Message(
                    conversation_id=conversation.id,
                    role="assistant",
                    content=assistant_text,
                    status=status,
                    provider="google",
                    model=model,
                )
            )
        if user_text and conversation.title in {"", "New chat"}:
            conversation.title = _title_from(user_text)
        conversation.meta = {**(conversation.meta or {}), "voice_model": model}
        conversation.last_message_at = utcnow()
        conversation.updated_at = utcnow()
        await session.commit()


async def load_history(session: AsyncSession, conversation: Conversation) -> List[Dict[str, str]]:
    result = await session.execute(
        select(Message)
        .where(Message.conversation_id == conversation.id)
        .order_by(Message.created_at.desc())
        .limit(20)
    )
    rows = list(result.scalars().all())
    rows.reverse()
    return [
        {"role": row.role, "content": row.content}
        for row in rows
        if row.role in {"user", "assistant"} and row.content.strip() and row.status != "error"
    ]


VOICE_NAMES = [
    "Aoede",
    "Puck",
    "Charon",
    "Kore",
    "Fenrir",
    "Leda",
    "Orus",
    "Zephyr",
]


def configured_voice_models() -> List[str]:
    """The server's voice model order, best first, without duplicates."""

    raw = [settings.live_voice_model.strip()]
    raw += [item.strip() for item in settings.live_voice_fallback_models.split(",")]
    seen: set[str] = set()
    models: List[str] = []
    for item in raw:
        if item and item not in seen:
            seen.add(item)
            models.append(item)
    return models


def _clean_model_id(value: Optional[str]) -> Optional[str]:
    text = (value or "").strip()
    if not text or len(text) > 128:
        return None
    if any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-" for ch in text):
        return None
    return text


async def _user_google_provider(
    session: AsyncSession, user_id: Optional[object]
) -> Optional[Provider]:
    query = select(Provider).where(
        Provider.provider_type == "google", Provider.is_enabled.is_(True)
    )
    if user_id is not None:
        query = query.where(Provider.owner_id == user_id)
    result = await session.execute(query.order_by(Provider.is_default.desc(), Provider.name))
    return result.scalars().first()


async def voice_options(session: AsyncSession, user_id: object) -> Dict[str, Any]:
    """Voice model choices for one user, separate from the text chat models."""

    configured = configured_voice_models()
    if not configured:
        configured = ["gemini-3.8-live"]
    selected_model = configured[0]
    selected_voice = settings.live_voice_name.strip() or "Aoede"
    provider = await _user_google_provider(session, user_id)
    if provider is not None:
        extra = provider.extra_config or {}
        selected_model = str(extra.get("live_model") or selected_model).strip()
        selected_voice = str(extra.get("live_voice") or selected_voice).strip()

    discovered: List[str] = []
    if provider is not None:
        rows = await session.execute(
            select(ProviderModel)
            .where(
                ProviderModel.provider_id == provider.id,
                ProviderModel.is_enabled.is_(True),
                ProviderModel.verification_status != "unavailable",
            )
            .order_by(ProviderModel.model_id)
        )
        for row in rows.scalars().all():
            capabilities = row.capabilities or {}
            methods = (row.raw_metadata or {}).get("supportedGenerationMethods") or []
            lowered = row.model_id.lower()
            if (
                capabilities.get("live")
                or capabilities.get("voice")
                or "bidiGenerateContent" in methods
                or "live" in lowered
                or "native-audio" in lowered
            ):
                discovered.append(row.model_id)

    ordered: List[str] = list(configured)
    for item in discovered:
        if item not in ordered:
            ordered.append(item)
    if selected_model and selected_model not in ordered:
        ordered.append(selected_model)

    models = [
        {
            "id": item,
            "label": item.replace("-", " ").replace("_", " ").title(),
            "recommended": index == 0,
        }
        for index, item in enumerate(ordered)
    ]
    if selected_model not in ordered:
        selected_model = ordered[0]
    if selected_voice not in VOICE_NAMES:
        selected_voice = VOICE_NAMES[0]
    return {
        "models": models,
        "selected_model": selected_model,
        "voices": list(VOICE_NAMES),
        "selected_voice": selected_voice,
    }


async def save_voice_options(
    session: AsyncSession,
    user_id: object,
    model: Optional[str] = None,
    voice: Optional[str] = None,
) -> Dict[str, Any]:
    """Store the user's separate voice model/voice on their Google connection."""

    provider = await _user_google_provider(session, user_id)
    if provider is None:
        raise LiveVoiceError(
            "Add an enabled Google Gemini connection before you choose a voice model."
        )
    options = await voice_options(session, user_id)
    allowed_models = {item["id"] for item in options["models"]}
    update: Dict[str, Any] = {}
    if model is not None:
        cleaned = _clean_model_id(model)
        if cleaned is None or cleaned not in allowed_models:
            raise LiveVoiceError("That voice model is not available for your connection.")
        update["live_model"] = cleaned
    if voice is not None:
        cleaned_voice = voice.strip()
        if cleaned_voice not in VOICE_NAMES:
            raise LiveVoiceError("That voice name is not available.")
        update["live_voice"] = cleaned_voice
    provider.extra_config = {**(provider.extra_config or {}), **update}
    await session.commit()
    return await voice_options(session, user_id)


async def resolve_credentials(
    session: AsyncSession,
    user_id: Optional[object] = None,
    model_override: Optional[str] = None,
    voice_override: Optional[str] = None,
) -> LiveCredentials:
    """Find the Google key, live model and voice.

    Order: the user's own enabled Google connection, then the server environment.
    A server environment key is never used to bill another user's session
    silently: when set it is the operator's shared key, when unset each user
    must add their own Google Gemini connection.
    """

    api_key = (settings.gemini_api_key or settings.google_api_key or "").strip()
    defaults = configured_voice_models() or ["gemini-3.8-live"]
    model = defaults[0]
    voice = settings.live_voice_name.strip() or "Aoede"

    provider = await _user_google_provider(session, user_id)
    if provider is not None:
        extra = provider.extra_config or {}
        if not api_key:
            api_key = (decrypt_secret(provider.api_key_encrypted) or "").strip()
        model = str(extra.get("live_model") or model).strip()
        voice = str(extra.get("live_voice") or voice).strip()

    if not api_key:
        raise LiveVoiceError(
            "No Google API key is configured. Add a Google Gemini connection, "
            "or set GEMINI_API_KEY in the backend environment."
        )

    # An explicit choice from the voice screen wins over the stored default.
    cleaned_override = _clean_model_id(model_override)
    if cleaned_override:
        model = cleaned_override
        fallbacks: List[str] = []
    else:
        fallbacks = [item for item in defaults if item != model]
    if voice_override and voice_override.strip() in VOICE_NAMES:
        voice = voice_override.strip()
    if voice not in VOICE_NAMES:
        voice = VOICE_NAMES[0]
    return LiveCredentials(api_key=api_key, model=model, fallbacks=fallbacks, voice=voice)


# --- Provider abstraction -----------------------------------------------------------


class LiveProvider:
    """Interface for a real-time speech-to-speech provider."""

    name = "base"

    async def run(self, client: "LiveClient", config: LiveSessionConfig) -> None:
        raise NotImplementedError


class LiveClient:
    """Small adapter over the browser WebSocket, so providers stay testable."""

    def __init__(self, websocket) -> None:  # noqa: ANN001 - Starlette WebSocket
        self.websocket = websocket

    async def send(self, payload: Dict[str, Any]) -> None:
        await self.websocket.send_json(payload)

    async def receive(self) -> Dict[str, Any]:
        return await self.websocket.receive_json()

    async def close(self, code: int = 1000, reason: str = "") -> None:
        try:
            await self.websocket.close(code=code, reason=reason)
        except Exception:  # noqa: BLE001 - the socket may already be gone
            pass


class GeminiLiveProvider(LiveProvider):
    """Gemini Live API over a raw WebSocket."""

    name = "gemini-live"

    def __init__(self, credentials: LiveCredentials) -> None:
        self.credentials = credentials

    async def run(self, client: LiveClient, config: LiveSessionConfig) -> None:
        models = [self.credentials.model] + [
            item for item in self.credentials.fallbacks if item != self.credentials.model
        ]
        last_error: Optional[LiveVoiceError] = None

        for index, model in enumerate(models):
            try:
                await asyncio.wait_for(
                    self._run_model(client, config, model),
                    timeout=config.max_seconds,
                )
                return
            except asyncio.TimeoutError:
                await self._safe_send(
                    client,
                    {
                        "type": "error",
                        "message": "The voice session reached its time limit. Start a new session.",
                    },
                )
                return
            except LiveVoiceError as exc:
                last_error = exc
                if exc.model_rejected and index < len(models) - 1:
                    logger.warning("Live model %s was rejected; trying the next model", model)
                    continue
                await self._safe_send(client, {"type": "error", "message": exc.message})
                return
            except Exception:  # noqa: BLE001 - reported to the user
                logger.exception("Live voice failed")
                await self._safe_send(
                    client,
                    {
                        "type": "error",
                        "message": "The voice connection was interrupted. Start live voice again.",
                    },
                )
                return

        if last_error is not None:
            await self._safe_send(client, {"type": "error", "message": last_error.message})

    async def _run_model(
        self, client: LiveClient, config: LiveSessionConfig, model: str
    ) -> None:
        handle: Optional[str] = None
        attempts = 0
        while True:
            outcome = await self._session(client, config, model, handle)
            if outcome is None:
                return
            handle = outcome
            attempts += 1
            if attempts > 2:
                await self._safe_send(
                    client,
                    {
                        "type": "error",
                        "message": "The voice connection ended. Start a new session.",
                    },
                )
                return
            await self._safe_send(client, {"type": "reconnecting"})

    async def _session(
        self,
        client: LiveClient,
        config: LiveSessionConfig,
        model: str,
        handle: Optional[str],
    ) -> Optional[str]:
        url = f"{GEMINI_WS_URL}?key={quote(self.credentials.api_key, safe='')}"
        try:
            upstream = await websockets.connect(
                url,
                max_size=16 * 1024 * 1024,
                open_timeout=15,
                ping_interval=20,
                ping_timeout=20,
            )
        except Exception as exc:  # noqa: BLE001 - network failure
            raise LiveVoiceError(
                "Could not reach the voice provider. Check the server's internet connection."
            ) from exc

        state = _SessionState(client=client, config=config, model=model)
        state.upstream = upstream
        try:
            await upstream.send(json.dumps(build_setup(model, config, handle)))
            try:
                first_raw = await asyncio.wait_for(upstream.recv(), timeout=20)
            except asyncio.TimeoutError as exc:
                raise LiveVoiceError("The voice provider did not answer in time.") from exc
            first = _decode(first_raw)
            if "setupComplete" not in first:
                message = _provider_error_message(first)
                raise LiveVoiceError(
                    message,
                    model_rejected=_looks_like_model_error(first),
                )

            await client.send(
                {"type": "ready", "model": model, "voice": config.voice}
            )

            if config.history:
                turns: List[Dict[str, Any]] = []
                for item in config.history:
                    role = "model" if item["role"] == "assistant" else "user"
                    text = item["content"]
                    if turns and turns[-1]["role"] == role:
                        turns[-1]["parts"][0]["text"] += "\n\n" + text
                    else:
                        turns.append({"role": role, "parts": [{"text": text}]})
                await upstream.send(
                    json.dumps({"clientContent": {"turns": turns, "turnComplete": False}})
                )

            to_upstream = asyncio.create_task(state.pump_client(upstream))
            from_upstream = asyncio.create_task(state.pump_upstream(upstream))
            done, pending = await asyncio.wait(
                {to_upstream, from_upstream}, return_when=asyncio.FIRST_COMPLETED
            )
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for task in done:
                if task.cancelled():
                    continue
                error = task.exception()
                if error is not None:
                    raise error
            if state.stopped or state.client_gone:
                return None
            # The provider closed the socket while the user was still talking.
            # Reconnect with the resumption handle so the conversation continues.
            code, reason = state.upstream_closed or (None, "")
            logger.warning(
                "Live provider closed the connection (code=%s reason=%r); reconnecting",
                code,
                reason,
            )
            return state.resumption_handle or ""
        finally:
            await state.flush_turn(status="stopped" if state.interrupted else "complete")
            try:
                await upstream.close()
            except Exception:  # noqa: BLE001 - already closed
                pass

    @staticmethod
    async def _safe_send(client: LiveClient, payload: Dict[str, Any]) -> None:
        try:
            await client.send(payload)
        except Exception:  # noqa: BLE001 - the browser may be gone
            pass


class _SessionState:
    """Per-connection transcript and relay state."""

    def __init__(self, client: LiveClient, config: LiveSessionConfig, model: str) -> None:
        self.client = client
        self.config = config
        self.model = model
        self.user_text = ""
        self.assistant_text = ""
        self.resumption_handle: Optional[str] = None
        self.go_away = False
        self.interrupted = False
        self.speaking = False
        self.stopped = False
        self.client_gone = False
        self.upstream = None
        self.upstream_closed: Optional[tuple] = None

    def _mark_upstream_closed(self, upstream) -> None:  # noqa: ANN001 - websockets connection
        self.upstream_closed = (
            getattr(upstream, "close_code", None),
            getattr(upstream, "close_reason", "") or "",
        )

    async def pump_client(self, upstream) -> None:  # noqa: ANN001 - websockets connection
        while True:
            try:
                message = await self.client.receive()
            except Exception:  # noqa: BLE001 - browser closed the socket
                self.client_gone = True
                return
            if not isinstance(message, dict):
                continue
            kind = message.get("type")
            if kind == "audio":
                data = message.get("data")
                if not data:
                    continue
                try:
                    await upstream.send(
                        json.dumps(
                            {
                                "realtimeInput": {
                                    "audio": {
                                        "data": data,
                                        "mimeType": "audio/pcm;rate=16000",
                                    }
                                }
                            }
                        )
                    )
                except Exception:  # noqa: BLE001 - provider dropped the socket
                    self._mark_upstream_closed(upstream)
                    return
            elif kind == "text":
                text = str(message.get("text") or "").strip()
                if text:
                    try:
                        await upstream.send(json.dumps({"realtimeInput": {"text": text}}))
                    except Exception:  # noqa: BLE001 - provider dropped the socket
                        self._mark_upstream_closed(upstream)
                        return
            elif kind == "stop":
                self.stopped = True
                return

    async def pump_upstream(self, upstream) -> None:  # noqa: ANN001 - websockets connection
        while True:
            try:
                raw = await upstream.recv()
            except Exception:  # noqa: BLE001 - provider closed the socket
                self._mark_upstream_closed(upstream)
                return
            data = _decode(raw)
            for event in parse_server_message(data):
                await self.handle(event)

    async def handle(self, event: Dict[str, Any]) -> None:
        kind = event["type"]
        if kind == "audio":
            self.speaking = True
            await self._send({"type": "audio", "data": event["data"]})
        elif kind == "userText":
            self.user_text += event["text"]
            await self._send({"type": "user", "text": event["text"]})
        elif kind == "assistantText":
            self.assistant_text += event["text"]
            await self._send({"type": "assistant", "text": event["text"]})
        elif kind == "interrupted":
            self.interrupted = True
            self.speaking = False
            await self._send({"type": "interrupted"})
            await self.flush_turn(status="stopped")
        elif kind == "turnComplete":
            self.speaking = False
            await self._send({"type": "turnComplete"})
            await self.flush_turn(status="complete")
        elif kind == "generationComplete":
            self.speaking = False
        elif kind == "resumption":
            self.resumption_handle = event["handle"]
        elif kind == "goAway":
            self.go_away = True
        elif kind == "toolCall":
            await self._handle_tool_call(event.get("calls") or [])
        elif kind == "providerError":
            raw_message = str(event.get("message") or "The voice provider reported an error.")
            status = event.get("status")
            lowered = raw_message.lower()
            if status == 429 or any(
                token in lowered
                for token in ("quota", "token", "credit", "insufficient", "rate limit", "exhausted", "billing")
            ):
                friendly = (
                    "This voice model ran out of tokens, quota or credits (or the "
                    "request exceeded its token limit). Choose another voice model "
                    "in the model selector, or add a model / check your model "
                    "credits."
                )
            else:
                friendly = raw_message
            await self._send({"type": "error", "message": friendly})

    async def _handle_tool_call(self, calls: List[Any]) -> None:
        responses: List[Dict[str, Any]] = []
        for call in calls:
            if not isinstance(call, dict):
                continue
            name = str(call.get("name") or "")
            args = call.get("args") if isinstance(call.get("args"), dict) else {}
            result = await self._run_tool(name, args)
            responses.append(
                {
                    "id": call.get("id"),
                    "name": name,
                    "response": {"result": result},
                }
            )
        if not responses or self.upstream is None:
            return
        try:
            await self.upstream.send(
                json.dumps({"toolResponse": {"functionResponses": responses}})
            )
        except Exception:  # noqa: BLE001 - provider dropped the socket
            self._mark_upstream_closed(self.upstream)
            return
        if any(
            isinstance(call, dict) and call.get("name") == "end_voice"
            for call in calls
        ):
            self.stopped = True
            await self._send({"type": "ended", "reason": "user"})
            try:
                await self.upstream.close()
            except Exception:  # noqa: BLE001 - already closed
                pass

    async def _run_tool(self, name: str, args: Dict[str, Any]) -> str:
        if name == "end_voice":
            return "Ending the voice session now and returning the user to the chat."
        if name == "search_documents":
            query = str(args.get("query") or "").strip()[:500]
            if not query:
                query = "document overview table of contents"
            page: Optional[int] = None
            raw_page = args.get("page")
            if raw_page not in (None, ""):
                try:
                    value = int(raw_page)
                    page = value if value > 0 else None
                except (TypeError, ValueError):
                    page = None
            try:
                async with SessionLocal() as session:
                    bundle = await document_context.build_context(
                        session,
                        self.config.user_id,
                        self.config.conversation_id,
                        query,
                        document_ids=self.config.document_ids,
                        max_chars=7000,
                        max_chunks=6,
                        page_number=page,
                    )
                    await session.commit()
            except Exception:  # noqa: BLE001 - never break the audio stream
                logger.exception("Live voice document search failed")
                return "The documents could not be read right now. Tell the user that reading failed."
            logger.info(
                "Live voice document tool user=%s query=%r page=%s files=%d chunks=%s chars=%d",
                self.config.user_id,
                query,
                page,
                bundle.get("files", 0),
                bundle.get("chunks"),
                bundle.get("chars"),
            )
            if bundle.get("context"):
                return str(bundle["context"])
            if bundle.get("has_documents"):
                reasons = [
                    f"{item['filename']}: {item['message']}"
                    for item in bundle.get("failures") or []
                ] or list(bundle.get("errors") or [])
                if reasons:
                    return (
                        "Documents are linked to this conversation, but no readable "
                        "text is available. "
                        + " | ".join(dict.fromkeys(reasons))[:400]
                    )
                return "No matching passage was found in the uploaded documents."
            return "No uploaded documents are linked to this conversation."

        if name == "web_search":
            query = str(args.get("query") or "").strip()[:300]
            payload = await web_search.search(query, max_results=5)
            logger.info(
                "Live voice web search user=%s query=%r ok=%s results=%d",
                self.config.user_id,
                query,
                payload.get("ok"),
                len(payload.get("results") or []),
            )
            return web_search.format_results(query, payload)

        return f"Unknown tool: {name}"

    async def flush_turn(self, status: str) -> None:
        user_text = self.user_text.strip()
        assistant_text = self.assistant_text.strip()
        self.user_text = ""
        self.assistant_text = ""
        self.interrupted = False
        if not user_text and not assistant_text:
            return
        try:
            await persist_turn(
                self.config,
                self.model,
                user_text,
                assistant_text,
                status=status,
            )
        except Exception:  # noqa: BLE001 - never break the audio stream for a DB error
            logger.exception("Could not save a live voice turn")
        await self._send(
            {
                "type": "turn",
                "user": user_text,
                "assistant": assistant_text,
                "status": status,
            }
        )

    async def _send(self, payload: Dict[str, Any]) -> None:
        try:
            await self.client.send(payload)
        except Exception:  # noqa: BLE001 - the browser may be gone
            pass


def _decode(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", errors="replace")
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _provider_error_message(data: Dict[str, Any]) -> str:
    error = data.get("error")
    if isinstance(error, dict):
        message = str(error.get("message") or "").strip()
        code = error.get("code")
        lowered = message.lower()
        if code == 429 or any(
            token in lowered
            for token in ("quota", "token", "credit", "insufficient", "rate limit", "exhausted", "billing")
        ):
            return (
                "This voice model ran out of tokens, quota or credits (or the "
                "request exceeded its token limit). Choose another voice model "
                "in the model selector, or add a model / check your model "
                "credits."
            )
        if code in {401, 403}:
            return "The Google API key was rejected. Check the key and its permissions."
        if message:
            return message
    return "The voice provider rejected the session."


def _looks_like_model_error(data: Dict[str, Any]) -> bool:
    error = data.get("error")
    text = json.dumps(error).lower() if error else ""
    return any(
        token in text
        for token in ("not found", "not supported", "unsupported", "does not exist", "invalid model")
    )


# --- Short-lived connection tickets --------------------------------------------------

TICKET_TTL_SECONDS = 60


@dataclass
class LiveTicket:
    user_id: uuid.UUID
    conversation_id: uuid.UUID
    expires_at: float


class TicketStore:
    """One-time tickets so the access token never appears in a URL or a log."""

    def __init__(self, ttl_seconds: int = TICKET_TTL_SECONDS, max_tickets: int = 2000) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_tickets = max_tickets
        self._tickets: Dict[str, LiveTicket] = {}

    def _prune(self) -> None:
        now = time.monotonic()
        for key in [k for k, item in self._tickets.items() if item.expires_at < now]:
            self._tickets.pop(key, None)
        if len(self._tickets) >= self.max_tickets:
            oldest = sorted(self._tickets.items(), key=lambda pair: pair[1].expires_at)
            for key, _ in oldest[: len(self._tickets) - self.max_tickets + 1]:
                self._tickets.pop(key, None)

    def issue(self, user_id: uuid.UUID, conversation_id: uuid.UUID) -> str:
        self._prune()
        ticket = secrets.token_urlsafe(32)
        self._tickets[ticket] = LiveTicket(
            user_id=user_id,
            conversation_id=conversation_id,
            expires_at=time.monotonic() + self.ttl_seconds,
        )
        return ticket

    def consume(self, ticket: str) -> Optional[LiveTicket]:
        self._prune()
        item = self._tickets.pop(ticket, None)
        if item is None or item.expires_at < time.monotonic():
            return None
        return item


tickets = TicketStore()


# --- Entry point used by the route --------------------------------------------------


async def run_session(
    websocket,  # noqa: ANN001 - Starlette WebSocket
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    client_system: str,
    voice_model: Optional[str] = None,
    voice_name: Optional[str] = None,
    document_ids: Optional[List[str]] = None,
) -> None:
    """Authenticate the provider, then relay until the browser disconnects."""

    client = LiveClient(websocket)
    async with SessionLocal() as session:
        conversation = await session.get(Conversation, conversation_id)
        if conversation is None or conversation.user_id != user_id:
            await client.send({"type": "error", "message": "Conversation not found."})
            return
        project = (
            await session.get(Project, conversation.project_id)
            if conversation.project_id is not None
            else None
        )
        rows = await document_context.resolve_documents(
            session, user_id, conversation_id, document_ids
        )
        statuses = await document_context.ensure_documents_ready(session, rows) if rows else []
        raw_history = await load_history(session, conversation)
        history = document_context.clean_history(raw_history, documents=bool(rows))
        document_block = document_instructions(statuses)
        if rows:
            focus = next(
                (
                    document_context.strip_attachment_block(item["content"])
                    for item in reversed(history)
                    if item.get("role") == "user"
                ),
                "",
            )
            bundle = await document_context.build_context(
                session,
                user_id,
                conversation_id,
                focus or "document overview table of contents",
                document_ids=document_ids,
                max_chars=4500,
                max_chunks=6,
            )
            if bundle.get("context"):
                document_block = (
                    (document_block + "\n\n") if document_block else ""
                ) + (
                    "Document excerpts already loaded from this conversation "
                    "(use search_documents for anything else, including follow-up "
                    "questions and other pages):\n\n" + str(bundle["context"])
                )
        system_text = compose_system(client_system, project, documents=document_block)
        try:
            credentials = await resolve_credentials(
                session,
                user_id,
                model_override=voice_model,
                voice_override=voice_name,
            )
        except LiveVoiceError as exc:
            await client.send({"type": "error", "message": exc.message})
            return
        await session.commit()

    config = LiveSessionConfig(
        user_id=user_id,
        conversation_id=conversation_id,
        system=system_text,
        voice=credentials.voice,
        language=settings.live_voice_language,
        history=history,
        document_ids=[str(item) for item in document_ids or []],
        has_documents=bool(rows),
        max_seconds=max(60, settings.live_voice_max_minutes * 60),
    )
    provider: LiveProvider = GeminiLiveProvider(credentials)
    await provider.run(client, config)
