"""Google OpenID Connect sign-in.

Real RS256 tokens are generated in the test with a throw-away key pair; only
Google's JWKS endpoint and token endpoint are replaced.
"""

from __future__ import annotations

import base64
import time
from urllib.parse import parse_qs, urlparse

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import select

from core.database import SessionLocal
from core.security import hash_password
from models import User
from services import google_auth

CLIENT_ID = "test-client-id.apps.googleusercontent.com"
KID = "test-key-1"


def _rsa_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def google(monkeypatch):
    from core.config import settings

    key = _rsa_key()
    other = _rsa_key()
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    jwk["kid"] = KID
    jwk["alg"] = "RS256"
    jwk["use"] = "sig"

    monkeypatch.setattr(settings, "google_client_id", CLIENT_ID)
    monkeypatch.setattr(settings, "google_client_secret", "test-secret")
    monkeypatch.setattr(settings, "frontend_url", "http://127.0.0.1:5173")
    monkeypatch.setattr(settings, "public_base_url", "http://test")
    monkeypatch.setattr(settings, "google_signin_enabled", True)

    async def fake_fetch_jwks(force: bool = False):
        return {KID: jwk}

    monkeypatch.setattr(google_auth, "fetch_jwks", fake_fetch_jwks)

    state = {"token": None, "exchanges": 0}

    async def fake_exchange(code: str, code_verifier: str) -> str:
        state["exchanges"] += 1
        assert code_verifier
        return state["token"]

    monkeypatch.setattr(google_auth, "exchange_code", fake_exchange)

    def make_token(claims: dict | None = None, signing_key=None, kid: str = KID) -> str:
        now = int(time.time())
        base = {
            "iss": "https://accounts.google.com",
            "aud": CLIENT_ID,
            "azp": CLIENT_ID,
            "sub": "google-sub-123",
            "email": "new.user@gmail.com",
            "email_verified": True,
            "name": "New User",
            "picture": "https://example.com/p.png",
            "iat": now,
            "exp": now + 600,
        }
        if claims:
            base.update(claims)
        headers = {"kid": kid}
        token = jwt.encode(base, signing_key or key, algorithm="RS256", headers=headers)
        return token

    return {
        "key": key,
        "other_key": other,
        "state": state,
        "make_token": make_token,
    }


