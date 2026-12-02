"""Chat streaming and persisted message state."""

from __future__ import annotations

import json

import pytest

from tests.conftest import auth


class FakeAdapter:
    async def stream_chat(self, model, messages, system=None, settings=None):
        for chunk in ["Hello", ", ", "world"]:
            yield {"type": "delta", "text": chunk}
        yield {"type": "usage", "usage": {"prompt_tokens": 2, "completion_tokens": 3, "total_tokens": 5}}
        yield {"type": "finish", "reason": "stop"}

    async def chat(self, model, messages, system=None, settings=None):
        return {"content": "Single response", "usage": {"total_tokens": 2}, "finish_reason": "stop"}


class FailingAdapter:
    async def stream_chat(self, model, messages, system=None, settings=None):
        from providers.base import ProviderError

        raise ProviderError("Upstream rejected the request", status_code=502)
        yield {}  # pragma: no cover

    async def chat(self, model, messages, system=None, settings=None):
        from providers.base import ProviderError

        raise ProviderError("Upstream rejected the request", status_code=502)


def parse_sse(text: str):
    events = []
    for block in text.strip().split("\n\n"):
        name, data = "message", ""
        for line in block.splitlines():
            if line.startswith("event:"):
                name = line[6:].strip()
            elif line.startswith("data:"):
                data += line[5:].strip()
        if data:
            events.append((name, json.loads(data)))
    return events


@pytest.fixture(autouse=True)
def fake_provider(monkeypatch):
    import services.chat_service as chat_service

    monkeypatch.setattr(chat_service, "build_adapter", lambda config: FakeAdapter())


async def test_streaming_persists_messages(client, admin, conversation):
    response = await client.post(
        "/api/chat/stream",
        headers=auth(admin["token"]),
        json={
            "conversation_id": conversation["id"],
            "model": conversation["model"],
            "provider": conversation["provider"],
            "content": "Hi SARA",
            "stream": True,
            "client_message_id": "client-1",
        },
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")

    events = parse_sse(response.text)
    names = [name for name, _ in events]
    assert names[0] == "start"
    assert "delta" in names
    assert names[-2:] == ["finish", "done"]
    start = dict(events)["start"]
    assert start["assistant_message_id"]
    assert start["user_message_id"]
    assert "".join(data["delta"] for name, data in events if name == "delta") == "Hello, world"

    detail = await client.get(
        f"/api/conversations/{conversation['id']}", headers=auth(admin["token"])
    )
    messages = detail.json()["conversation"]["messages"]
    assert [message["role"] for message in messages] == ["user", "assistant"]
    assert messages[0]["content"] == "Hi SARA"
    assert messages[1]["content"] == "Hello, world"
    assert messages[1]["status"] == "complete"
    assert messages[1]["usage"]["total_tokens"] == 5
    assert detail.json()["conversation"]["title"] == "Hi SARA"


async def test_duplicate_client_id_does_not_duplicate_user_message(client, admin, conversation):
    payload = {
        "conversation_id": conversation["id"],
        "model": conversation["model"],
        "content": "Only once",
        "client_message_id": "same-id",
    }
    await client.post("/api/chat/stream", headers=auth(admin["token"]), json=payload)
    await client.post("/api/chat/stream", headers=auth(admin["token"]), json=payload)

    detail = await client.get(
        f"/api/conversations/{conversation['id']}", headers=auth(admin["token"])
    )
    messages = detail.json()["conversation"]["messages"]
    user_messages = [message for message in messages if message["role"] == "user"]
    assert len(user_messages) == 1
    assert user_messages[0]["content"] == "Only once"


async def test_regenerate_replaces_last_assistant_message(client, admin, conversation):
    await client.post(
        "/api/chat/stream",
        headers=auth(admin["token"]),
        json={
            "conversation_id": conversation["id"],
            "model": conversation["model"],
            "content": "First question",
        },
    )
    detail = await client.get(
        f"/api/conversations/{conversation['id']}", headers=auth(admin["token"])
    )
    messages = detail.json()["conversation"]["messages"]
    assistant_id = messages[-1]["id"]

    regenerated = await client.post(
        "/api/chat/stream",
        headers=auth(admin["token"]),
        json={
            "conversation_id": conversation["id"],
            "model": conversation["model"],
            "regenerate_message_id": assistant_id,
        },
    )
    assert regenerated.status_code == 200

    detail = await client.get(
        f"/api/conversations/{conversation['id']}", headers=auth(admin["token"])
    )
    messages = detail.json()["conversation"]["messages"]
    assert [message["role"] for message in messages] == ["user", "assistant"]
    assert messages[-1]["id"] != assistant_id


async def test_edit_rewrites_user_message(client, admin, conversation):
    await client.post(
        "/api/chat/stream",
        headers=auth(admin["token"]),
        json={
            "conversation_id": conversation["id"],
            "model": conversation["model"],
            "content": "Original question",
        },
    )
    detail = await client.get(
        f"/api/conversations/{conversation['id']}", headers=auth(admin["token"])
    )
    user_id = detail.json()["conversation"]["messages"][0]["id"]

    edited = await client.post(
        "/api/chat/stream",
        headers=auth(admin["token"]),
        json={
            "conversation_id": conversation["id"],
            "model": conversation["model"],
            "edit_message_id": user_id,
            "content": "Edited question",
        },
    )
    assert edited.status_code == 200

    detail = await client.get(
        f"/api/conversations/{conversation['id']}", headers=auth(admin["token"])
    )
    messages = detail.json()["conversation"]["messages"]
    assert [message["role"] for message in messages] == ["user", "assistant"]
    assert messages[0]["content"] == "Edited question"


async def test_non_streaming_mode_returns_single_delta(client, admin, conversation):
    response = await client.post(
        "/api/chat/stream",
        headers=auth(admin["token"]),
        json={
            "conversation_id": conversation["id"],
            "model": conversation["model"],
            "content": "No streaming please",
            "stream": False,
        },
    )
    events = parse_sse(response.text)
    deltas = [data["delta"] for name, data in events if name == "delta"]
    assert deltas == ["Single response"]


async def test_provider_failure_is_reported_and_persisted(client, admin, conversation, monkeypatch):
    import services.chat_service as chat_service

    monkeypatch.setattr(chat_service, "build_adapter", lambda config: FailingAdapter())
    response = await client.post(
        "/api/chat/stream",
        headers=auth(admin["token"]),
        json={
            "conversation_id": conversation["id"],
            "model": conversation["model"],
            "content": "Trigger failure",
        },
    )
    assert response.status_code == 200
    events = dict(parse_sse(response.text))
    assert events["error"]["message"] == "Upstream rejected the request"

    detail = await client.get(
        f"/api/conversations/{conversation['id']}", headers=auth(admin["token"])
    )
    assistant = detail.json()["conversation"]["messages"][-1]
    assert assistant["status"] == "error"
    assert "Upstream rejected" in assistant["error"]


async def test_unknown_model_is_rejected(client, admin, conversation):
    response = await client.post(
        "/api/chat/stream",
        headers=auth(admin["token"]),
        json={
            "conversation_id": conversation["id"],
            "model": "does-not-exist",
            "content": "hello",
        },
    )
    assert response.status_code == 400
    assert response.json()["detail"]["error"] == "model_unavailable"


async def test_other_users_conversation_is_hidden(client, admin, member, conversation):
    response = await client.post(
        "/api/chat/stream",
        headers=auth(member["token"]),
        json={
            "conversation_id": conversation["id"],
            "model": conversation["model"],
            "content": "steal",
        },
    )
    assert response.status_code == 404
