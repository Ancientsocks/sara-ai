"""Google OpenID Connect sign-in.

The flow is a server-side authorization-code flow with PKCE, a one-time state
and a nonce. The browser only ever sees Google's consent screen and a redirect
back to this API; tokens are verified here and never trusted from the client.

Verification rules for the Google ID token:
* RS256 signature checked against Google's published JWKS.
* ``iss`` is ``accounts.google.com`` or ``https://accounts.google.com``.
* ``aud`` equals our client id (and ``azp`` matches when present).
* ``exp`` (and ``iat`` with a small clock skew) is valid.
* ``nonce`` equals the nonce stored with this state.
* ``email_verified`` is true. Unverified identities are rejected.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import secrets
import time
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

import httpx
import jwt
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from core.security import utcnow
from models import OAuthState, RefreshToken, User

logger = logging.getLogger("sara.google_auth")

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
ISSUERS = {"accounts.google.com", "https://accounts.google.com"}

# Cached Google signing keys: (fetched_at_monotonic, keys by kid)
_JWKS_CACHE: Dict[str, Any] = {"fetched_at": 0.0, "keys": {}, "max_age": 0.0}


class GoogleAuthError(Exception):
    """Raised for any failed Google sign-in step; message is safe to show."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _hash_state(state: str) -> str:
    return hashlib.sha256(state.encode("utf-8")).hexdigest()


def _pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


async def create_authorization(
    session: AsyncSession, redirect_to: Optional[str] = None
) -> str:
    """Create a one-time state row and return Google's consent URL."""

    if not settings.google_oidc_enabled:
        raise GoogleAuthError(
            "google_not_configured",
            "Google sign-in is not configured on this server. Set GOOGLE_CLIENT_ID and "
            "GOOGLE_CLIENT_SECRET.",
        )
    # Opportunistic clean-up of expired states.
    await session.execute(delete(OAuthState).where(OAuthState.expires_at < utcnow()))

    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)[:96]
    session.add(
        OAuthState(
            state_hash=_hash_state(state),
            nonce=nonce,
            code_verifier=verifier,
            redirect_to=redirect_to or None,
            expires_at=utcnow() + timedelta(seconds=settings.oauth_state_ttl_seconds),
        )
    )
    await session.commit()

    params = {
        "client_id": (settings.google_client_id or "").strip(),
        "redirect_uri": settings.resolved_google_redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce,
        "code_challenge": _pkce_challenge(verifier),
        "code_challenge_method": "S256",
        "prompt": "select_account",
        "access_type": "online",
    }
    return f"{AUTHORIZE_URL}?{urlencode(params)}"


async def consume_state(session: AsyncSession, state: str) -> Optional[OAuthState]:
    """Look up and delete a state row. A state can only be used once."""

    if not state:
        return None
    result = await session.execute(
        select(OAuthState).where(OAuthState.state_hash == _hash_state(state))
    )
    row = result.scalar_one_or_none()
    if row is None:
        return None
    await session.delete(row)
    await session.commit()
    expires_at = row.expires_at
    if expires_at.tzinfo is None:  # SQLite stores naive timestamps
        from datetime import timezone

        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at < utcnow():
        return None
    return row


async def exchange_code(code: str, code_verifier: str) -> str:
    """Exchange the authorization code for tokens and return the id_token."""

    data = {
        "code": code,
        "client_id": (settings.google_client_id or "").strip(),
        "client_secret": (settings.google_client_secret or "").strip(),
        "redirect_uri": settings.resolved_google_redirect_uri,
        "grant_type": "authorization_code",
        "code_verifier": code_verifier,
    }
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.post(TOKEN_URL, data=data)
    except httpx.HTTPError as exc:
        raise GoogleAuthError("google_unreachable", "Google could not be reached. Try again.") from exc
    if response.status_code != 200:
        logger.warning("Google token exchange failed with HTTP %s", response.status_code)
        raise GoogleAuthError("google_exchange_failed", "Google sign-in could not be completed.")
    payload = response.json()
    id_token = payload.get("id_token")
    if not isinstance(id_token, str) or not id_token:
        raise GoogleAuthError("google_no_id_token", "Google did not return an identity token.")
    return id_token


