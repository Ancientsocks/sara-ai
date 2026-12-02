"""Authentication behaviour."""

from __future__ import annotations

from tests.conftest import ADMIN_EMAIL, ADMIN_PASSWORD, auth


async def test_first_user_is_admin(client):
    response = await client.post(
        "/auth/signup", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
    )
    assert response.status_code == 201
    body = response.json()
    assert body["user"]["is_admin"] is True
    assert body["user"]["is_approved"] is True
    assert body["access_token"]

    me = await client.get("/auth/me", headers=auth(body["access_token"]))
    assert me.status_code == 200
    assert me.json()["user"]["email"] == ADMIN_EMAIL


async def test_duplicate_email_rejected(client, admin):
    response = await client.post(
        "/auth/signup", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD}
    )
    assert response.status_code == 409


async def test_second_user_is_pending_until_approved(client, admin):
    signup = await client.post(
        "/auth/signup", json={"email": "second@example.com", "password": "secondpass123"}
    )
    assert signup.status_code == 202
    assert signup.json()["user"]["is_approved"] is False
    assert signup.json()["access_token"]

    blocked = await client.post(
        "/auth/login", json={"email": "second@example.com", "password": "secondpass123"}
    )
    assert blocked.status_code == 403
    assert blocked.json()["detail"]["status"] == "pending_approval"

    users = await client.get("/api/admin/users", headers=auth(admin["token"]))
    target = next(user for user in users.json()["users"] if user["email"] == "second@example.com")
    approved = await client.patch(
        f"/api/admin/users/{target['id']}",
        headers=auth(admin["token"]),
        json={"is_approved": True},
    )
    assert approved.status_code == 200

    login = await client.post(
        "/auth/login", json={"email": "second@example.com", "password": "secondpass123"}
    )
    assert login.status_code == 200
    assert login.json()["user"]["is_approved"] is True


async def test_wrong_password_rejected(client, admin):
    response = await client.post(
        "/auth/login", json={"email": ADMIN_EMAIL, "password": "wrong-password"}
    )
    assert response.status_code == 401


async def test_refresh_rotation_and_origin_check(client, admin):
    refreshed = await client.post("/auth/refresh")
    assert refreshed.status_code == 200
    assert refreshed.json()["access_token"]

    # The rotated cookie remains usable.
    again = await client.post("/auth/refresh")
    assert again.status_code == 200

    blocked = await client.post("/auth/refresh", headers={"Origin": "https://evil.example"})
    assert blocked.status_code == 403

    fin = await client.post("/auth/logout", headers=auth(admin["token"]))
    assert fin.status_code == 204
    after = await client.post("/auth/refresh")
    assert after.status_code == 401


async def test_password_change_invalidates_old_password(client, admin, member):
    changed = await client.post(
        "/auth/change-password",
        headers=auth(member["token"]),
        json={"current_password": "memberpass123", "new_password": "brandnewpass1"},
    )
    assert changed.status_code == 204

    old = await client.post(
        "/auth/login", json={"email": "member@example.com", "password": "memberpass123"}
    )
    assert old.status_code == 401

    new = await client.post(
        "/auth/login", json={"email": "member@example.com", "password": "brandnewpass1"}
    )
    assert new.status_code == 200


async def test_disabled_user_cannot_login_or_use_token(client, admin, member):
    users = await client.get("/api/admin/users", headers=auth(admin["token"]))
    target = next(user for user in users.json()["users"] if user["email"] == "member@example.com")
    response = await client.patch(
        f"/api/admin/users/{target['id']}",
        headers=auth(admin["token"]),
        json={"is_disabled": True},
    )
    assert response.status_code == 200

    login = await client.post(
        "/auth/login", json={"email": "member@example.com", "password": "memberpass123"}
    )
    assert login.status_code == 403
    me = await client.get("/auth/me", headers=auth(member["token"]))
    assert me.status_code == 403


async def test_unauthenticated_access_rejected(client):
    response = await client.get("/api/conversations")
    assert response.status_code == 401
