"""Authentication routes."""

from __future__ import annotations

import asyncio
import hashlib
import secrets
import uuid
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import parse_qs, urlencode, urlparse

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from core.database import get_db
from core.dependencies import get_current_user
from core.rate_limit import client_key, rate_limiter
from core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from models import User
from schemas import (
    ChangePasswordRequest,
    LoginRequest,
    SetPasswordRequest,
    SignupRequest,
    TokenResponse,
    UserEnvelope,
)
from services import auth_service, google_auth

router = APIRouter(prefix="/auth", tags=["auth"])

def _ensure_aware(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _cookie_secure(request: Request) -> bool:
    if settings.cookie_secure is not None:
        return settings.cookie_secure
    forwarded = (request.headers.get("x-forwarded-proto") or "").lower()
    return settings.is_production or request.url.scheme == "https" or forwarded == "https"


def _set_refresh_cookie(response: Response, request: Request, token: str) -> None:
    response.set_cookie(
        key=settings.refresh_cookie_name,
        value=token,
        httponly=True,
        secure=_cookie_secure(request),
        samesite="lax",
        path="/auth",
        max_age=settings.refresh_token_expire_days * 24 * 3600,
    )


def _clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(
        key=settings.refresh_cookie_name,
        path="/auth",
        httponly=True,
        samesite="lax",
    )


def _check_origin(request: Request) -> None:
    """Reject cross-site cookie use (defence in depth alongside SameSite)."""

    origin = request.headers.get("origin")
    if not origin:
        return
    if origin not in settings.cors_origin_list:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error": "origin_rejected", "message": "This origin is not allowed."},
        )


OAUTH_COOKIE_NAME = "sara_oauth_state"


def _oauth_state_digest(state: str) -> str:
    return hashlib.sha256(state.encode("utf-8")).hexdigest()


def _set_oauth_cookie(response: Response, request: Request, state: str) -> None:
    """Bind the OAuth flow to this browser (defends against login CSRF)."""

    response.set_cookie(
        key=OAUTH_COOKIE_NAME,
        value=_oauth_state_digest(state),
        httponly=True,
        secure=_cookie_secure(request),
        samesite="lax",
        path="/auth",
        max_age=settings.oauth_state_ttl_seconds,
    )


def _clear_oauth_cookie(response: Response, request: Request) -> None:
    response.delete_cookie(
        key=OAUTH_COOKIE_NAME,
        path="/auth",
        httponly=True,
        samesite="lax",
        secure=_cookie_secure(request),
    )


def _with_query(url: str, params: dict) -> str:
    return url + ("&" if "?" in url else "?") + urlencode(params)


def _token_response(user: User, token: str, expires_in: int, refresh: Optional[str] = None) -> TokenResponse:
    return TokenResponse(
        access_token=token,
        refresh_token=refresh,
        token_type="bearer",
        expires_in=expires_in,
        user=user,
    )


@router.post("/signup", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
async def signup(
    payload: SignupRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> TokenResponse:
    rate_limiter.check(
        "signup", client_key(request), settings.rate_limit_signup_per_minute
    )
    email = str(payload.email).strip()
    email_lower = email.lower()

    existing = await db.execute(select(User).where(User.email_lower == email_lower))
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"error": "email_taken", "message": "An account with this email already exists."},
        )

    total = (await db.execute(select(func.count()).select_from(User))).scalar_one()
    bootstrap = total == 0 and settings.first_user_is_admin

    user = User(
        email=email,
        email_lower=email_lower,
        hashed_password=await asyncio.to_thread(hash_password, payload.password),
        is_active=True,
        is_disabled=False,
        is_admin=bootstrap,
        # Public registration: new accounts are active at once and get their own
        # private workspace. No administrator approval is required.
        is_approved=True,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)

    token, expires_in = create_access_token(str(user.id))
    refresh, _ = await auth_service.issue_refresh_token(db, user)
    await db.commit()
    _set_refresh_cookie(response, request, refresh)
    return _token_response(user, token, expires_in)


