"""Authentication routes."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from core.database import get_db
from core.dependencies import get_current_user, get_current_user_pending_allowed
from core.rate_limit import client_key, rate_limiter
from core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from models import User
from schemas import ChangePasswordRequest, LoginRequest, SignupRequest, TokenResponse, UserEnvelope
from services import auth_service

router = APIRouter(prefix="/auth", tags=["auth"])

PENDING_DETAIL = {
    "status": "pending_approval",
    "message": "An administrator must approve your account before you can sign in.",
}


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
        hashed_password=hash_password(payload.password),
        is_active=True,
        is_disabled=False,
        is_admin=bootstrap,
        is_approved=bootstrap,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)

    if not bootstrap:
        # Issue a limited session so the waiting screen can detect approval
        # without forcing the member to sign in again. Protected endpoints still
        # reject unapproved accounts until an administrator approves them.
        token, expires_in = create_access_token(str(user.id))
        refresh, _ = await auth_service.issue_refresh_token(db, user)
        await db.commit()
        _set_refresh_cookie(response, request, refresh)
        response.status_code = status.HTTP_202_ACCEPTED
        return _token_response(user, token, expires_in, refresh)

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

    if user is None or not verify_password(payload.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"error": "invalid_credentials", "message": "Incorrect email or password."},
        )
    if user.is_disabled or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"status": "disabled", "message": "This account has been disabled."},
        )
    if not user.is_approved:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=PENDING_DETAIL)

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
    # Pending accounts keep their limited session so the waiting screen can
    # detect approval without another login; protected endpoints still reject them.
    if not user.is_approved:
        new_refresh = await auth_service.rotate_refresh_token(db, row, user)
        await db.commit()
        token, expires_in = create_access_token(str(user.id))
        _set_refresh_cookie(response, request, new_refresh)
        return _token_response(user, token, expires_in, new_refresh)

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


@router.get("/me", response_model=UserEnvelope)
async def me(user: User = Depends(get_current_user_pending_allowed)) -> UserEnvelope:
    return UserEnvelope(user=user)


@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    rate_limiter.check("change-password", client_key(request, str(user.id)), 10)
    if not verify_password(payload.current_password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "invalid_password", "message": "The current password is incorrect."},
        )
    user.hashed_password = hash_password(payload.new_password)
    await auth_service.revoke_all_for_user(db, user.id)
    refresh, _ = await auth_service.issue_refresh_token(db, user)
    await db.commit()
    _set_refresh_cookie(response, request, refresh)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response