async def fetch_jwks(force: bool = False) -> Dict[str, Any]:
    """Return Google signing keys, cached for the max-age of the response."""

    now = time.monotonic()
    if (
        not force
        and _JWKS_CACHE["keys"]
        and now - _JWKS_CACHE["fetched_at"] < min(_JWKS_CACHE["max_age"] or 3600, 3600)
    ):
        return _JWKS_CACHE["keys"]
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.get(JWKS_URL)
            response.raise_for_status()
            payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise GoogleAuthError("google_jwks_failed", "Google's signing keys could not be loaded.") from exc
    keys: Dict[str, Any] = {}
    for jwk in payload.get("keys", []):
        if isinstance(jwk, dict) and jwk.get("kid"):
            keys[str(jwk["kid"])] = jwk
    if not keys:
        raise GoogleAuthError("google_jwks_empty", "Google returned no signing keys.")
    cache_control = response.headers.get("cache-control", "")
    max_age = 3600.0
    for part in cache_control.split(","):
        part = part.strip()
        if part.startswith("max-age="):
            try:
                max_age = float(part.split("=", 1)[1])
            except ValueError:
                pass
    _JWKS_CACHE.update(fetched_at=now, keys=keys, max_age=max_age)
    return keys


@dataclass
class GoogleIdentity:
    sub: str
    email: str
    email_verified: bool
    name: Optional[str]
    picture: Optional[str]


def _decode_with_keys(jwks: Dict[str, Any], id_token: str) -> Dict[str, Any]:
    try:
        header = jwt.get_unverified_header(id_token)
    except jwt.PyJWTError as exc:
        raise GoogleAuthError("invalid_token", "The Google identity token is malformed.") from exc
    if header.get("alg") != "RS256":
        raise GoogleAuthError("invalid_token", "The Google identity token uses an unexpected algorithm.")
    kid = header.get("kid")
    jwk = jwks.get(str(kid)) if kid else None
    if jwk is None:
        raise KeyError("kid")  # caller retries with fresh keys
    try:
        key = jwt.PyJWK(jwk).key
    except Exception as exc:  # noqa: BLE001
        raise GoogleAuthError("invalid_token", "Google's signing key could not be read.") from exc
    try:
        return jwt.decode(
            id_token,
            key,
            algorithms=["RS256"],
            audience=(settings.google_client_id or "").strip(),
            issuer=list(ISSUERS),
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
            leeway=30,
        )
    except jwt.ExpiredSignatureError as exc:
        raise GoogleAuthError("token_expired", "The Google identity token has expired.") from exc
    except jwt.InvalidAudienceError as exc:
        raise GoogleAuthError("invalid_audience", "The Google identity token is for another application.") from exc
    except jwt.InvalidIssuerError as exc:
        raise GoogleAuthError("invalid_issuer", "The Google identity token has an invalid issuer.") from exc
    except jwt.PyJWTError as exc:
        raise GoogleAuthError("invalid_token", "The Google identity token is invalid.") from exc


