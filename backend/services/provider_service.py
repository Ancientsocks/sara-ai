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


async def get_provider_by_name(
    session: AsyncSession, name: str, owner_id: Optional[object] = None
) -> Optional[Provider]:
    query = select(Provider).where(Provider.name == name)
    if owner_id is not None:
        query = query.where(Provider.owner_id == owner_id)
    result = await session.execute(query.order_by(Provider.created_at))
    return result.scalars().first()


async def model_counts(session: AsyncSession, owner_id: Optional[object] = None) -> Dict[object, int]:
    query = select(ProviderModel.provider_id).join(
        Provider, Provider.id == ProviderModel.provider_id
    )
    if owner_id is not None:
        query = query.where(Provider.owner_id == owner_id)
    result = await session.execute(query)
    counts: Dict[object, int] = {}
    for (provider_id,) in result.all():
        counts[provider_id] = counts.get(provider_id, 0) + 1
    return counts


async def run_connection_test(
    provider: Provider, check_chat: bool = False
) -> Dict:
    """Truthful connectivity test: a success requires a real provider response."""

    started = time.perf_counter()
    adapter = build_adapter(build_config(provider))
    models = []
    chat_ok: Optional[bool] = None
    chat_model: Optional[str] = None
    error_payload: Optional[Dict] = None

    try:
        models = await adapter.list_models()
    except ProviderError as exc:
        error_payload = exc.as_dict()
    except Exception as exc:  # noqa: BLE001 - reported to the caller, not hidden
        logger.warning("Provider %s test failed: %s", provider.name, exc.__class__.__name__)
        error_payload = {"message": f"Connection failed ({exc.__class__.__name__})."}

    # A /models response alone is not proof of authentication: some gateways
    # (including NVIDIA) list models even with an invalid key. For any provider
    # that requires a key, verify a real completion. Try a few small models because
    # a provider may list models that are not actually available to the account.
    spec = get_spec(provider.provider_type)
    requires_key = bool(spec.requires_api_key) if spec else False
    if (check_chat or requires_key) and not error_payload and models:
        candidates = [m for m in models if "embed" not in m.model_id.lower()] or models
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
            except Exception as exc:  # noqa: BLE001
                chat_failures.append(f"{chat_model}: {exc.__class__.__name__}")
        else:
            chat_ok = False
            chat_model = None
            error_payload = {
                "message": "No discovered model completed a chat request. "
                + "; ".join(chat_failures[:3])
            }

    latency_ms = int((time.perf_counter() - started) * 1000)
    ok = error_payload is None
    if ok:
        message = f"Connected. {len(models)} model{'s' if len(models) != 1 else ''} discovered."
        if chat_ok:
            message += f" Chat verified with {chat_model}."
    else:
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


# Tokens that mark a model as something other than a text-chat model. The
# chat picker must only offer models that hold a text conversation; voice, TTS,
# image, video, embedding and safety models are excluded.
_NON_CHAT_TOKENS = (
    "embed",
    "rerank",
    "tts",
    "text-to-speech",
    "speech",
    "transcribe",
    "whisper",
    "realtime",
    "-live",
    "live-",
    "bidi",
    "image",
    "dall-e",
    "dalle",
    "nano-banana",
    "stable-diffusion",
    "flux",
    "video",
    "sora",
    "lyria",
    "music",
    "audio",
    "moderation",
    "safety",
    "guard",
    "detector",
    "computer-use",
    "robotics",
    "nvclip",
    "pii",
    "gliner",
    "decider",
    "calibration",
    "riva-",
    "nemoretriever",
)


def is_text_chat_model(model_id: str, capabilities: Optional[Dict] = None) -> bool:
    """True when a discovered model can be used for text chat."""

    lowered = (model_id or "").lower()
    if not lowered:
        return False
    if capabilities:
        if capabilities.get("live") or capabilities.get("voice"):
            return False
        if capabilities.get("embeddings") or capabilities.get("image_generation"):
            return False
    return not any(token in lowered for token in _NON_CHAT_TOKENS)


def _model_version(model_id: str) -> float:
    name = (model_id or "").lower().split("/")[-1]
    version = 0.0
    for match in re.finditer(r"(?:^|[-_.])(\d+(?:\.\d+)?)(?=$|[-_.])", name):
        try:
            value = float(match.group(1))
        except ValueError:
            continue
        if value <= 20:
            version = max(version, value)
    return version


def _model_tier(model_id: str) -> int:
    name = (model_id or "").lower()
    if any(token in name for token in ("ultra", "opus", "pro", "max", "large", "550b", "1t")):
        return 4
    if any(token in name for token in ("flash", "sonnet", "medium", "plus", "turbo")):
        return 3
    if any(token in name for token in ("lite", "mini", "nano", "small", "haiku", "lightning", "bolt")):
        return 1
    return 2


def model_quality_score(model_id: str, verification_status: Optional[str]) -> float:
    """Rank chat models so the best usable one is listed first."""

    name = (model_id or "").lower()
    score = 1000.0 if verification_status == "available" else 0.0
    score += _model_tier(name) * 10.0
    score += _model_version(name) * 5.0
    if "preview" in name:
        score -= 2.0
    if "customtools" in name:
        score -= 20.0
    if "reasoning" in name:
        score += 1.0
    return score


async def registry_models(session: AsyncSession, owner_id: Optional[object] = None) -> List[Dict]:
    query = (
        select(ProviderModel, Provider)
        .join(Provider, Provider.id == ProviderModel.provider_id)
        .where(
            ProviderModel.is_enabled.is_(True),
            Provider.is_enabled.is_(True),
            # A model that failed a real completion is never offered for chat
            # unless it is verified successfully again.
            ProviderModel.verification_status != "unavailable",
        )
    )
    if owner_id is not None:
        query = query.where(Provider.owner_id == owner_id)
    result = await session.execute(query.order_by(Provider.name, ProviderModel.model_id))
    rows: List[Tuple[float, Dict]] = []
    for model, provider in result.all():
        if not is_text_chat_model(model.model_id, model.capabilities or {}):
            continue
        status = model.verification_status or "unverified"
        rows.append(
            (
                model_quality_score(model.model_id, status),
                {
                    "id": model.model_id,
                    "provider": provider.name,
                    "provider_type": provider.provider_type,
                    "display_name": model.display_name or model.model_id,
                    "context_length": model.context_length,
                    "max_output_tokens": model.max_output_tokens,
                    "capabilities": model.capabilities or {},
                    "verification_status": status,
                    "last_verified_at": model.last_verified_at,
                    "discovered_at": model.discovered_at,
                },
            )
        )
    rows.sort(key=lambda item: (-item[0], item[1]["provider"], item[1]["id"]))
    models: List[Dict] = []
    for index, (_score, entry) in enumerate(rows):
        entry["is_recommended"] = index == 0
        models.append(entry)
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


async def clear_default(
    session: AsyncSession, except_id: Optional[object] = None, owner_id: Optional[object] = None
) -> None:
    query = select(Provider).where(Provider.is_default.is_(True))
    if owner_id is not None:
        query = query.where(Provider.owner_id == owner_id)
    result = await session.execute(query)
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
