"""Provider connections and truthful discovery."""

from __future__ import annotations

import httpx
import pytest

from tests.conftest import auth


async def test_catalog_lists_supported_providers(client, admin):
    response = await client.get("/api/providers/catalog", headers=auth(admin["token"]))
    assert response.status_code == 200
    providers = response.json()["providers"]
    types = {item["type"] for item in providers}
    assert {"ollama", "openai", "nvidia", "anthropic", "google", "groq", "openrouter"} <= types
    nvidia = next(item for item in providers if item["type"] == "nvidia")
    assert nvidia["requires_api_key"] is True
    assert nvidia["default_base_url"] == "https://integrate.api.nvidia.com/v1"
    assert nvidia["supports_model_discovery"] is True
    assert nvidia["supports_streaming"] is True


async def test_fresh_workspace_has_no_connections(client, admin):
    """Startup must not seed Ollama or probe any local endpoint."""

    response = await client.get("/api/providers", headers=auth(admin["token"]))
    assert response.status_code == 200
    assert response.json()["providers"] == []
    models = await client.get("/api/models", headers=auth(admin["token"]))
    assert models.json()["models"] == []


async def test_discovery_uses_provider_list_and_removes_stale_models(
    client, admin, monkeypatch
):
    """Model IDs come from the endpoint response and stale entries are pruned."""

    from services import provider_service
    from providers.base import ModelDescriptor

    class FakeAdapter:
        def __init__(self):
            self.models = [
                ModelDescriptor(model_id="vendor/alpha-8b-instruct", display_name="Alpha 8B"),
                ModelDescriptor(model_id="vendor/beta-70b-instruct", display_name="Beta 70B"),
            ]

        async def list_models(self):
            return self.models

    fake = FakeAdapter()
    monkeypatch.setattr(provider_service, "build_adapter", lambda config: fake)

    created = await client.post(
        "/api/providers",
        headers=auth(admin["token"]),
        json={
            "name": "nvidia-mock",
            "provider_type": "nvidia",
            "api_key": "nvapi-test-key",
            "category": "external",
        },
    )
    assert created.status_code == 201, created.text

    first = await client.post(
        "/api/providers/nvidia-mock/discover", headers=auth(admin["token"])
    )
    assert first.status_code == 200, first.text
    assert {row["model_id"] for row in first.json()["models"]} == {
        "vendor/alpha-8b-instruct",
        "vendor/beta-70b-instruct",
    }

    fake.models = fake.models[:1]
    second = await client.post(
        "/api/providers/nvidia-mock/discover", headers=auth(admin["token"])
    )
    assert second.status_code == 200, second.text
    assert second.json()["model_count"] == 1

    registry = await client.get("/api/models", headers=auth(admin["token"]))
    ids = {row["id"] for row in registry.json()["models"]}
    assert ids == {"vendor/alpha-8b-instruct"}


async def test_api_keys_are_encrypted_and_masked(client, admin):
    created = await client.post(
        "/api/providers",
        headers=auth(admin["token"]),
        json={
            "name": "openai-test",
            "provider_type": "openai",
            "base_url": "https://api.openai.com/v1",
            "api_key": "test-openai-key-not-a-real-secret",
            "category": "external",
            "extra_config": {"auth_method": "bearer"},
        },
    )
    assert created.status_code == 201, created.text
    provider = created.json()["provider"]
    assert provider["api_key_set"] is True
    # No part of the key is returned, not even the last four characters.
    assert provider["api_key_preview"] == "••••••••"
    assert "1234" not in str(provider)
    assert "sk-super-secret" not in str(provider)

    from core.database import SessionLocal
    from models import Provider
    from sqlalchemy import select

    async with SessionLocal() as session:
        row = (
            await session.execute(select(Provider).where(Provider.name == "openai-test"))
        ).scalar_one()
        assert row.api_key_encrypted
        assert "sk-super-secret" not in row.api_key_encrypted

    listing = await client.get("/api/providers", headers=auth(admin["token"]))
    assert "sk-super-secret" not in listing.text


