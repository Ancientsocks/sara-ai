"""Multi-tenant isolation between ordinary users."""

from __future__ import annotations

from tests.conftest import auth


async def _conversation(client, token: str, **extra) -> dict:
    response = await client.post(
        "/api/conversations",
        headers=auth(token),
        json={"title": "Private chat", **extra},
    )
    assert response.status_code == 201, response.text
    return response.json()["conversation"]


async def test_user_cannot_read_update_or_delete_another_users_conversation(client, admin, member):
    conversation = await _conversation(client, admin["token"])
    cid = conversation["id"]

    assert (await client.get(f"/api/conversations/{cid}", headers=auth(member["token"]))).status_code == 404
    assert (
        await client.patch(
            f"/api/conversations/{cid}", headers=auth(member["token"]), json={"title": "Hijacked"}
        )
    ).status_code == 404
    assert (await client.delete(f"/api/conversations/{cid}", headers=auth(member["token"]))).status_code == 404

    # It does not appear in the member's list and is unchanged for the owner.
    listing = await client.get("/api/conversations", headers=auth(member["token"]))
    assert listing.json()["conversations"] == []
    own = await client.get(f"/api/conversations/{cid}", headers=auth(admin["token"]))
    assert own.json()["conversation"]["title"] == "Private chat"


async def test_user_cannot_chat_with_another_users_provider_model(client, admin, member):
    from sqlalchemy import select

    from core.database import SessionLocal
    from models import Provider, ProviderModel

    created = await client.post(
        "/api/providers",
        headers=auth(admin["token"]),
        json={
            "name": "admin-openai",
            "provider_type": "openai",
            "api_key": "sk-admin-only",
            "category": "external",
        },
    )
    assert created.status_code == 201, created.text
    async with SessionLocal() as session:
        provider = (
            await session.execute(select(Provider).where(Provider.name == "admin-openai"))
        ).scalar_one()
        session.add(
            ProviderModel(
                provider_id=provider.id,
                model_id="gpt-test",
                display_name="GPT Test",
                is_enabled=True,
                verification_status="available",
                capabilities={},
                raw_metadata={},
            )
        )
        await session.commit()

    conversation = await _conversation(client, member["token"])
    response = await client.post(
        "/api/chat/stream",
        headers=auth(member["token"]),
        json={
            "conversation_id": conversation["id"],
            "model": "gpt-test",
            "provider": "admin-openai",
            "content": "hello",
            "stream": False,
        },
    )
    assert response.status_code == 400, response.text
    assert response.json()["detail"]["error"] == "model_unavailable"

    # The admin's model is not visible in the member's registry.
    models = await client.get("/api/models", headers=auth(member["token"]))
    assert models.json()["models"] == []


async def test_user_cannot_access_another_users_provider_or_models(client, admin, member):
    created = await client.post(
        "/api/providers",
        headers=auth(admin["token"]),
        json={
            "name": "admin-google",
            "provider_type": "google",
            "api_key": "google-secret-key",
            "category": "external",
        },
    )
    assert created.status_code == 201, created.text
    assert "google-secret-key" not in created.text

    for method, path, body in (
        ("GET", "/api/providers/admin-google/models", None),
        ("POST", "/api/providers/admin-google/test", None),
        ("POST", "/api/providers/admin-google/discover", None),
        ("PATCH", "/api/providers/admin-google", {"is_enabled": False}),
        ("DELETE", "/api/providers/admin-google", None),
    ):
        response = await client.request(
            method, path, headers=auth(member["token"]), json=body
        )
        assert response.status_code == 404, (method, path, response.text)

    listing = await client.get("/api/providers", headers=auth(member["token"]))
    assert listing.json()["providers"] == []
    assert "google-secret-key" not in listing.text


async def test_member_cannot_use_admin_routes(client, member):
    assert (await client.get("/api/admin/stats", headers=auth(member["token"]))).status_code == 403
    assert (await client.get("/api/admin/users", headers=auth(member["token"]))).status_code == 403
    assert (
        await client.patch(
            f"/api/admin/users/{member['user']['id']}",
            headers=auth(member["token"]),
            json={"is_admin": True},
        )
    ).status_code == 403


async def test_member_cannot_use_another_users_project_or_agent(client, admin, member):
    project = await client.post(
        "/api/projects", headers=auth(admin["token"]), json={"name": "Admin project"}
    )
    pid = project.json()["project"]["id"]
    assert (await client.get(f"/api/projects/{pid}", headers=auth(member["token"]))).status_code == 404
    assert (
        await client.post(f"/api/projects/{pid}/files", headers=auth(member["token"]), files={"file": ("x.txt", b"x", "text/plain")})
    ).status_code == 404
    assert (await client.get(f"/api/projects/{pid}/conversations", headers=auth(member["token"]))).status_code == 404

    member_convo = await _conversation(client, member["token"])
    move = await client.patch(
        f"/api/conversations/{member_convo['id']}",
        headers=auth(member["token"]),
        json={"project_id": pid},
    )
    assert move.status_code == 404

    agent = await client.post(
        "/api/agents",
        headers=auth(admin["token"]),
        params={"name": "Admin agent", "agent_type": "file"},
    )
    assert agent.status_code == 201, agent.text
    agent_id = agent.json()["data"]["agent"]["agent_id"]
    assert (await client.delete(f"/api/agents/{agent_id}", headers=auth(member["token"]))).status_code == 404


