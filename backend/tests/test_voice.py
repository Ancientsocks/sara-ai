"""Voice session authentication and lifecycle."""

from __future__ import annotations

from tests.conftest import auth


async def test_voice_session_lifecycle(client, admin, conversation):
    created = await client.post(
        "/api/voice/sessions",
        headers=auth(admin["token"]),
        json={
            "conversation_id": conversation["id"],
            "model": conversation["model"],
            "provider": conversation["provider"],
        },
    )
    assert created.status_code == 201, created.text
    session = created.json()
    assert session["conversation_id"] == conversation["id"]

    listing = await client.get("/api/voice/sessions", headers=auth(admin["token"]))
    assert [row["id"] for row in listing.json()] == [session["id"]]

    # Opening a second session for the same conversation replaces the first.
    again = await client.post(
        "/api/voice/sessions",
        headers=auth(admin["token"]),
        json={"conversation_id": conversation["id"], "model": conversation["model"]},
    )
    assert again.status_code == 201
    listing = await client.get("/api/voice/sessions", headers=auth(admin["token"]))
    assert [row["id"] for row in listing.json()] == [again.json()["id"]]

    closed = await client.delete(
        f"/api/voice/sessions/{again.json()['id']}", headers=auth(admin["token"])
    )
    assert closed.status_code == 204
    listing = await client.get("/api/voice/sessions", headers=auth(admin["token"]))
    assert listing.json() == []


async def test_voice_session_requires_auth(client, conversation):
    response = await client.post(
        "/api/voice/sessions",
        json={"conversation_id": conversation["id"], "model": conversation["model"]},
    )
    assert response.status_code == 401


async def test_voice_session_hides_other_users_conversation(
    client, admin, member, conversation
):
    response = await client.post(
        "/api/voice/sessions",
        headers=auth(member["token"]),
        json={"conversation_id": conversation["id"], "model": conversation["model"]},
    )
    assert response.status_code == 404
