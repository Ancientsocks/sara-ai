"""Administration."""

from __future__ import annotations

from tests.conftest import auth


async def test_admin_stats_and_users(client, admin, member):
    stats = await client.get("/api/admin/stats", headers=auth(admin["token"]))
    assert stats.status_code == 200
    payload = stats.json()["stats"]
    assert payload["users"] == 2
    assert payload["admins"] == 1
    assert payload["pending_users"] == 0

    users = await client.get("/api/admin/users", headers=auth(admin["token"]))
    assert {user["email"] for user in users.json()["users"]} == {
        "admin@example.com",
        "member@example.com",
    }


async def test_non_admin_is_forbidden(client, member):
    assert (await client.get("/api/admin/stats", headers=auth(member["token"]))).status_code == 403
    assert (await client.get("/api/admin/users", headers=auth(member["token"]))).status_code == 403


async def test_admin_cannot_demote_or_disable_self(client, admin):
    user_id = admin["user"]["id"]
    demote = await client.patch(
        f"/api/admin/users/{user_id}", headers=auth(admin["token"]), json={"is_admin": False}
    )
    assert demote.status_code == 400
    disable = await client.patch(
        f"/api/admin/users/{user_id}", headers=auth(admin["token"]), json={"is_disabled": True}
    )
    assert disable.status_code == 400


async def test_admin_can_promote_member(client, admin, member):
    response = await client.patch(
        f"/api/admin/users/{member['user']['id']}",
        headers=auth(admin["token"]),
        json={"is_admin": True},
    )
    assert response.status_code == 200
    updated = next(
        user for user in response.json()["users"] if user["id"] == member["user"]["id"]
    )
    assert updated["is_admin"] is True