async def test_users_manage_their_own_connections(client, admin, member):
    created = await client.post(
        "/api/providers",
        headers=auth(member["token"]),
        json={
            "name": "my-openai",
            "provider_type": "openai",
            "api_key": "sk-member-private-key",
            "category": "external",
        },
    )
    assert created.status_code == 201, created.text

    own = await client.get("/api/providers", headers=auth(member["token"]))
    assert [row["name"] for row in own.json()["providers"]] == ["my-openai"]

    # The administrator does not see the member's connection or its key.
    admin_list = await client.get("/api/providers", headers=auth(admin["token"]))
    assert admin_list.json()["providers"] == []
    for method, path, body in (
        ("POST", "/api/providers/my-openai/test", None),
        ("PATCH", "/api/providers/my-openai", {"is_enabled": False}),
        ("DELETE", "/api/providers/my-openai", None),
    ):
        response = await client.request(
            method, path, headers=auth(admin["token"]), json=body
        )
        assert response.status_code == 404, (method, path, response.text)

    # Two users can each own a connection with the same name.
    second = await client.post(
        "/api/providers",
        headers=auth(admin["token"]),
        json={
            "name": "my-openai",
            "provider_type": "openai",
            "api_key": "sk-admin-private-key",
            "category": "external",
        },
    )
    assert second.status_code == 201, second.text

    # The admin's own connection has its own registry view.
    admin_models = await client.get("/api/models", headers=auth(admin["token"]))
    assert admin_models.json()["models"] == []
    member_models = await client.get("/api/models", headers=auth(member["token"]))
    assert member_models.json()["models"] == []


async def test_key_provider_test_verifies_chat_and_falls_back(client, admin, monkeypatch):
    """A model list alone must not pass; listed-but-unavailable models are skipped."""

    from providers.base import ModelDescriptor, ProviderError
    from services import provider_service

    class FakeAdapter:
        def __init__(self):
            self.models = [
                ModelDescriptor(model_id="vendor/alpha-4b-instruct", display_name="Alpha"),
                ModelDescriptor(model_id="vendor/beta-8b-instruct", display_name="Beta"),
            ]
            self.failures = {"vendor/alpha-4b-instruct"}

        async def list_models(self):
            return self.models

        async def chat(self, model, messages, system=None, settings=None):
            if model in self.failures:
                raise ProviderError("Provider returned HTTP 401: invalid api key", status_code=401)
            return {"content": "OK"}

    fake = FakeAdapter()
    monkeypatch.setattr(provider_service, "build_adapter", lambda config: fake)

    await client.post(
        "/api/providers",
        headers=auth(admin["token"]),
        json={"name": "nvidia-check", "provider_type": "nvidia", "api_key": "nvapi-test"},
    )

    fallback = await client.post(
        "/api/providers/nvidia-check/test", headers=auth(admin["token"])
    )
    result = fallback.json()["result"]
    assert result["ok"] is True, result
    assert result["chat_ok"] is True, result
    assert result["chat_model"] == "vendor/beta-8b-instruct", result

    fake.failures = {model.model_id for model in fake.models}
    failed = await client.post(
        "/api/providers/nvidia-check/test", headers=auth(admin["token"])
    )
    failed_result = failed.json()["result"]
    assert failed_result["ok"] is False, failed_result
    assert failed_result["chat_ok"] is False, failed_result
    assert failed_result["models_discovered"] == 2, failed_result
    assert "No discovered model completed" in failed_result["message"], failed_result