async def test_two_users_chat_with_their_own_provider_keys(client, admin, member, monkeypatch):
    """Each user connects a key, discovers a model and chats with their own key only."""

    from sqlalchemy import select

    import services.chat_service as chat_service
    from core.database import SessionLocal
    from models import Provider, ProviderModel

    second_signup = await client.post(
        "/auth/signup",
        json={"email": "second@example.com", "password": "secondpass123"},
    )
    assert second_signup.status_code == 201, second_signup.text
    second = second_signup.json()
    assert second["user"]["is_approved"] is True

    second_login = await client.post(
        "/auth/login",
        json={"email": "second@example.com", "password": "secondpass123"},
    )
    assert second_login.status_code == 200, second_login.text

    users = [
        {
            "label": "first",
            "token": member["token"],
            "user_id": member["user"]["id"],
            "key": "sk-first-private-key-1111",
            "provider": "first-openai",
            "model": "first-model",
        },
        {
            "label": "second",
            "token": second["access_token"],
            "user_id": second["user"]["id"],
            "key": "sk-second-private-key-2222",
            "provider": "second-openai",
            "model": "second-model",
        },
    ]

    for entry in users:
        created = await client.post(
            "/api/providers",
            headers=auth(entry["token"]),
            json={
                "name": entry["provider"],
                "provider_type": "openai",
                "api_key": entry["key"],
                "category": "external",
            },
        )
        assert created.status_code == 201, created.text
        assert entry["key"] not in created.text
        assert created.json()["provider"]["api_key_preview"] == "••••••••"

        async with SessionLocal() as session:
            provider = (
                await session.execute(
                    select(Provider).where(
                        Provider.name == entry["provider"],
                        Provider.owner_id == entry["user_id"],
                    )
                )
            ).scalar_one()
            assert entry["key"] not in (provider.api_key_encrypted or "")
            session.add(
                ProviderModel(
                    provider_id=provider.id,
                    model_id=entry["model"],
                    display_name=entry["model"],
                    is_enabled=True,
                    verification_status="available",
                    capabilities={},
                    raw_metadata={},
                )
            )
            await session.commit()

    used_keys: list[str] = []

    class RecordingAdapter:
        def __init__(self, config):
            self.config = config

        async def stream_chat(self, model, messages, system=None, settings=None):
            used_keys.append(self.config.api_key)
            yield {"type": "delta", "text": f"answer from {self.config.api_key}"}
            yield {"type": "finish", "reason": "stop"}

        async def chat(self, model, messages, system=None, settings=None):
            used_keys.append(self.config.api_key)
            return {"content": f"answer from {self.config.api_key}"}

    monkeypatch.setattr(chat_service, "build_adapter", lambda config: RecordingAdapter(config))

    conversations = {}
    for entry in users:
        convo = await _conversation(client, entry["token"])
        conversations[entry["label"]] = convo["id"]
        response = await client.post(
            "/api/chat/stream",
            headers=auth(entry["token"]),
            json={
                "conversation_id": convo["id"],
                "model": entry["model"],
                "provider": entry["provider"],
                "content": f"hello from {entry['label']}",
                "stream": True,
            },
        )
        assert response.status_code == 200, response.text
        assert f"answer from {entry['key']}" in response.text
        assert "provider_error" not in response.text

    # Each call used the caller's own key, never the other account's key.
    assert used_keys == [users[0]["key"], users[1]["key"]], used_keys

    # Each user sees only their own connection, model and conversation.
    for own, other in ((users[0], users[1]), (users[1], users[0])):
        providers = await client.get("/api/providers", headers=auth(own["token"]))
        names = [row["name"] for row in providers.json()["providers"]]
        assert names == [own["provider"]], names
        assert other["key"] not in providers.text

        models = await client.get("/api/models", headers=auth(own["token"]))
        assert [row["id"] for row in models.json()["models"]] == [own["model"]]

        listing = await client.get("/api/conversations", headers=auth(own["token"]))
        assert [row["id"] for row in listing.json()["conversations"]] == [
            conversations[own["label"]]
        ]
        stolen = await client.get(
            f"/api/conversations/{conversations[other['label']]}",
            headers=auth(own["token"]),
        )
        assert stolen.status_code == 404
        hijack = await client.patch(
            f"/api/providers/{other['provider']}",
            headers=auth(own["token"]),
            json={"is_enabled": False},
        )
        assert hijack.status_code == 404
        # The other user's model cannot be called from this account.
        blocked = await client.post(
            "/api/chat/stream",
            headers=auth(own["token"]),
            json={
                "conversation_id": conversations[own["label"]],
                "model": other["model"],
                "provider": other["provider"],
                "content": "cross-account attempt",
            },
        )
        assert blocked.status_code == 400, blocked.text
        assert blocked.json()["detail"]["error"] == "model_unavailable"


async def test_voice_ticket_for_another_users_conversation_is_rejected(client, admin, member):
    conversation = await _conversation(client, admin["token"])
    response = await client.post(
        "/api/voice/live/ticket",
        headers=auth(member["token"]),
        json={"conversation_id": conversation["id"]},
    )
    assert response.status_code == 404
