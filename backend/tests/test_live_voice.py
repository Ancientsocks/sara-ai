"""Tests for the live voice relay. No network and no audio are used."""

from __future__ import annotations

import uuid

from models import Project
from services.live_voice import (
    LiveSessionConfig,
    TicketStore,
    build_setup,
    compose_system,
    parse_server_message,
)


def _config(**overrides) -> LiveSessionConfig:
    base = {
        "user_id": uuid.uuid4(),
        "conversation_id": uuid.uuid4(),
        "system": "You are SARA.",
        "voice": "Aoede",
        "language": "en-US",
    }
    base.update(overrides)
    return LiveSessionConfig(**base)


def test_setup_requests_audio_transcripts_and_interruption() -> None:
    setup = build_setup("gemini-3.8-live", _config())["setup"]

    assert setup["model"] == "models/gemini-3.8-live"
    assert setup["generationConfig"]["responseModalities"] == ["AUDIO"]
    voice = setup["generationConfig"]["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]
    assert voice["voiceName"] == "Aoede"
    assert setup["generationConfig"]["speechConfig"]["languageCode"] == "en-US"
    assert setup["systemInstruction"]["parts"][0]["text"] == "You are SARA."
    assert "inputAudioTranscription" in setup
    assert "outputAudioTranscription" in setup
    assert setup["realtimeInputConfig"]["activityHandling"] == "START_OF_ACTIVITY_INTERRUPTS"
    assert setup["realtimeInputConfig"]["automaticActivityDetection"]["disabled"] is False
    assert "contextWindowCompression" in setup


def test_setup_reuses_a_resumption_handle() -> None:
    setup = build_setup("gemini-3.8-live", _config(), "handle-1")["setup"]
    assert setup["sessionResumption"] == {"handle": "handle-1"}


def test_parse_audio_and_transcriptions() -> None:
    events = parse_server_message(
        {
            "serverContent": {
                "modelTurn": {
                    "parts": [
                        {
                            "inlineData": {
                                "data": "AAAA",
                                "mimeType": "audio/pcm;rate=24000",
                            }
                        }
                    ]
                },
                "inputTranscription": {"text": "hello"},
                "outputTranscription": {"text": "hi"},
            }
        }
    )
    assert {"type": "audio", "data": "AAAA", "mimeType": "audio/pcm;rate=24000"} in events
    assert {"type": "userText", "text": "hello"} in events
    assert {"type": "assistantText", "text": "hi"} in events


def test_parse_interruption_and_turn_end() -> None:
    events = parse_server_message(
        {"serverContent": {"interrupted": True, "turnComplete": True}}
    )
    assert {"type": "interrupted"} in events
    assert {"type": "turnComplete"} in events


def test_parse_goaway_and_resumption() -> None:
    events = parse_server_message(
        {
            "goAway": {"timeLeft": "5s"},
            "sessionResumptionUpdate": {"newHandle": "abc"},
        }
    )
    assert {"type": "goAway"} in events
    assert {"type": "resumption", "handle": "abc"} in events


def test_parse_provider_error() -> None:
    events = parse_server_message({"error": {"code": 429, "message": "quota"}})
    assert events[0]["type"] == "providerError"
    assert events[0]["status"] == 429


def test_parse_setup_complete() -> None:
    assert parse_server_message({"setupComplete": {}}) == [{"type": "ready"}]


def test_compose_system_keeps_personality_and_adds_voice_rules() -> None:
    text = compose_system("You are SARA, warm and concise.", None)
    assert "You are SARA, warm and concise." in text
    assert "live voice conversation" in text
    assert "Markdown" in text


def test_compose_system_includes_project_scope() -> None:
    project = Project(name="Research", description="Papers", instructions="Cite sources.")
    text = compose_system("You are SARA.", project)
    assert 'project "Research"' in text
    assert "Cite sources." in text


def test_compose_system_includes_document_block() -> None:
    text = compose_system("You are SARA.", None, documents="The user uploaded notes.pdf.")
    assert "The user uploaded notes.pdf." in text
    assert "search_documents" in text
    assert "cannot open, access or read uploaded files" in text


def test_setup_declares_document_tool_only_with_documents() -> None:
    without = build_setup("gemini-3.8-live", _config())["setup"]
    names = [item["name"] for item in without["tools"][0]["functionDeclarations"]]
    assert "web_search" in names
    assert "search_documents" not in names

    with_docs = build_setup("gemini-3.8-live", _config(has_documents=True))["setup"]
    names = [item["name"] for item in with_docs["tools"][0]["functionDeclarations"]]
    assert "search_documents" in names
    assert "web_search" in names


def test_parse_tool_call() -> None:
    events = parse_server_message(
        {
            "toolCall": {
                "functionCalls": [
                    {"id": "c1", "name": "search_documents", "args": {"query": "random forest"}}
                ]
            }
        }
    )
    assert events == [
        {
            "type": "toolCall",
            "calls": [
                {"id": "c1", "name": "search_documents", "args": {"query": "random forest"}}
            ],
        }
    ]


def test_ticket_is_single_use() -> None:
    store = TicketStore(ttl_seconds=60)
    user_id, conversation_id = uuid.uuid4(), uuid.uuid4()
    ticket = store.issue(user_id, conversation_id)

    grant = store.consume(ticket)
    assert grant is not None
    assert grant.user_id == user_id
    assert grant.conversation_id == conversation_id
    assert store.consume(ticket) is None


def test_expired_ticket_is_rejected() -> None:
    store = TicketStore(ttl_seconds=-1)
    ticket = store.issue(uuid.uuid4(), uuid.uuid4())
    assert store.consume(ticket) is None


def test_upstream_drop_marks_session_for_reconnect() -> None:
    """A provider socket drop is reconnectable, not a fatal error."""
    import asyncio

    from services.live_voice import _SessionState

    class DroppingUpstream:
        close_code = 1006
        close_reason = ""

        async def send(self, _payload):
            raise ConnectionResetError("reset")

    class FakeClient:
        async def send(self, _payload):
            return None

        async def receive(self):
            return {"type": "audio", "data": "AAAA"}

    state = _SessionState(client=FakeClient(), config=_config(), model="gemini-3.8-live")
    asyncio.run(state.pump_client(DroppingUpstream()))
    assert state.upstream_closed == (1006, "")
    assert state.client_gone is False
    assert state.stopped is False


def test_client_stop_is_not_an_upstream_drop() -> None:
    import asyncio

    from services.live_voice import _SessionState

    class FakeUpstream:
        close_code = None
        close_reason = ""

    class StopClient:
        async def send(self, _payload):
            return None

        async def receive(self):
            return {"type": "stop"}

    state = _SessionState(client=StopClient(), config=_config(), model="gemini-3.8-live")
    asyncio.run(state.pump_client(FakeUpstream()))
    assert state.stopped is True
    assert state.upstream_closed is None