async def test_verify_models_requires_a_real_completion(client, admin, monkeypatch):
    """A listed model is unverified until it answers; failures are marked unavailable."""

    from providers.base import ModelDescriptor, ProviderError
    from services import provider_service

    class FakeAdapter:
        def __init__(self):
            self.models = [
                ModelDescriptor(model_id="vendor/alpha-8b-instruct", display_name="Alpha"),
                ModelDescriptor(model_id="vendor/beta-70b-instruct", display_name="Beta"),
            ]

        async def list_models(self):
            return self.models

        async def chat(self, model, messages, system=None, settings=None):
            if model.endswith("beta-70b-instruct"):
                raise ProviderError("Provider returned HTTP 404: not found", status_code=404)
            return {"content": "OK"}

    fake = FakeAdapter()
    monkeypatch.setattr(provider_service, "build_adapter", lambda config: fake)

    created = await client.post(
        "/api/providers",
        headers=auth(admin["token"]),
        json={"name": "nvidia-verify", "provider_type": "nvidia", "api_key": "nvapi-test"},
    )
    assert created.status_code == 201, created.text

    discovered = await client.post(
        "/api/providers/nvidia-verify/discover", headers=auth(admin["token"])
    )
    assert discovered.status_code == 200, discovered.text
    assert {row["verification_status"] for row in discovered.json()["models"]} == {"unverified"}

    verified = await client.post(
        "/api/providers/nvidia-verify/verify-models", headers=auth(admin["token"])
    )
    assert verified.status_code == 200, verified.text
    payload = verified.json()
    assert payload["available"] == 1, payload
    assert payload["unavailable"] == 1, payload
    statuses = {row["model_id"]: row["verification_status"] for row in payload["models"]}
    assert statuses["vendor/alpha-8b-instruct"] == "available"
    assert statuses["vendor/beta-70b-instruct"] == "unavailable"
    messages = {row["model_id"]: row["verification_message"] for row in payload["models"]}
    assert "404" in messages["vendor/beta-70b-instruct"]

    registry = await client.get("/api/models", headers=auth(admin["token"]))
    ids = {row["id"] for row in registry.json()["models"]}
    assert ids == {"vendor/alpha-8b-instruct"}
    assert registry.json()["models"][0]["verification_status"] == "available"


async def test_unavailable_model_is_not_silently_selected(
    client, admin, conversation, ollama_provider
):
    from sqlalchemy import select

    from core.database import SessionLocal
    from models import ProviderModel

    async with SessionLocal() as session:
        row = (
            await session.execute(
                select(ProviderModel).where(ProviderModel.model_id == ollama_provider["model"])
            )
        ).scalar_one()
        row.verification_status = "unavailable"
        await session.commit()

    response = await client.post(
        "/api/chat/stream",
        headers=auth(admin["token"]),
        json={
            "conversation_id": conversation["id"],
            "model": ollama_provider["model"],
            "content": "hello",
            "stream": True,
        },
    )
    assert response.status_code == 400, response.text
    detail = response.json()["detail"]
    assert detail["error"] == "model_unavailable"
    assert "unavailable" in detail["message"]


async def test_provider_updates_and_delete(client, admin):
    created = await client.post(
        "/api/providers",
        headers=auth(admin["token"]),
        json={"name": "toggle-me", "provider_type": "ollama", "base_url": "http://localhost:11434"},
    )
    assert created.status_code == 201

    patched = await client.patch(
        "/api/providers/toggle-me",
        headers=auth(admin["token"]),
        json={"is_enabled": False, "display_name": "Disabled Ollama"},
    )
    assert patched.status_code == 200
    assert patched.json()["provider"]["is_enabled"] is False
    assert patched.json()["provider"]["display_name"] == "Disabled Ollama"

    removed = await client.delete("/api/providers/toggle-me", headers=auth(admin["token"]))
    assert removed.status_code == 204
    missing = await client.patch(
        "/api/providers/toggle-me", headers=auth(admin["token"]), json={"is_enabled": True}
    )
    assert missing.status_code == 404


@pytest.mark.integration
async def test_real_ollama_connection_and_discovery(client, admin):
    try:
        probe = httpx.get("http://127.0.0.1:11434/api/tags", timeout=2.0)
        probe.raise_for_status()
    except Exception:
        pytest.skip("A local Ollama instance is not reachable on 127.0.0.1:11434")

    created = await client.post(
        "/api/providers",
        headers=auth(admin["token"]),
        json={
            "name": "ollama-live",
            "provider_type": "ollama",
            "base_url": "http://127.0.0.1:11434",
            "category": "local",
            "extra_config": {"auth_method": "none", "category": "local"},
        },
    )
    assert created.status_code == 201

    tested = await client.post(
        "/api/providers/ollama-live/test", headers=auth(admin["token"])
    )
    assert tested.status_code == 200
    result = tested.json()["result"]
    assert result["ok"] is True, result
    assert result["models_discovered"] > 0

    discovered = await client.post(
        "/api/providers/ollama-live/discover", headers=auth(admin["token"])
    )
    assert discovered.status_code == 200, discovered.text
    assert discovered.json()["model_count"] > 0

    models = await client.get("/api/models", headers=auth(admin["token"]))
    assert models.status_code == 200
    payload = models.json()
    assert payload["model_count"] > 0
    assert all(model["provider"] == "ollama-live" for model in payload["models"])
