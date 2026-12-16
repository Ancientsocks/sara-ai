"""Document extraction and document-aware chat context."""

from __future__ import annotations

import io
import zipfile

from services import document_service
from tests.conftest import auth

CAPTURED_SYSTEMS: list[str] = []
CAPTURED_MESSAGES: list[list[dict]] = []


class CapturingAdapter:
    async def stream_chat(self, model, messages, system=None, settings=None):
        CAPTURED_SYSTEMS.append(system or "")
        CAPTURED_MESSAGES.append([dict(item) for item in messages])
        yield {"type": "delta", "text": "ok"}
        yield {"type": "finish", "reason": "stop"}

    async def chat(self, model, messages, system=None, settings=None):
        CAPTURED_SYSTEMS.append(system or "")
        CAPTURED_MESSAGES.append([dict(item) for item in messages])
        return {"content": "ok", "usage": {}, "finish_reason": "stop"}


def _docx_bytes(text: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "word/document.xml",
            "<w:document><w:body><w:p><w:r><w:t>"
            + text
            + "</w:t></w:r></w:p></w:body></w:document>",
        )
    return buffer.getvalue()


def test_chunk_and_retrieval_rank_relevant_text():
    text = (
        "The quarterly budget review covers spending and headcount. "
        + ("Filler sentence about unrelated topics. " * 40)
        + "The launch date for the Orion project is March fourteenth."
    )
    chunks = document_service.chunk(text, size=200, overlap=20)
    assert len(chunks) > 1

    ranked = document_service.passages(
        [("plan.txt", text)], "When is the Orion launch date?", limit=2
    )
    assert ranked
    assert any("Orion" in part for _, part in ranked)