@router.post("/login", response_model=TokenResponse)
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> TokenResponse:
    rate_limiter.check("login", client_key(request), settings.rate_limit_login_per_minute)
    email_lower = str(payload.email).strip().lower()
    result = await db.execute(select(User).where(User.email_lower == email_lower))
    user = result.scalar_one_or_none()

    if user is None or not await asyncio.to_thread(verify_password, payload.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"error": "invalid_credentials", "message": "Incorrect email or password."},
        )
    if user.is_disabled or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"status": "disabled", "message": "This account has been disabled."},
        )

    token, expires_in = create_access_token(str(user.id))
    refresh, _ = await auth_service.issue_refresh_token(db, user)
    await db.commit()
    _set_refresh_cookie(response, request, refresh)
    return _token_response(user, token, expires_in)


@router.post("/refresh", response_model=TokenResponse)
async def refresh(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> TokenResponse:
    _check_origin(request)
    rate_limiter.check("refresh", client_key(request), settings.rate_limit_refresh_per_minute)

    raw = request.cookies.get(settings.refresh_cookie_name)
    if not raw:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"error": "no_refresh_token", "message": "No refresh session was found."},
        )

    row = await auth_service.find_refresh_token(db, raw)
    if row is None:
        _clear_refresh_cookie(response)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"error": "invalid_refresh_token", "message": "This session is no longer valid."},
        )
    expires_at = _ensure_aware(row.expires_at)
    if expires_at is None or expires_at < datetime.now(timezone.utc):
        await auth_service.revoke_token(db, row)
        await db.commit()
        _clear_refresh_cookie(response)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"error": "expired_refresh_token", "message": "This session has expired."},
        )

    user = await db.get(User, row.user_id)
    if user is None or user.is_disabled or not user.is_active:
        await auth_service.revoke_all_for_user(db, row.user_id)
        await db.commit()
        _clear_refresh_cookie(response)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"status": "disabled", "message": "This account has been disabled."},
        )

    new_refresh = await auth_service.rotate_refresh_token(db, row, user)
    await db.commit()
    token, expires_in = create_access_token(str(user.id))
    _set_refresh_cookie(response, request, new_refresh)
    return _token_response(user, token, expires_in)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> Response:
    _check_origin(request)
    subject = None
    authorization = request.headers.get("authorization") or ""
    if authorization.lower().startswith("bearer "):
        subject = decode_access_token(authorization[7:].strip())
    if subject:
        try:
            await auth_service.revoke_all_for_user(db, uuid.UUID(subject))
            await db.commit()
        except (ValueError, TypeError):
            pass
    _clear_refresh_cookie(response)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.get("/providers")
async def auth_providers() -> dict:
    """Tell the login screen which sign-in methods this server supports."""

    return {
        "password": True,
        "google": settings.google_signin_available,
        "registration_open": True,
    }


# --- Google OpenID Connect -----------------------------------------------------------


def _frontend_redirect(params: dict) -> RedirectResponse:
    # /oauth/callback is a frontend route. /auth/* belongs to the backend API and
    # is proxied to it during development, so it must not collide with the SPA.
    base = settings.frontend_url.rstrip("/") + "/oauth/callback"
    query = urlencode({key: value for key, value in params.items() if value})
    return RedirectResponse(f"{base}?{query}" if query else base, status_code=status.HTTP_302_FOUND)


def _safe_redirect(target: Optional[str]) -> Optional[str]:
    if not target:
        return None
    allowed = {settings.frontend_url.rstrip("/")}
    for origin in settings.cors_origin_list:
        allowed.add(origin.rstrip("/"))
    for origin in allowed:
        if target == origin or target.startswith(origin + "/"):
            return target
    return None


