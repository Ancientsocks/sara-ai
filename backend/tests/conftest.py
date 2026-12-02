"""Pytest fixtures.

The environment is configured before any application module is imported so the
cached settings point at throw-away test storage.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

TEST_ROOT = Path(tempfile.mkdtemp(prefix="sara-ai-tests-"))

os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{(TEST_ROOT / 'test.db').as_posix()}"
os.environ["SECRET_KEY"] = "test-secret-key-not-for-production-0123456789"
os.environ["ENVIRONMENT"] = "test"
os.environ["RATE_LIMIT_ENABLED"] = "false"
os.environ["UPLOAD_DIR"] = str(TEST_ROOT / "uploads")
os.environ["FIRST_USER_IS_ADMIN"] = "true"

import uuid  # noqa: E402

import httpx  # noqa: E402
import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402
from sqlalchemy import select  # noqa: E402

import models  # noqa: E402,F401  (register tables)
from core.database import Base, SessionLocal, engine  # noqa: E402
from main import app  # noqa: E402
from models import ProviderModel  # noqa: E402

ADMIN_EMAIL = "admin@example.com"
ADMIN_PASSWORD = "password123"


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture(autouse=True)
async def reset_database():
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
        await connection.run_sync(Base.metadata.create_all)
    yield


@pytest_asyncio.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        yield http


@pytest_asyncio.fixture
async def admin(client):
    response = await client.post(
        "/auth/signup", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
    )
    assert response.status_code == 201, response.text
    payload = response.json()
    return {"token": payload["access_token"], "user": payload["user"]}


@pytest_asyncio.fixture
async def member(client, admin):
    email, password = "member@example.com", "memberpass123"
    response = await client.post("/auth/signup", json={"email": email, "password": password})
    assert response.status_code == 403
    users = await client.get("/api/admin/users", headers=auth(admin["token"]))
    target = next(user for user in users.json()["users"] if user["email"] == email)
    await client.patch(
        f"/api/admin/users/{target['id']}",
        headers=auth(admin["token"]),
        json={"is_approved": True},
    )
    login = await client.post("/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200, login.text
    return {"token": login.json()["access_token"], "user": login.json()["user"]}


@pytest_asyncio.fixture
async def ollama_provider(client, admin):
    """A provider connection plus one discovered model row (no network)."""

    response = await client.post(
        "/api/providers",
        headers=auth(admin["token"]),
        json={
            "name": "ollama-test",
            "provider_type": "ollama",
            "display_name": "Ollama Test",
            "base_url": "http://127.0.0.1:11434",
            "category": "local",
            "extra_config": {"auth_method": "none", "category": "local"},
        },
    )
    assert response.status_code == 201, response.text
    async with SessionLocal() as session:
        provider = (
            await session.execute(
                select(models.Provider).where(models.Provider.name == "ollama-test")
            )
        ).scalar_one()
        session.add(
            ProviderModel(
                provider_id=provider.id,
                model_id="qwen2.5:7b",
                display_name="qwen2.5:7b",
                is_enabled=True,
                capabilities={"source": "test"},
                raw_metadata={},
            )
        )
        await session.commit()
    return {"name": "ollama-test", "model": "qwen2.5:7b"}


@pytest_asyncio.fixture
async def conversation(client, ollama_provider, admin):
    response = await client.post(
        "/api/conversations",
        headers=auth(admin["token"]),
        json={"title": "New chat", "provider": ollama_provider["name"], "model": ollama_provider["model"]},
    )
    assert response.status_code == 201, response.text
    return response.json()["conversation"]