async def verify_id_token(id_token: str, expected_nonce: str) -> GoogleIdentity:
    """Verify a Google ID token and return the identity it proves."""

    if not settings.google_oidc_enabled:
        raise GoogleAuthError("google_not_configured", "Google sign-in is not configured.")
    jwks = await fetch_jwks()
    try:
        claims = _decode_with_keys(jwks, id_token)
    except KeyError:
        # Unknown key id: Google may have rotated keys. Refresh once.
        jwks = await fetch_jwks(force=True)
        try:
            claims = _decode_with_keys(jwks, id_token)
        except KeyError as exc:
            raise GoogleAuthError("invalid_token", "The Google identity token is signed with an unknown key.") from exc

    if not expected_nonce or not secrets.compare_digest(str(claims.get("nonce") or ""), expected_nonce):
        raise GoogleAuthError("invalid_nonce", "The Google sign-in response did not match this request.")
    azp = claims.get("azp")
    if azp and azp != (settings.google_client_id or "").strip():
        raise GoogleAuthError("invalid_audience", "The Google identity token is for another application.")

    sub = str(claims.get("sub") or "").strip()
    email = str(claims.get("email") or "").strip()
    if not sub or not email or "@" not in email:
        raise GoogleAuthError("invalid_claims", "Google did not provide an email address.")
    # Google may encode the boolean as true or "true"; anything else is false.
    email_verified = claims.get("email_verified")
    verified = email_verified is True or str(email_verified).lower() == "true"
    if not verified:
        raise GoogleAuthError("email_unverified", "Your Google email address is not verified.")
    return GoogleIdentity(
        sub=sub,
        email=email,
        email_verified=verified,
        name=(str(claims.get("name")).strip() or None) if claims.get("name") else None,
        picture=(str(claims.get("picture")).strip() or None) if claims.get("picture") else None,
    )


async def sign_in_or_register(session: AsyncSession, identity: GoogleIdentity) -> Tuple[User, bool]:
    """Find, link or create the user for a verified Google identity.

    Returns ``(user, created)``. Raises GoogleAuthError when an existing account
    cannot be linked safely (for example a different Google account already
    owns this email).
    """

    email_lower = identity.email.strip().lower()

    by_sub = (
        await session.execute(select(User).where(User.google_sub == identity.sub))
    ).scalar_one_or_none()
    if by_sub is not None:
        if by_sub.email_lower != email_lower:
            # The user changed their Google email; keep the verified address current.
            conflict = (
                await session.execute(
                    select(User).where(User.email_lower == email_lower, User.id != by_sub.id)
                )
            ).scalar_one_or_none()
            if conflict is not None:
                raise GoogleAuthError(
                    "account_conflict", "Another account already uses this email address."
                )
            by_sub.email = identity.email
            by_sub.email_lower = email_lower
        by_sub.name = identity.name or by_sub.name
        by_sub.picture_url = identity.picture or by_sub.picture_url
        by_sub.auth_provider = "google"
        await session.flush()
        return by_sub, False

    existing = (
        await session.execute(select(User).where(User.email_lower == email_lower))
    ).scalar_one_or_none()
    if existing is not None:
        if existing.google_sub and existing.google_sub != identity.sub:
            raise GoogleAuthError(
                "account_conflict",
                "This email is already linked to a different Google account.",
            )
        # Safe link: Google proved ownership of this verified email address.
        existing.google_sub = identity.sub
        existing.name = identity.name or existing.name
        existing.picture_url = identity.picture or existing.picture_url
        # Pre-hijack defence: anyone could have registered this email with a
        # password before the real owner proved it with Google, because signup
        # does not verify email. Disable that password and sign out every old
        # session. The real owner keeps the account and can set a new password.
        existing.hashed_password = "!google!" + secrets.token_urlsafe(48)
        existing.has_password = False
        existing.auth_provider = "google"
        await session.execute(delete(RefreshToken).where(RefreshToken.user_id == existing.id))
        await session.flush()
        return existing, False

    from sqlalchemy import func

    total = (await session.execute(select(func.count()).select_from(User))).scalar_one()
    bootstrap = total == 0 and settings.first_user_is_admin
    user = User(
        email=identity.email,
        email_lower=email_lower,
        # Unusable random password: Google-only accounts cannot use password login
        # until they set one.
        hashed_password="!google!" + secrets.token_urlsafe(48),
        has_password=False,
        google_sub=identity.sub,
        name=identity.name,
        picture_url=identity.picture,
        auth_provider="google",
        is_active=True,
        is_disabled=False,
        is_admin=bootstrap,
        is_approved=True,
    )
    session.add(user)
    await session.flush()
    return user, True
