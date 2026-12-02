"""Anthropic adapter (Messages API + SSE events)."""

from __future__ import annotations

import json
from typing import Any, AsyncIterator, Dict, List, Optional

import httpx

from providers.base import (
    BaseProvider,
    ChatSettings,
    ModelDescriptor,
    ProviderError,
)


class AnthropicProvider(BaseProvider):
    provider_type = "anthropic"
    api_format = "anthropic"
    supports_model_discovery = True
    supports_streaming = True
    supports_vision = True
    supports_tools = True
    requires_api_key = True

    def _headers(self) -> Dict[str, str]:
        key = self.config.api_key or ""
        headers = {
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        headers.update({k: v for k, v in (self.config.headers or {}).items() if v})
        return headers

    async def list_models(self) -> List[ModelDescriptor]:
        async with self._client() as client:
            try:
                response = await client.get(f"{self._base()}/models", headers=self._headers())
            except httpx.HTTPError as exc:
                raise ProviderError(f"Could not reach Anthropic: {exc.__class__.__name__}") from exc
        if response.status_code >= 400:
            raise self._error_from_response(response)
        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderError("Anthropic returned a non-JSON model list.") from exc

        models: List[ModelDescriptor] = []
        for row in payload.get("data", []) or []:
            model_id = str(row.get("id") or "")
            if not model_id:
                continue
            models.append(
                ModelDescriptor(
                    model_id=model_id,
                    display_name=str(row.get("display_name") or model_id),
                    capabilities={"source": "discovery", "vision": True, "tools": True},
                    raw=row,
                )
            )
        return sorted(models, key=lambda item: item.model_id)

    async def stream_chat(
        self,
        model: str,
        messages: List[Dict[str, str]],
        system: Optional[str] = None,
        settings: Optional[ChatSettings] = None,
    ) -> AsyncIterator[Dict[str, Any]]:
        settings = settings or ChatSettings()
        body: Dict[str, Any] = {
            "model": model,
            "max_tokens": settings.max_tokens or 2048,
            "messages": self._clean_messages(messages),
            "stream": True,
        }
        if system:
            body["system"] = system
        if settings.temperature is not None:
            body["temperature"] = settings.temperature

        usage: Dict[str, Any] = {}
        async with self._client() as client:
            try:
                async with client.stream(
                    "POST", f"{self._base()}/messages", json=body, headers=self._headers()
                ) as response:
                    if response.status_code >= 400:
                        await response.aread()
                        raise self._error_from_response(response)
                    async for line in response.aiter_lines():
                        line = line.strip()
                        if not line or not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if not data or data == "[DONE]":
                            continue
                        try:
                            event = json.loads(data)
                        except ValueError:
                            continue
                        event_type = event.get("type")
                        if event_type == "content_block_delta":
                            text = (event.get("delta") or {}).get("text")
                            if text:
                                yield {"type": "delta", "text": text}
                        elif event_type == "message_start":
                            start_usage = (event.get("message") or {}).get("usage") or {}
                            if start_usage.get("input_tokens") is not None:
                                usage["prompt_tokens"] = start_usage["input_tokens"]
                        elif event_type == "message_delta":
                            delta = event.get("delta") or {}
                            event_usage = event.get("usage") or {}
                            if event_usage.get("output_tokens") is not None:
                                usage["completion_tokens"] = event_usage["output_tokens"]
                            if usage.get("prompt_tokens") is not None or usage.get(
                                "completion_tokens"
                            ) is not None:
                                usage["total_tokens"] = (usage.get("prompt_tokens") or 0) + (
                                    usage.get("completion_tokens") or 0
                                )
                            if delta.get("stop_reason"):
                                if usage:
                                    yield {"type": "usage", "usage": dict(usage)}
                                yield {"type": "finish", "reason": delta["stop_reason"]}
                        elif event_type == "error":
                            raise ProviderError(str((event.get("error") or {}).get("message") or "Anthropic error"))
            except httpx.HTTPError as exc:
                raise ProviderError(f"Anthropic request failed: {exc.__class__.__name__}") from exc