def _extract_state(start_response) -> str:
    location = start_response.headers["location"]
    query = parse_qs(urlparse(location).query)
    assert query["client_id"] == [CLIENT_ID]
    assert query["redirect_uri"] == ["http://test/auth/google/callback"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["scope"] == ["openid email profile"]
    return query["state"][0]


async def _start(client):
    response = await client.get("/auth/google/start", follow_redirects=False)
    assert response.status_code == 302
    return _extract_state(response)


async def _callback(client, state: str, code: str = "auth-code"):
    return await client.get(
        f"/auth/google/callback?code={code}&state={state}", follow_redirects=False
    )


def _nonce_from_token(token: str) -> str:
    return jwt.decode(token, options={"verify_signature": False})["nonce"]


async def test_google_button_hidden_while_signin_disabled(client, google, monkeypatch):
    from core.config import settings

    # Credentials exist, but the temporary switch hides the button.
    monkeypatch.setattr(settings, "google_signin_enabled", False)
    response = await client.get("/auth/providers")
    body = response.json()
    assert body["google"] is False
    assert body["password"] is True
    assert body["registration_open"] is True


async def test_google_login_creates_account_and_session(client, google):
    response = await client.get("/auth/providers")
    assert response.json()["google"] is True

    state = await _start(client)
    token = google["make_token"]({"nonce": await _current_nonce(client, state)})
    google["state"]["token"] = token
    result = await _callback(client, state)
    assert result.status_code == 302
    assert result.headers["location"].startswith("http://127.0.0.1:5173/oauth/callback?status=ok")
    assert "sara_refresh_token" in result.cookies or "sara_refresh_token" in result.headers.get(
        "set-cookie", ""
    )
    assert "id_token" not in result.headers["location"]

    refreshed = await client.post("/auth/refresh")
    assert refreshed.status_code == 200, refreshed.text
    me = await client.get("/auth/me", headers={"Authorization": f"Bearer {refreshed.json()['access_token']}"})
    user = me.json()["user"]
    assert user["email"] == "new.user@gmail.com"
    assert user["name"] == "New User"
    assert user["picture_url"] == "https://example.com/p.png"
    assert user["auth_provider"] == "google"
    assert user["has_password"] is False
    assert user["is_approved"] is True

    # A second sign-in reuses the same account (no duplicate).
    state2 = await _start(client)
    google["state"]["token"] = google["make_token"](
        {"nonce": await _current_nonce(client, state2), "name": "Renamed User"}
    )
    second = await _callback(client, state2)
    assert second.status_code == 302
    assert "status=ok" in second.headers["location"]
    async with SessionLocal() as session:
        users = (await session.execute(select(User))).scalars().all()
        assert len(users) == 1
        assert users[0].name == "Renamed User"


async def _current_nonce(client, state: str) -> str:
    """Read the nonce stored for a state (the state itself is a random secret)."""

    from sqlalchemy import select as _select

    from models import OAuthState

    async with SessionLocal() as session:
        row = (
            await session.execute(
                _select(OAuthState).where(OAuthState.state_hash == google_auth._hash_state(state))
            )
        ).scalar_one()
        return row.nonce


async def test_invalid_signature_is_rejected(client, google):
    state = await _start(client)
    nonce = await _current_nonce(client, state)
    google["state"]["token"] = google["make_token"]({"nonce": nonce}, signing_key=google["other_key"])
    result = await _callback(client, state)
    assert result.status_code == 302
    assert "error=invalid_token" in result.headers["location"]
    async with SessionLocal() as session:
        assert (await session.execute(select(User))).scalars().first() is None


async def test_expired_token_is_rejected(client, google):
    state = await _start(client)
    nonce = await _current_nonce(client, state)
    now = int(time.time())
    google["state"]["token"] = google["make_token"](
        {"nonce": nonce, "iat": now - 1200, "exp": now - 600}
    )
    result = await _callback(client, state)
    assert "error=token_expired" in result.headers["location"]


async def test_unverified_email_is_rejected(client, google):
    state = await _start(client)
    nonce = await _current_nonce(client, state)
    for unverified in (False, "false"):
        state = await _start(client)
        nonce = await _current_nonce(client, state)
        google["state"]["token"] = google["make_token"](
            {"nonce": nonce, "email_verified": unverified}
        )
        result = await _callback(client, state)
        assert "error=email_unverified" in result.headers["location"]
    async with SessionLocal() as session:
        assert (await session.execute(select(User))).scalars().first() is None


async def test_wrong_audience_and_issuer_are_rejected(client, google):
    state = await _start(client)
    nonce = await _current_nonce(client, state)
    google["state"]["token"] = google["make_token"](
        {"nonce": nonce, "aud": "someone-else.apps.googleusercontent.com"}
    )
    assert "error=invalid_audience" in (await _callback(client, state)).headers["location"]

    state = await _start(client)
    nonce = await _current_nonce(client, state)
    google["state"]["token"] = google["make_token"](
        {"nonce": nonce, "iss": "https://evil.example"}
    )
    assert "error=invalid_issuer" in (await _callback(client, state)).headers["location"]


async def test_nonce_mismatch_and_reused_state_are_rejected(client, google):
    state = await _start(client)
    google["state"]["token"] = google["make_token"]({"nonce": "wrong-nonce"})
    assert "error=invalid_nonce" in (await _callback(client, state)).headers["location"]

    # The state was consumed even though verification failed.
    reused = await _callback(client, state)
    assert "error=invalid_state" in reused.headers["location"]

    # A state that was never issued is rejected.
    missing = await _callback(client, "not-a-real-state")
    assert "error=invalid_state" in missing.headers["location"]


async def test_existing_password_account_is_linked_safely(client, google):
    async with SessionLocal() as session:
        session.add(
            User(
                email="new.user@gmail.com",
                email_lower="new.user@gmail.com",
                hashed_password=hash_password("existingpass123"),
                is_admin=True,
                is_approved=True,
            )
        )
        await session.commit()

    state = await _start(client)
    nonce = await _current_nonce(client, state)
    google["state"]["token"] = google["make_token"]({"nonce": nonce})
    result = await _callback(client, state)
    assert "status=ok" in result.headers["location"]

    async with SessionLocal() as session:
        users = (await session.execute(select(User))).scalars().all()
        assert len(users) == 1
        assert users[0].google_sub == "google-sub-123"
        assert users[0].is_admin is True
    # Pre-hijack defence: the old password is disabled when Google links to an
    # existing password account, because signup never proved email ownership.
    login = await client.post(
        "/auth/login", json={"email": "new.user@gmail.com", "password": "existingpass123"}
    )
    assert login.status_code == 401

    # A different Google account cannot take over the same email.
    state = await _start(client)
    nonce = await _current_nonce(client, state)
    google["state"]["token"] = google["make_token"](
        {"nonce": nonce, "sub": "different-google-sub"}
    )
    conflict = await _callback(client, state)
    assert "error=account_conflict" in conflict.headers["location"]


async def test_logout_and_expired_refresh_session(client, google):
    state = await _start(client)
    nonce = await _current_nonce(client, state)
    google["state"]["token"] = google["make_token"]({"nonce": nonce})
    await _callback(client, state)
    refreshed = await client.post("/auth/refresh")
    assert refreshed.status_code == 200
    token = refreshed.json()["access_token"]

    logged_out = await client.post("/auth/logout", headers={"Authorization": f"Bearer {token}"})
    assert logged_out.status_code == 204
    after = await client.post("/auth/refresh")
    assert after.status_code == 401


async def test_google_callback_cancelled_when_google_returns_error(client, google):
    result = await client.get(
        "/auth/google/callback?error=access_denied", follow_redirects=False
    )
    assert "error=access_denied" in result.headers["location"]


async def test_google_start_reports_missing_configuration(client, monkeypatch):
    from core.config import settings

    monkeypatch.setattr(settings, "google_client_id", None)
    monkeypatch.setattr(settings, "google_client_secret", None)
    result = await client.get("/auth/google/start", follow_redirects=False)
    assert result.status_code == 302
    assert "error=google_not_configured" in result.headers["location"]


async def test_callback_without_browser_state_cookie_is_rejected(client, google):
    """Login CSRF: a callback started in another browser must not sign this one in."""

    response = await client.get("/auth/google/start", follow_redirects=False)
    state = _extract_state(response)
    # A different browser has no sara_oauth_state cookie.
    client.cookies.clear()
    result = await _callback(client, state)
    assert "error=invalid_state" in result.headers["location"]
    refreshed = await client.post("/auth/refresh")
    assert refreshed.status_code == 401


async def test_google_only_account_can_set_password_then_login(client, google):
    state = await _start(client)
    nonce = await _current_nonce(client, state)
    google["state"]["token"] = google["make_token"]({"nonce": nonce})
    await _callback(client, state)
    refreshed = await client.post("/auth/refresh")
    assert refreshed.status_code == 200
    token = refreshed.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # No password exists yet: change-password is refused, login fails.
    change = await client.post(
        "/auth/change-password",
        headers=headers,
        json={"current_password": "anything123", "new_password": "brandnewpass1"},
    )
    assert change.status_code == 400
    assert change.json()["detail"]["error"] == "password_not_set"
    login = await client.post(
        "/auth/login", json={"email": "new.user@gmail.com", "password": "anything123"}
    )
    assert login.status_code == 401

    # Set the first password without a current password.
    wrong_origin = await client.post(
        "/auth/set-password",
        headers={**headers, "Origin": "https://evil.example"},
        json={"new_password": "brandnewpass1"},
    )
    assert wrong_origin.status_code == 403
    short = await client.post(
        "/auth/set-password", headers=headers, json={"new_password": "short"}
    )
    assert short.status_code == 422

    before = client.cookies.get("sara_refresh_token")
    created = await client.post(
        "/auth/set-password", headers=headers, json={"new_password": "brandnewpass1"}
    )
    assert created.status_code == 204, created.text
    # Session rotation: the old refresh token no longer works, the new cookie does.
    assert client.cookies.get("sara_refresh_token") != before
    rotated = await client.post("/auth/refresh")
    assert rotated.status_code == 200
    new_headers = {"Authorization": f"Bearer {rotated.json()['access_token']}"}
    me = await client.get("/auth/me", headers=new_headers)
    assert me.json()["user"]["has_password"] is True

    # A second set-password call is refused; change-password now works.
    again = await client.post(
        "/auth/set-password", headers=new_headers, json={"new_password": "anotherpass1"}
    )
    assert again.status_code == 409
    changed = await client.post(
        "/auth/change-password",
        headers=new_headers,
        json={"current_password": "brandnewpass1", "new_password": "changedpass1"},
    )
    assert changed.status_code == 204

    # Password login works now, including after the old sessions were revoked.
    login = await client.post(
        "/auth/login", json={"email": "new.user@gmail.com", "password": "changedpass1"}
    )
    assert login.status_code == 200
    assert login.json()["user"]["has_password"] is True


async def test_set_password_requires_authentication(client):
    response = await client.post("/auth/set-password", json={"new_password": "brandnewpass1"})
    assert response.status_code == 401
