"""Password hashing, token creation and secret encryption."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple

import jwt
from cryptography.fernet import Fernet, InvalidToken
from passlib.context import CryptContext

from core.config import settings

pwd_context = CryptContext(schemes=["argon2"], deprecated="auto")

ACCESS_TOKEN_TYPE = "access"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    try:
        return pwd_context.verify(password, hashed)
    except (ValueError, TypeError):
        return False


def create_access_token(subject: str) -> Tuple[str, int]:
    """Return ``(token, expires_in_seconds)`` for a user id."""

    expires_delta = timedelta(minutes=settings.access_token_expire_minutes)
    now = utcnow()
    payload: Dict[str, Any] = {
        "sub": str(subject),
        "type": ACCESS_TOKEN_TYPE,
        "iat": int(now.timestamp()),
        "exp": int((now + expires_delta).timestamp()),
        "jti": secrets.token_hex(8),
    }
    token = jwt.encode(payload, settings.secret_key, algorithm=settings.algorithm)
    return token, int(expires_delta.total_seconds())


def decode_access_token(token: str) -> Optional[str]:
    """Return the subject of a valid access token, or ``None``."""

    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=[settings.algorithm])
    except jwt.PyJWTError:
        return None
    if payload.get("type") != ACCESS_TOKEN_TYPE:
        return None
    subject = payload.get("sub")
    return str(subject) if subject else None


def generate_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# --- Provider credential encryption -------------------------------------------------

def _fernet_key() -> bytes:
    raw = settings.provider_credential_encryption_key or ""
    if raw:
        # Accept either a Fernet key or an arbitrary passphrase.
        try:
            base64.urlsafe_b64decode(raw.encode("utf-8"))
            if len(base64.urlsafe_b64decode(raw.encode("utf-8"))) == 32:
                return raw.encode("utf-8")
        except Exception:
            pass
        digest = hashlib.sha256(raw.encode("utf-8")).digest()
    else:
        # No dedicated key configured: derive deterministically from SECRET_KEY so
        # credentials remain encrypted at rest (production sets a dedicated key).
        digest = hashlib.sha256(f"sara-provider-credentials:{settings.secret_key}".encode()).digest()
    return base64.urlsafe_b64encode(digest)


def encrypt_secret(value: str) -> str:
    return Fernet(_fernet_key()).encrypt(value.encode("utf-8")).decode("utf-8")


def decrypt_secret(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    try:
        return Fernet(_fernet_key()).decrypt(value.encode("utf-8")).decode("utf-8")
    except (InvalidToken, ValueError):
        return None


# --- Signed file download URLs -------------------------------------------------------

def _signing_key() -> bytes:
    return hashlib.sha256(f"sara-download:{settings.secret_key}".encode()).digest()


def sign_download_token(stored_name: str, ttl_seconds: Optional[int] = None) -> str:
    ttl = ttl_seconds if ttl_seconds is not None else settings.signed_url_ttl_seconds
    expires = int(utcnow().timestamp()) + ttl
    payload = f"{stored_name}:{expires}".encode("utf-8")
    signature = hmac.new(_signing_key(), payload, hashlib.sha256).hexdigest()
    return f"{expires}.{signature}"


def verify_download_token(stored_name: str, token: str) -> bool:
    try:
        expires_raw, signature = token.split(".", 1)
        expires = int(expires_raw)
    except (ValueError, AttributeError):
        return False
    if expires < int(utcnow().timestamp()):
        return False
    payload = f"{stored_name}:{expires}".encode("utf-8")
    expected = hmac.new(_signing_key(), payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)