@router.get("/google/start")
async def google_start(request: Request, db: AsyncSession = Depends(get_db)) -> RedirectResponse:
    """Start Google sign-in: 302 to Google's consent screen."""

    rate_limiter.check("oauth_start", client_key(request), 30)
    redirect_to = _safe_redirect(request.query_params.get("redirect"))
    try:
        url = await google_auth.create_authorization(db, redirect_to)
    except google_auth.GoogleAuthError as exc:
        return _frontend_redirect({"error": exc.code, "message": exc.message})
    response = RedirectResponse(url, status_code=status.HTTP_302_FOUND)
    state = (parse_qs(urlparse(url).query).get("state") or [""])[0]
    if state:
        _set_oauth_cookie(response, request, state)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/google/callback")
async def google_callback(
    request: Request,
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    """Handle Google's redirect, verify the ID token and start a session."""

    rate_limiter.check("oauth_callback", client_key(request), 30)
    if error:
        return _frontend_redirect({"error": "access_denied", "message": "Google sign-in was cancelled."})
    if not code or not state:
        return _frontend_redirect({"error": "invalid_request", "message": "Google sign-in response was incomplete."})
    # The flow must finish in the same browser that started it. Without this
    # check an attacker could send a victim a callback link for the attacker's
    # own Google account (login CSRF).
    browser_state = request.cookies.get(OAUTH_COOKIE_NAME) or ""
    if not browser_state or not secrets.compare_digest(
        browser_state, _oauth_state_digest(state)
    ):
        return _frontend_redirect(
            {
                "error": "invalid_state",
                "message": "This Google sign-in did not start in this browser. Start Google sign-in again.",
            }
        )
    stored = await google_auth.consume_state(db, state)
    if stored is None:
        return _frontend_redirect(
            {"error": "invalid_state", "message": "This Google sign-in request expired or was already used. Try again."}
        )
    try:
        id_token = await google_auth.exchange_code(code, stored.code_verifier)
        identity = await google_auth.verify_id_token(id_token, stored.nonce)
        user, _created = await google_auth.sign_in_or_register(db, identity)
    except google_auth.GoogleAuthError as exc:
        await db.rollback()
        return _frontend_redirect({"error": exc.code, "message": exc.message})

    if user.is_disabled or not user.is_active:
        await db.rollback()
        return _frontend_redirect({"error": "disabled", "message": "This account has been disabled."})

    refresh, _ = await auth_service.issue_refresh_token(db, user)
    await db.commit()

    target = _safe_redirect(stored.redirect_to)
    response = _frontend_redirect({"status": "ok"},) if not target else RedirectResponse(
        _with_query(target, {"status": "ok"}), status_code=status.HTTP_302_FOUND
    )
    _set_refresh_cookie(response, request, refresh)
    _clear_oauth_cookie(response, request)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/me", response_model=UserEnvelope)
async def me(user: User = Depends(get_current_user)) -> UserEnvelope:
    return UserEnvelope(user=user)


async def _replace_password(
    db: AsyncSession,
    request: Request,
    response: Response,
    user: User,
    new_password: str,
) -> Response:
    """Store a new password hash and rotate every existing session."""

    user.hashed_password = await asyncio.to_thread(hash_password, new_password)
    user.has_password = True
    await auth_service.revoke_all_for_user(db, user.id)
    refresh, _ = await auth_service.issue_refresh_token(db, user)
    await db.commit()
    _set_refresh_cookie(response, request, refresh)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.post("/set-password", status_code=status.HTTP_204_NO_CONTENT)
async def set_password(
    payload: SetPasswordRequest,
    request: Request,
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """First password for a Google-only account (no current password exists)."""

    _check_origin(request)
    rate_limiter.check("set-password", client_key(request, str(user.id)), 10)
    if user.has_password:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "error": "password_already_set",
                "message": "This account already has a password. Use change password instead.",
            },
        )
    return await _replace_password(db, request, response, user, payload.new_password)


@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    _check_origin(request)
    rate_limiter.check("change-password", client_key(request, str(user.id)), 10)
    if not user.has_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "password_not_set",
                "message": "This account has no password yet. Use set password instead.",
            },
        )
    if not await asyncio.to_thread(verify_password, payload.current_password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "invalid_password", "message": "The current password is incorrect."},
        )
    return await _replace_password(db, request, response, user, payload.new_password)
