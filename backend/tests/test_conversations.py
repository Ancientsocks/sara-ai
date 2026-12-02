"""Conversation persistence and ownership."""

from __future__ import annotations

from tests.conftest import auth


async def test_conversation_lifecycle(client, admin, conversation):
    listing = await client.get("/api/conversations", headers=auth(admin["token"]))
    assert listing.status_code == 200
    assert len(listing.json()["conversations"]) == 1

    detail = await client.get(
        f"/api/conversations/{conversation['id']}", headers=auth(admin["token"])
    )
    assert detail.status_code == 200
    assert detail.json()["conversation"]["messages"] == []

    renamed = await client.patch(
        f"/api/conversations/{conversation['id']}",
        headers=auth(admin["token"]),
        json={"title": "Renamed thread"},
    )
    assert renamed.status_code == 200
    assert renamed.json()["conversation"]["title"] == "Renamed thread"

    deleted = await client.delete(
        f"/api/conversations/{conversation['id']}", headers=auth(admin["token"])
    )
    assert deleted.status_code == 204
    missing = await client.get(
        f"/api/conversations/{conversation['id']}", headers=auth(admin["token"])
    )
    assert missing.status_code == 404


async def test_other_users_cannot_read_or_delete(client, admin, member, conversation):
    read = await client.get(
        f"/api/conversations/{conversation['id']}", headers=auth(member["token"])
    )
    assert read.status_code == 404

    removed = await client.delete(
        f"/api/conversations/{conversation['id']}", headers=auth(member["token"])
    )
    assert removed.status_code == 404

    listing = await client.get("/api/conversations", headers=auth(member["token"]))
    assert listing.json()["conversations"] == []


async def test_message_deletion_enforces_ownership(client, admin, member, conversation):
    # Persist a message directly, then try to delete it as another user.
    from core.database import SessionLocal
    from models import Conversation, Message

    import uuid

    async with SessionLocal() as session:
        message = Message(
            conversation_id=uuid.UUID(conversation["id"]),
            role="user",
            content="hello",
            status="complete",
        )
        session.add(message)
        await session.commit()
        await session.refresh(message)
        message_id = message.id

    denied = await client.delete(
        f"/api/conversations/{conversation['id']}/messages/{message_id}",
        headers=auth(member["token"]),
    )
    assert denied.status_code == 404

    deleted = await client.delete(
        f"/api/conversations/{conversation['id']}/messages/{message_id}",
        headers=auth(admin["token"]),
    )
    assert deleted.status_code == 204
