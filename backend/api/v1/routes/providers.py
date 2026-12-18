"""Personal provider connections.

Every connection belongs to one user. A user can only list, test, edit, delete,
discover models for, or use their own connections. Provider names are scoped to
the owner, so two users can both have a connection called "openai" without
seeing each other's key, models or status.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import uuid
from typing import Any, Dict, Optional
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from core.database import get_db
from core.dependencies import get_current_user
from core.security import encrypt_secret
from models import Provider, ProviderModel, User
from providers.base import ProviderError
from providers.registry import PROVIDER_SPECS, catalog_payload
from schemas import (
    ProviderCreate,
    ProviderModelUpdate,
    ProviderUpdate,
    ProviderVerifyRequest,
)
from services import audit_service, provider_service

router = APIRouter(prefix="/providers", tags=["providers"])


def _clean_extra(extra: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not isinstance(extra, dict):
        return {}
    cleaned: Dict[str, Any] = {}

    def _int(key: str, minimum: int, maximum: int) -> None:
        if key in extra and extra[key] is not None:
            try:
                cleaned[key] = max(minimum, min(maximum, int(extra[key])))
            except (TypeError, ValueError):
                pass

    _int("timeout_seconds", 5, 600)
    _int("connect_timeout_seconds", 1, 120)
    _int("max_retries", 0, 10)
    if "verify_tls" in extra:
        cleaned["verify_tls"] = bool(extra["verify_tls"])
    if extra.get("auth_method") in {"bearer", "header", "none"}:
        cleaned["auth_method"] = extra["auth_method"]
    if isinstance(extra.get("api_key_header"), str) and extra["api_key_header"].strip():
        cleaned["api_key_header"] = extra["api_key_header"].strip()[:64]
    if isinstance(extra.get("models_path"), str) and extra["models_path"].strip():
        cleaned["models_path"] = extra["models_path"].strip()[:255]
    headers = extra.get("headers")
    if isinstance(headers, dict):
        cleaned["headers"] = {
            str(key)[:64]: str(value)[:1024]
            for key, value in list(headers.items())[:20]
            if str(key).strip() and str(value).strip()
        }
    if extra.get("category") in {"local", "external"}:
        cleaned["category"] = extra["category"]
    if isinstance(extra.get("live_model"), str) and extra["live_model"].strip():
        cleaned["live_model"] = extra["live_model"].strip()[:255]
    if isinstance(extra.get("live_voice"), str) and extra["live_voice"].strip():
        cleaned["live_voice"] = extra["live_voice"].strip()[:64]
    return cleaned


async def _is_local_endpoint(url: Optional[str]) -> bool:
    if not url:
        return False
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if not host:
        return False
    if host in {"localhost", "host.docker.internal", "ollama"} or host.endswith(".local"):
        return True
    try:
        address = ipaddress.ip_address(host)
        return address.is_private or address.is_loopback or address.is_link_local
    except ValueError:
        pass
    if host.startswith(("192.168.", "10.", "127.")):
        return True
    # Resolve hostnames that point at private space.
    try:
        for info in await asyncio.to_thread(socket.getaddrinfo, host, None):
            address = ipaddress.ip_address(info[4][0])
            if address.is_private or address.is_loopback or address.is_link_local:
                return True
    except (socket.gaierror, ValueError, OSError):
        return False
    return False


async def _guard_local_endpoint(base_url: Optional[str], provider_type: str) -> None:
    """Refuse server-side calls to private networks on a public deployment.

    This keeps a public user from probing or using the server host's own local
    Ollama instance or other internal services. Operators who run a trusted
    local endpoint can opt in with ALLOW_LOCAL_PROVIDERS=true.
    """

    if settings.local_providers_allowed:
        return
    if provider_type == "ollama" or await _is_local_endpoint(base_url):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error": "local_provider_not_allowed",
                "message": "This server does not allow local or private-network provider URLs. "
                "Connect a hosted provider with your own API key instead.",
            },
        )


async def _require_provider(db: AsyncSession, name: str, user: User) -> Provider:
    provider = await provider_service.get_provider_by_name(db, name, owner_id=user.id)
    if provider is None:
        raise HTTPException(status_code=404, detail="Connection not found.")
    return provider


@router.get("/catalog")
async def catalog(user: User = Depends(get_current_user)) -> dict:
    return {"providers": catalog_payload()}


@router.get("")
async def list_providers(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    result = await db.execute(
        select(Provider)
        .where(Provider.owner_id == user.id)
        .order_by(Provider.created_at)
    )
    providers = list(result.scalars().all())
    counts = await provider_service.model_counts(db, owner_id=user.id)
    return {
        "providers": [
            provider_service.provider_to_dict(provider, counts.get(provider.id, 0))
            for provider in providers
        ]
    }


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_provider(
    payload: ProviderCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    if payload.provider_type not in PROVIDER_SPECS:
        raise HTTPException(status_code=400, detail="Unknown provider type.")
    existing = await provider_service.get_provider_by_name(
        db, payload.name, owner_id=user.id
    )
    if existing is not None:
        raise HTTPException(
            status_code=409, detail="You already have a connection with this name."
        )

    spec = PROVIDER_SPECS[payload.provider_type]
    base_url = payload.base_url or spec.default_base_url
    if payload.provider_type == "custom" and not base_url:
        raise HTTPException(status_code=400, detail="A custom connection requires a base URL.")
    await _guard_local_endpoint(base_url, payload.provider_type)

    extra = _clean_extra(payload.extra_config)
    if payload.category:
        extra["category"] = payload.category

    provider = Provider(
        owner_id=user.id,
        name=payload.name,
        provider_type=payload.provider_type,
        display_name=payload.display_name or spec.display_name,
        base_url=base_url,
        api_key_encrypted=encrypt_secret(payload.api_key) if payload.api_key else None,
        is_enabled=payload.is_enabled,
        is_default=payload.is_default,
        source="database",
        extra_config=extra,
    )
    if payload.is_default:
        await provider_service.clear_default(db, owner_id=user.id)
    db.add(provider)
    await audit_service.record(
        db,
        action="provider.create",
        actor_id=user.id,
        target=provider.name,
        detail={"provider_type": provider.provider_type},
    )
    await db.commit()
    await db.refresh(provider)
    return {"provider": provider_service.provider_to_dict(provider, 0)}


@router.patch("/{name}")
async def update_provider(
    name: str,
    payload: ProviderUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    provider = await _require_provider(db, name, user)
    if payload.provider_type is not None:
        if payload.provider_type not in PROVIDER_SPECS:
            raise HTTPException(status_code=400, detail="Unknown provider type.")
        provider.provider_type = payload.provider_type
    if payload.display_name is not None:
        provider.display_name = payload.display_name
    if payload.base_url is not None:
        provider.base_url = payload.base_url or None
    if payload.api_key:
        provider.api_key_encrypted = encrypt_secret(payload.api_key)
    if payload.is_enabled is not None:
        provider.is_enabled = payload.is_enabled
    if payload.extra_config is not None:
        extra = _clean_extra(payload.extra_config)
        merged = dict(provider.extra_config or {})
        merged.update(extra)
        if payload.category:
            merged["category"] = payload.category
        provider.extra_config = merged
    elif payload.category:
        merged = dict(provider.extra_config or {})
        merged["category"] = payload.category
        provider.extra_config = merged
    await _guard_local_endpoint(
        provider.base_url or (PROVIDER_SPECS.get(provider.provider_type).default_base_url if PROVIDER_SPECS.get(provider.provider_type) else None),
        provider.provider_type,
    )
    if payload.is_default is True:
        await provider_service.clear_default(db, except_id=provider.id, owner_id=user.id)
        provider.is_default = True

    await audit_service.record(
        db, action="provider.update", actor_id=user.id, target=provider.name
    )
    await db.commit()
    await db.refresh(provider)
    counts = await provider_service.model_counts(db, owner_id=user.id)
    return {"provider": provider_service.provider_to_dict(provider, counts.get(provider.id, 0))}


@router.delete("/{name}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_provider(
    name: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    provider = await _require_provider(db, name, user)
    await audit_service.record(
        db, action="provider.delete", actor_id=user.id, target=provider.name
    )
    await db.delete(provider)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{name}/test")
async def test_provider(
    name: str,
    check_chat: bool = False,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    provider = await _require_provider(db, name, user)
    result = await provider_service.run_connection_test(provider, check_chat=check_chat)
    await db.commit()
    return {"result": result}


@router.get("/{name}/models")
async def provider_models(
    name: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    provider = await _require_provider(db, name, user)
    result = await db.execute(
        select(ProviderModel)
        .where(ProviderModel.provider_id == provider.id)
        .order_by(ProviderModel.model_id)
    )
    return {
        "models": [provider_service.model_row_to_dict(row) for row in result.scalars().all()]
    }


@router.post("/{name}/discover")
async def discover_models(
    name: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    provider = await _require_provider(db, name, user)
    try:
        count, rows = await provider_service.discover_models(db, provider)
    except ProviderError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error": "discovery_failed", "message": exc.message},
        ) from exc
    await audit_service.record(
        db,
        action="provider.discover",
        actor_id=user.id,
        target=provider.name,
        detail={"models": count},
    )
    await db.commit()
    return {
        "model_count": count,
        "models": [provider_service.model_row_to_dict(row) for row in rows],
    }


@router.post("/{name}/verify-models")
async def verify_models(
    name: str,
    payload: Optional[ProviderVerifyRequest] = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Prove each model with a real completion; never trust the model list alone."""

    provider = await _require_provider(db, name, user)
    requested = payload.model_ids if payload else None
    rows = await provider_service.verify_models(db, provider, requested)
    await audit_service.record(
        db,
        action="provider.verify_models",
        actor_id=user.id,
        target=provider.name,
        detail={
            "models": len(rows),
            "available": sum(1 for row in rows if row.verification_status == "available"),
            "unavailable": sum(1 for row in rows if row.verification_status == "unavailable"),
        },
    )
    await db.commit()
    return {
        "model_count": len(rows),
        "available": sum(1 for row in rows if row.verification_status == "available"),
        "unavailable": sum(1 for row in rows if row.verification_status == "unavailable"),
        "unverified": sum(1 for row in rows if row.verification_status == "unverified"),
        "models": [provider_service.model_row_to_dict(row) for row in rows],
    }


@router.patch("/{name}/models/{model_ref}")
async def update_model(
    name: str,
    model_ref: str,
    payload: ProviderModelUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    provider = await _require_provider(db, name, user)
    row: Optional[ProviderModel] = None
    try:
        row = await db.get(ProviderModel, uuid.UUID(model_ref))
        if row is not None and row.provider_id != provider.id:
            row = None
    except (ValueError, TypeError):
        row = None
    if row is None:
        result = await db.execute(
            select(ProviderModel).where(
                ProviderModel.provider_id == provider.id,
                ProviderModel.model_id == model_ref,
            )
        )
        row = result.scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Model not found.")
    row.is_enabled = payload.is_enabled
    await db.commit()
    return {"model": provider_service.model_row_to_dict(row)}
