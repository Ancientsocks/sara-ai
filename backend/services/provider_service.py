"""Provider and model-registry logic."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import replace
from datetime import datetime
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.security import decrypt_secret, utcnow
from models import Provider, ProviderModel
from providers.base import ChatSettings, ProviderConfig, ProviderError
from providers.registry import build_adapter, get_spec

logger = logging.getLogger("sara.providers")

LOCAL_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "host.docker.internal", "ollama"}


def _is_local_url(url: Optional[str]) -> bool:
    if not url:
        return False
    host = (urlparse(url).hostname or "").lower()
    return host in LOCAL_HOSTS or host.startswith("192.168.") or host.startswith("10.")


def resolved_base_url(provider: Provider) -> str:
    spec = get_spec(provider.provider_type)
    return (provider.base_url or (spec.default_base_url if spec else "") or "").rstrip("/")


def provider_category(provider: Provider) -> str:
    extra = provider.extra_config or {}
    explicit = extra.get("category")
    if explicit in {"local", "external"}:
        return explicit
    spec = get_spec(provider.provider_type)
    if spec and spec.default_category != "auto":
        return spec.default_category
    return "local" if _is_local_url(resolved_base_url(provider)) else "external"


def build_config(provider: Provider) -> ProviderConfig:
    extra = provider.extra_config or {}
    headers = extra.get("headers") if isinstance(extra.get("headers"), dict) else {}
    return ProviderConfig(
        name=provider.name,
        provider_type=provider.provider_type,
        base_url=resolved_base_url(provider),
        api_key=decrypt_secret(provider.api_key_encrypted),
        timeout_seconds=int(extra.get("timeout_seconds") or 60),
        connect_timeout_seconds=int(extra.get("connect_timeout_seconds") or 15),
        max_retries=int(extra.get("max_retries") or 3),
        verify_tls=bool(extra.get("verify_tls", True)),
        auth_method=str(extra.get("auth_method") or "bearer"),
        api_key_header=extra.get("api_key_header"),
        models_path=extra.get("models_path"),
        headers={str(k): str(v) for k, v in headers.items()},
        category=provider_category(provider),
    )


def provider_to_dict(provider: Provider, model_count: int = 0) -> Dict:
    spec = get_spec(provider.provider_type)
    extra = provider.extra_config or {}
    api_key = decrypt_secret(provider.api_key_encrypted)
    # Never return any part of the credential, not even a suffix.
    preview = "••••••••" if provider.api_key_encrypted else None
    credential_error = None
    if provider.api_key_encrypted and not api_key:
        credential_error = "Stored credential could not be decrypted with the configured key."
    header_names = list((extra.get("headers") or {}).keys()) if isinstance(extra.get("headers"), dict) else []
    return {
        "id": provider.id,
        "name": provider.name,
        "provider_type": provider.provider_type,
        "display_name": provider.display_name,
        "base_url": provider.base_url,
        "is_enabled": provider.is_enabled,
        "is_default": provider.is_default,
        "source": provider.source,
        "category": provider_category(provider),
        "api_format": (spec.api_format if spec else "openai"),
        "advanced": {
            "timeout_seconds": int(extra.get("timeout_seconds") or 60),
            "connect_timeout_seconds": int(extra.get("connect_timeout_seconds") or 15),
            "max_retries": int(extra.get("max_retries") or 3),
            "verify_tls": bool(extra.get("verify_tls", True)),
            "auth_method": str(extra.get("auth_method") or ("bearer" if provider.api_key_encrypted else "none")),
            "api_key_header": extra.get("api_key_header"),
            "models_path": extra.get("models_path"),
            "header_names": header_names,
        },
        "requires_api_key": bool(spec.requires_api_key) if spec else False,
        "api_key_set": bool(provider.api_key_encrypted),
        "api_key_preview": preview,
        "supports_model_discovery": bool(spec.supports_model_discovery) if spec else True,
        "supports_streaming": bool(spec.supports_streaming) if spec else True,
        "last_tested_at": provider.last_tested_at,
        "last_test_ok": provider.last_test_ok,
        "last_test_message": provider.last_test_message,
        "last_success_at": provider.last_success_at,
        "created_at": provider.created_at,
        "updated_at": provider.updated_at,
        "model_count": model_count,
        "credential_error": credential_error,
    }


async def get_provider_by_name(session: AsyncSession, name: str) -> Optional[Provider]:
    result = await session.execute(select(Provider).where(Provider.name == name))
    return result.scalar_one_or_none()


async def model_counts(session: AsyncSession) -> Dict[object, int]:
    result = await session.execute(select(ProviderModel.provider_id))
    counts: Dict[object, int] = {}
    for (provider_id,) in result.all():
        counts[provider_id] = counts.get(provider_id, 0) + 1
    return counts


async def run_connection_test(
    provider: Provider, check_chat: bool = False
) -> Dict:
    """Truthful connectivity test: a success requires a real provider response."""

    started = time.perf_counter()
    spec = get_spec(provider.provider_type)
    requires_key = bool(spec.requires_api_key) if spec else False
    models: List[Any] = []
    chat_ok: Optional[bool] = None
    chat_model: Optional[str] = None
    error_payload: Optional[Dict] = None
    stage = "config"

    # Level 1: local configuration validation (instantaneous).
    base_url = resolved_base_url(provider)
    if not base_url or not base_url.lower().startswith(("http://", "https://")):
        error_payload = {"message": "Base URL must be a full http:// or https:// URL."}
    if requires_key and not decrypt_secret(provider.api_key_encrypted):
        error_payload = {"message": "An API key is required for this provider."}
    extra = provider.extra_config or {}
    auth_method = str(extra.get("auth_method") or "bearer")
    if auth_method == "header" and not extra.get("api_key_header"):
        error_payload = {"message": "A custom API key header name is required."}
    if error_payload:
        latency_ms = int((time.perf_counter() - started) * 1000)
        provider.last_tested_at = utcnow()
        provider.last_test_ok = False
        provider.last_test_message = error_payload["message"]
        return {
            "ok": False,
            "provider": provider.name,
            "latency_ms": latency_ms,
            "models_discovered": 0,
            "message": error_payload["message"],
            "stage": "config",
            "chat_ok": None,
            "chat_model": None,
            "error": error_payload,
        }

    # Level 2/3: authentication + model discovery with bounded timeouts.
    stage = "discovery"
    adapter = build_adapter(build_config(provider))
    config = build_config(provider)
    config = replace(
        config,
        timeout_seconds=min(int(config.timeout_seconds or 60), 20),
        connect_timeout_seconds=min(int(config.connect_timeout_seconds or 15), 10),
        max_retries=0,
    )
    adapter = build_adapter(config)
    try:
        models = await adapter.list_models()
    except ProviderError as exc:
        error_payload = exc.as_dict()
    except Exception as exc:  # noqa: BLE001 - reported to the caller, not hidden
        logger.warning("Provider %s test failed: %s", provider.name, exc.__class__.__name__)
        error_payload = {"message": f"Connection failed ({exc.__class__.__name__})."}

    # Level 4 (optional, auth proof): one tiny completion for key providers.
    # This is kept separate and bounded so it cannot block basic verification.
    if not error_payload and requires_key and models:
        stage = "model_test"
        candidates = [m for m in models if "embed" not in str(m.model_id).lower()] or models
        candidates = sorted(candidates, key=_chat_test_sort_key)[:3]
        chat_failures: List[str] = []
        for chosen in candidates:
            chat_model = chosen.model_id
            try:
                result = await adapter.chat(
                    chat_model,
                    [{"role": "user", "content": "Reply with the single word OK."}],
                    settings=ChatSettings(temperature=0.0, max_tokens=8),
                )
                if (result.get("content") or "").strip():
                    chat_ok = True
                    error_payload = None
                    break
                chat_failures.append(f"{chat_model}: empty completion")
            except ProviderError as exc:
                chat_failures.append(f"{chat_model}: {exc.message}")
                if exc.status_code and 400 <= exc.status_code < 500 and exc.status_code != 429:
                    chat_ok = False
                else:
                    chat_ok = None
            except Exception as exc:  # noqa: BLE001
                chat_failures.append(f"{chat_model}: {exc.__class__.__name__}")
                chat_ok = None
        else:
            if error_payload is None:
                chat_ok = False
                error_payload = {"message": "No discovered model completed a chat request. " + "; ".join(chat_failures[:3])}

    if check_chat and not error_payload and models and chat_ok is not True:
        # Explicit full verification requested by the administrator.
        stage = "model_test"
        candidates = [m for m in models if "embed" not in str(m.model_id).lower()] or models
        candidates = sorted(candidates, key=_chat_test_sort_key)[:3]
        chat_failures: List[str] = []
        for chosen in candidates:
            chat_model = chosen.model_id
            try:
                result = await adapter.chat(
                    chat_model,
                    [{"role": "user", "content": "Reply with the single word OK."}],
                    settings=ChatSettings(temperature=0.0, max_tokens=16),
                )
                if (result.get("content") or "").strip():
                    chat_ok = True
                    error_payload = None
                    break
                chat_failures.append(f"{chat_model}: empty completion")
            except ProviderError as exc:
                chat_failures.append(f"{chat_model}: {exc.message}")
                if exc.status_code and 400 <= exc.status_code < 500 and exc.status_code != 429:
                    error_payload = exc.as_dict()
            except Exception as exc:  # noqa: BLE001
                chat_failures.append(f"{chosen.model_id}: {exc.__class__.__name__}")
        if chat_ok is not True and error_payload is None:
            chat_ok = False
            error_payload = {"message": "No discovered model completed a chat request. " + "; ".join(chat_failures[:3])}

    latency_ms = int((time.perf_counter() - started) * 1000)
    ok = error_payload is None
    if ok:
        stage = "connected"
        message = f"Connected. {len(models)} model{'s' if len(models) != 1 else ''} discovered."
        if chat_ok:
            message += f" Chat verified with {chat_model}."
    else:
        stage = stage or "discovery"
        message = str(error_payload.get("message") if error_payload else "Connection failed.")

    provider.last_tested_at = utcnow()
    provider.last_test_ok = ok
    provider.last_test_message = message
    if ok:
        provider.last_success_at = provider.last_tested_at

    return {
        "ok": ok,
        "provider": provider.name,
        "latency_ms": latency_ms,
        "models_discovered": len(models),
        "message": message,
        "stage": stage,
        "chat_ok": chat_ok,
        "chat_model": chat_model,
        "error": error_payload,
    }


def _chat_test_sort_key(descriptor) -> Tuple[float, str]:
    """Rank models by an explicit parameter hint in the ID (8b, 3.1b, 135m).

    This only interprets what the provider returned; it is not a model allowlist.
    Models without a hint rank last, so an unknown huge model is not preferred.
    """

    model_id = descriptor.model_id.lower()
    match = re.search(r"(\d+(?:\.\d+)?)\s*([bm])(?![a-z])", model_id)
    size = float("inf")
    if match:
        value = float(match.group(1))
        size = value / 1000 if match.group(2) == "m" else value
    return size, model_id


async def discover_models(session: AsyncSession, provider: Provider) -> Tuple[int, List[ProviderModel]]:
    adapter = build_adapter(build_config(provider))
    descriptors = await adapter.list_models()

    existing_result = await session.execute(
        select(ProviderModel).where(ProviderModel.provider_id == provider.id)
    )
    existing = {row.model_id: row for row in existing_result.scalars().all()}
    returned_ids = {descriptor.model_id for descriptor in descriptors}

    # A model that the account can no longer access must disappear from the
    # registry; otherwise discovery would only ever accumulate stale entries.
    for model_id, row in existing.items():
        if model_id not in returned_ids:
            await session.delete(row)

    for descriptor in descriptors:
        row = existing.get(descriptor.model_id)
        if row is None:
            row = ProviderModel(
                provider_id=provider.id,
                model_id=descriptor.model_id,
                is_enabled=True,
            )
            session.add(row)
        row.display_name = descriptor.display_name
        row.context_length = descriptor.context_length
        row.max_output_tokens = descriptor.max_output_tokens
        row.capabilities = descriptor.capabilities or {}
        row.raw_metadata = descriptor.raw or {}
        if row.verification_status is None:
            row.verification_status = "unverified"
        row.discovered_at = utcnow()

    provider.last_tested_at = utcnow()
    provider.last_test_ok = True
    provider.last_test_message = f"Discovered {len(descriptors)} model(s)."
    provider.last_success_at = provider.last_tested_at
    await session.flush()

    rows_result = await session.execute(
        select(ProviderModel)
        .where(ProviderModel.provider_id == provider.id)
        .order_by(ProviderModel.model_id)
    )
    return len(descriptors), list(rows_result.scalars().all())


def model_row_to_dict(row: ProviderModel) -> Dict:
    return {
        "id": row.id,
        "model_id": row.model_id,
        "display_name": row.display_name or row.model_id,
        "context_length": row.context_length,
        "max_output_tokens": row.max_output_tokens,
        "capabilities": row.capabilities or {},
        "is_enabled": row.is_enabled,
        "verification_status": row.verification_status or "unverified",
        "last_verified_at": row.last_verified_at,
        "verification_message": row.verification_message,
        "discovered_at": row.discovered_at,
    }


def _pricing_from_raw(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    pricing = raw.get("pricing") if isinstance(raw, dict) else None
    if isinstance(pricing, dict):
        return pricing
    return None


def _is_free_model(model_id: str, raw: Dict[str, Any], capabilities: Dict[str, Any]) -> Optional[bool]:
    lowered = model_id.lower()
    if "free" in lowered or lowered.endswith(":free"):
        return True
    if isinstance(capabilities, dict) and capabilities.get("free") is True:
        return True
    pricing = raw.get("pricing") if isinstance(raw, dict) else None
    if isinstance(pricing, dict):
        try:
            prompt = float(pricing.get("prompt", pricing.get("input", 0)) or 0)
            completion = float(pricing.get("completion", pricing.get("output", 0)) or 0)
            return prompt == 0 and completion == 0
        except (TypeError, ValueError):
            return None
    return None


async def registry_models(session: AsyncSession) -> List[Dict]:
    result = await session.execute(
        select(ProviderModel, Provider)
        .join(Provider, Provider.id == ProviderModel.provider_id)
        .where(
            ProviderModel.is_enabled.is_(True),
            Provider.is_enabled.is_(True),
            # A model that failed a real completion is never offered for chat
            # unless an administrator verifies it successfully again.
            ProviderModel.verification_status != "unavailable",
        )
        .order_by(Provider.name, ProviderModel.model_id)
    )
    models: List[Dict] = []
    for model, provider in result.all():
        models.append(
            {
                "id": model.model_id,
                "provider": provider.name,
                "provider_type": provider.provider_type,
                "display_name": model.display_name or model.model_id,
                "context_length": model.context_length,
                "max_output_tokens": model.max_output_tokens,
                "capabilities": model.capabilities or {},
                "verification_status": model.verification_status or "unverified",
                "last_verified_at": model.last_verified_at,
                "discovered_at": model.discovered_at,
                "pricing": _pricing_from_raw(model.raw_metadata or {}),
                "is_free": _is_free_model(model.model_id, model.raw_metadata or {}, model.capabilities or {}),
            }
        )
    return models


async def verify_models(
    session: AsyncSession,
    provider: Provider,
    model_ids: Optional[List[str]] = None,
) -> List[ProviderModel]:
    """Ask every selected model for a real completion and record the outcome.

    Discovery only proves a model was listed. Many gateways list models the
    account cannot actually call, so availability is never inferred from the
    model list. Requests are small, concurrent and bounded by a shorter timeout
    so one slow model cannot hold the whole pass.
    """

    query = select(ProviderModel).where(ProviderModel.provider_id == provider.id)
    if model_ids:
        query = query.where(ProviderModel.model_id.in_(model_ids))
    rows = list((await session.execute(query.order_by(ProviderModel.model_id))).scalars().all())
    if not rows:
        return []

    config = build_config(provider)
    config = replace(
        config,
        timeout_seconds=min(int(config.timeout_seconds or 60), 45),
        connect_timeout_seconds=min(int(config.connect_timeout_seconds or 15), 10),
        max_retries=0,
    )
    adapter = build_adapter(config)
    # Providers commonly rate-limit the free tier; keep the pass gentle.
    semaphore = asyncio.Semaphore(2)

    async def check(row: ProviderModel) -> None:
        async with semaphore:
            if not provider.is_enabled:
                row.verification_status = "unverified"
                row.verification_message = "Provider is disabled."
            else:
                try:
                    prompt = [{"role": "user", "content": "Reply with the single word OK."}]
                    result = await adapter.chat(
                        row.model_id,
                        prompt,
                        settings=ChatSettings(temperature=0.0, max_tokens=128),
                    )
                    content = (result.get("content") or "").strip()
                    if not content:
                        # Reasoning models can spend the first tokens on hidden
                        # reasoning; retry once with room for a visible answer
                        # before concluding anything.
                        result = await adapter.chat(
                            row.model_id,
                            prompt,
                            settings=ChatSettings(temperature=0.0, max_tokens=512),
                        )
                        content = (result.get("content") or "").strip()
                    if content:
                        row.verification_status = "available"
                        row.verification_message = "Real completion verified."
                    else:
                        row.verification_status = "unverified"
                        row.verification_message = (
                            "The endpoint accepted the request but returned no visible text."
                        )
                except ProviderError as exc:
                    # A definitive client-side rejection means the account cannot
                    # use this model. Timeouts, rate limits and upstream 5xx errors
                    # are inconclusive, not proof that the model is unusable.
                    if (
                        exc.status_code
                        and 400 <= exc.status_code < 500
                        and exc.status_code != 429
                    ):
                        row.verification_status = "unavailable"
                    else:
                        row.verification_status = "unverified"
                    row.verification_message = exc.message[:500]
                except Exception as exc:  # noqa: BLE001 - reported per model
                    row.verification_status = "unverified"
                    row.verification_message = (
                        f"Verification inconclusive ({exc.__class__.__name__})."
                    )
            row.last_verified_at = utcnow()

    await asyncio.gather(*(check(row) for row in rows))
    await session.flush()

    provider.last_tested_at = utcnow()
    available = sum(1 for row in rows if row.verification_status == "available")
    provider.last_test_ok = available > 0
    provider.last_test_message = (
        f"Verified {len(rows)} model(s): {available} available, "
        f"{sum(1 for row in rows if row.verification_status == 'unavailable')} unavailable, "
        f"{sum(1 for row in rows if row.verification_status == 'unverified')} inconclusive."
    )
    if available:
        provider.last_success_at = provider.last_tested_at
    return rows


async def clear_default(session: AsyncSession, except_id: Optional[object] = None) -> None:
    result = await session.execute(select(Provider).where(Provider.is_default.is_(True)))
    for provider in result.scalars().all():
        if except_id is None or provider.id != except_id:
            provider.is_default = False


async def ensure_single_default(session: AsyncSession) -> None:
    result = await session.execute(select(Provider).where(Provider.is_default.is_(True)))
    defaults = list(result.scalars().all())
    if len(defaults) > 1:
        keep = defaults[0]
        for provider in defaults[1:]:
            provider.is_default = False
        await session.flush()
        logger.info("Normalised default provider to %s", keep.name)


def utc_iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat() if value else None
