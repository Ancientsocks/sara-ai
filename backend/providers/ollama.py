"""Ollama adapter.

Ollama streams newline-delimited JSON (not SSE) and reports token counts as
``prompt_eval_count`` / ``eval_count``.
"""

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


class OllamaProvider(BaseProvider):
    provider_type = "ollama"
    api_format = "ollama"
    supports_model_discovery = True
    supports_streaming = True
    supports_vision = True
    supports_tools = False
    requires_api_key = False
    default_category = "local"

    async def list_models(self) -> List[ModelDescriptor]:
        async with self._client() as client:
            try:
                response = await client.get(f"{self._base()}/api/tags", headers=self._auth_headers())
            except httpx.HTTPError as exc:
                raise ProviderError(
                    f"Could not reach Ollama at {self._base()} ({exc.__class__.__name__})."
                ) from exc
        if response.status_code >= 400:
            raise self._error_from_response(response)
        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderError("Ollama returned a non-JSON response.") from exc

        models: List[ModelDescriptor] = []
        for row in payload.get("models", []) or []:
            model_id = str(row.get("name") or row.get("model") or "")
            if not model_id:
                continue
            details = row.get("details") or {}
            capabilities: Dict[str, Any] = {"source": "discovery"}
            families = details.get("families") or []
            if any("clip" in str(family) for family in families) or "vision" in str(
                details.get("family", "")
            ):
                capabilities["vision"] = True
            models.append(
                ModelDescriptor(
                    model_id=model_id,
                    display_name=model_id,
                    context_length=None,
                    max_output_tokens=None,
                    capabilities=capabilities,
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
        options: Dict[str, Any] = {}
        if settings.temperature is not None:
            options["temperature"] = settings.temperature
        if settings.max_tokens:
            options["num_predict"] = settings.max_tokens

        body: Dict[str, Any] = {
            "model": model,
            "messages": ([{"role": "system", "content": system}] if system else [])
            + self._clean_messages(messages),
            "stream": True,
        }
        if options:
            body["options"] = options

        async with self._client() as client:
            try:
                async with client.stream(
                    "POST", f"{self._base()}/api/chat", json=body, headers=self._auth_headers()
                ) as response:
                    if response.status_code >= 400:
                        await response.aread()
                        raise self._error_from_response(response)
                    async for line in response.aiter_lines():
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            chunk = json.loads(line)
                        except ValueError:
                            continue
                        if chunk.get("error"):
                            raise ProviderError(str(chunk["error"]))
                        message = chunk.get("message") or {}
                        text = message.get("content")
                        if text:
                            yield {"type": "delta", "text": text}
                        if chunk.get("done"):
                            prompt_tokens = chunk.get("prompt_eval_count")
                            completion_tokens = chunk.get("eval_count")
                            usage = {
                                "prompt_tokens": prompt_tokens,
                                "completion_tokens": completion_tokens,
                                "total_tokens": (prompt_tokens or 0) + (completion_tokens or 0)
                                if prompt_tokens is not None or completion_tokens is not None
                                else None,
                            }
                            yield {"type": "usage", "usage": usage}
                            yield {
                                "type": "finish",
                                "reason": chunk.get("done_reason") or "stop",
                            }
            except httpx.HTTPError as exc:
                raise ProviderError(f"Ollama request failed: {exc.__class__.__name__}") from exc