def test_extract_txt_and_docx(tmp_path):
    txt = tmp_path / "notes.txt"
    txt.write_text("Hello document world", encoding="utf-8")
    text, error = document_service.extract(txt, "notes.txt", "text/plain")
    assert text == "Hello document world"
    assert error is None

    docx = tmp_path / "brief.docx"
    docx.write_bytes(_docx_bytes("Project brief content"))
    text, error = document_service.extract(
        docx,
        "brief.docx",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    assert "Project brief content" in text
    assert error is None


async def test_upload_stores_extracted_text(client, admin):
    response = await client.post(
        "/api/files/upload",
        headers=auth(admin["token"]),
        files={"file": ("report.txt", b"The revenue grew by twelve percent.", "text/plain")},
    )
    assert response.status_code == 201, response.text
    info = response.json()
    assert info["has_text"] is True
    assert info["text_chars"] > 0


async def test_chat_includes_attached_document_passages(
    client, admin, conversation, monkeypatch
):
    import services.chat_service as chat_service

    monkeypatch.setattr(chat_service, "build_adapter", lambda config: CapturingAdapter())
    CAPTURED_SYSTEMS.clear()

    upload = await client.post(
        "/api/files/upload",
        headers=auth(admin["token"]),
        files={
            "file": (
                "policy.txt",
                b"The refund window is exactly thirty days from delivery.",
                "text/plain",
            )
        },
    )
    document_id = upload.json()["file_id"]

    response = await client.post(
        "/api/chat/stream",
        headers=auth(admin["token"]),
        json={
            "conversation_id": conversation["id"],
            "model": conversation["model"],
            "content": "What is the refund window?",
            "document_ids": [document_id],
        },
    )
    assert response.status_code == 200
    assert CAPTURED_SYSTEMS and "thirty days" in CAPTURED_SYSTEMS[-1]
    assert "policy.txt" in CAPTURED_SYSTEMS[-1]


async def test_followup_uses_conversation_upload_and_drops_refusal(
    client, admin, conversation, monkeypatch
):
    import uuid

    from core.database import SessionLocal
    from models import Message
    import services.chat_service as chat_service

    monkeypatch.setattr(chat_service, "build_adapter", lambda config: CapturingAdapter())
    CAPTURED_SYSTEMS.clear()
    CAPTURED_MESSAGES.clear()

    upload = await client.post(
        "/api/files/upload",
        headers=auth(admin["token"]),
        files={
            "file": (
                "policy.txt",
                b"The refund window is exactly thirty days from delivery.",
                "text/plain",
            )
        },
    )
    info = upload.json()

    # Simulate an earlier turn in this conversation with the attachment link and
    # an outdated assistant refusal.
    async with SessionLocal() as session:
        session.add(
            Message(
                conversation_id=uuid.UUID(conversation["id"]),
                role="user",
                content=(
                    "What is the refund window?\n\nAttached files:\n"
                    f"- [policy.txt]({info['url']}) (50 B)"
                ),
                status="complete",
            )
        )
        session.add(
            Message(
                conversation_id=uuid.UUID(conversation["id"]),
                role="assistant",
                content=(
                    "No, I can't directly open or read files you upload. The best "
                    "way to get help with the document is to copy and paste sections "
                    "of it."
                ),
                status="complete",
            )
        )
        await session.commit()

    # No document_ids on this turn: the shared resolver finds the earlier upload.
    response = await client.post(
        "/api/chat/stream",
        headers=auth(admin["token"]),
        json={
            "conversation_id": conversation["id"],
            "model": conversation["model"],
            "content": "How many days is the refund window?",
            "stream": False,
        },
    )
    assert response.status_code == 200
    assert "thirty days" in CAPTURED_SYSTEMS[-1]
    assert "policy.txt" in CAPTURED_SYSTEMS[-1]
    sent_history = CAPTURED_MESSAGES[-1]
    assert all("can't directly open or read files" not in item["content"] for item in sent_history)
    assert all("/uploads/" not in item["content"] for item in sent_history)


async def test_chat_runs_web_search_only_when_asked(
    client, admin, conversation, monkeypatch
):
    import services.chat_service as chat_service
    import services.web_search as web_search

    monkeypatch.setattr(chat_service, "build_adapter", lambda config: CapturingAdapter())
    calls: list[str] = []

    async def fake_search(query, max_results=5):
        calls.append(query)
        return {
            "ok": True,
            "results": [
                {
                    "title": "Current example",
                    "url": "https://example.com/news",
                    "snippet": "Fresh external fact.",
                }
            ],
            "message": "",
        }

    monkeypatch.setattr(web_search, "search", fake_search)
    CAPTURED_SYSTEMS.clear()

    response = await client.post(
        "/api/chat/stream",
        headers=auth(admin["token"]),
        json={
            "conversation_id": conversation["id"],
            "model": conversation["model"],
            "content": "Search online for current examples",
            "stream": False,
        },
    )
    assert response.status_code == 200
    assert calls
    assert "Fresh external fact." in CAPTURED_SYSTEMS[-1]
    assert "live web search" in CAPTURED_SYSTEMS[-1]


async def test_live_voice_tool_returns_document_context_for_owner_only(
    client, admin, member, conversation
):
    import uuid

    from services import document_context
    from services.live_voice import LiveSessionConfig, _SessionState

    upload = await client.post(
        "/api/files/upload",
        headers=auth(admin["token"]),
        files={
            "file": (
                "policy.txt",
                b"The refund window is exactly thirty days from delivery.",
                "text/plain",
            )
        },
    )
    assert upload.status_code == 201

    class FakeUpstream:
        close_code = None
        close_reason = ""

        def __init__(self):
            self.sent: list[dict] = []

        async def send(self, payload):
            import json

            self.sent.append(json.loads(payload))

    class FakeClient:
        async def send(self, _payload):
            return None

        async def receive(self):
            return {"type": "stop"}

    upstream = FakeUpstream()
    file_id = upload.json()["file_id"]
    config = LiveSessionConfig(
        user_id=uuid.UUID(admin["user"]["id"]),
        conversation_id=uuid.UUID(conversation["id"]),
        system="You are SARA.",
        voice="Aoede",
        language="en-US",
        document_ids=[file_id],
        has_documents=True,
    )
    state = _SessionState(client=FakeClient(), config=config, model="gemini-3.8-live")
    state.upstream = upstream
    await state._handle_tool_call(
        [
            {
                "id": "call-1",
                "name": "search_documents",
                "args": {"query": "refund window"},
            }
        ]
    )
    assert upstream.sent
    result = upstream.sent[-1]["toolResponse"]["functionResponses"][0]["response"]["result"]
    assert "thirty days" in result
    assert "policy.txt" in result

    # Another user cannot reach the admin's conversation document.
    other_config = LiveSessionConfig(
        user_id=uuid.UUID(member["user"]["id"]),
        conversation_id=uuid.UUID(conversation["id"]),
        system="You are SARA.",
        voice="Aoede",
        language="en-US",
        document_ids=[file_id],
        has_documents=True,
    )
    other_state = _SessionState(
        client=FakeClient(), config=other_config, model="gemini-3.8-live"
    )
    other_upstream = FakeUpstream()
    other_state.upstream = other_upstream
    await other_state._handle_tool_call(
        [
            {
                "id": "call-2",
                "name": "search_documents",
                "args": {"query": "refund window"},
            }
        ]
    )
    other_result = other_upstream.sent[-1]["toolResponse"]["functionResponses"][0][
        "response"
    ]["result"]
    assert "thirty days" not in other_result


def test_web_search_parser_reads_duckduckgo_results():
    from services import web_search

    body = (
        '<a rel="nofollow" class="result__a" '
        'href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fa">First <b>Result</b></a>'
        '<a class="result__snippet">Snippet one &amp; more</a>'
    )
    results = web_search.parse_results(body)
    assert results == [
        {
            "title": "First Result",
            "url": "https://example.com/a",
            "snippet": "Snippet one & more",
        }
    ]
    failed = web_search.format_results("q", {"ok": False, "results": [], "message": "down"})
    assert "did not run" in failed and "down" in failed


async def test_other_users_document_is_not_attached(
    client, admin, member, conversation, monkeypatch
):
    import services.chat_service as chat_service

    # The member needs their own provider connection, model and conversation.
    from sqlalchemy import select as _select

    from core.database import SessionLocal
    from models import Provider, ProviderModel

    member_provider = await client.post(
        "/api/providers",
        headers=auth(member["token"]),
        json={
            "name": "member-ollama",
            "provider_type": "ollama",
            "base_url": "http://127.0.0.1:11434",
            "category": "local",
            "extra_config": {"auth_method": "none", "category": "local"},
        },
    )
    assert member_provider.status_code == 201, member_provider.text
    async with SessionLocal() as session:
        row = (
            await session.execute(
                _select(Provider).where(Provider.name == "member-ollama")
            )
        ).scalar_one()
        session.add(
            ProviderModel(
                provider_id=row.id,
                model_id=conversation["model"],
                display_name=conversation["model"],
                is_enabled=True,
                capabilities={"source": "test"},
                raw_metadata={},
            )
        )
        await session.commit()

    their_conversation = await client.post(
        "/api/conversations",
        headers=auth(member["token"]),
        json={
            "title": "member chat",
            "provider": "member-ollama",
            "model": conversation["model"],
        },
    )
    assert their_conversation.status_code == 201

    upload = await client.post(
        "/api/files/upload",
        headers=auth(admin["token"]),
        files={"file": ("private.txt", b"admin secret salary data", "text/plain")},
    )
    document_id = upload.json()["file_id"]

    monkeypatch.setattr(chat_service, "build_adapter", lambda config: CapturingAdapter())
    CAPTURED_SYSTEMS.clear()
    response = await client.post(
        "/api/chat/stream",
        headers=auth(member["token"]),
        json={
            "conversation_id": their_conversation.json()["conversation"]["id"],
            "model": conversation["model"],
            "content": "salary?",
            "document_ids": [document_id],
        },
    )
    assert response.status_code == 200
    assert all("secret salary" not in (system or "") for system in CAPTURED_SYSTEMS)
