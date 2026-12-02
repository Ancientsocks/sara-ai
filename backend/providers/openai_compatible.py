"""OpenAI-compatible chat completions adapter.

Most hosted providers (and the ``custom`` connection type) expose the same
``/models`` and ``/chat/completions`` surface, so one adapter covers them.
Vendor presets only change the base URL and default headers.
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


class OpenAICompatibleProvider(BaseProvider):
    provider_type = "openai_compatible"
    api_format = "openai"
    supports_model_discovery = True
    supports_streaming = True
    supports_vision = True
    supports_tools = True
    requires_api_key = True

    @property
    def _models_url(self) -> str:
        if self.config.models_path:
            path = self.config.models_path
            return path if path.startswith("http") else f"{self._base()}/{path.lstrip('/')}"
        return f"{self._base()}/models"

    @property
    def _chat_url(self) -> str:
        return f"{self._base()}/chat/completions"

    def _preset_headers(self) -> Dict[str, str]:
        headers: Dict[str, str] = {}
        # OpenRouter asks for attribution headers but treats them as optional.
        if self.config.provider_type == "openrouter":
            headers["HTTP-Referer"] = "https://sara.local"
            headers["X-Title"] = "SARA AI"
        return headers

    async def list_models(self) -> List[ModelDescriptor]:
        headers = {**self._auth_headers(), **self._preset_headers()}
        async with self._client() as client:
            try:
                response = await client.get(self._models_url, headers=headers)
            except httpx.HTTPError as exc:
                raise ProviderError(f"Could not reach the provider: {exc.__class__.__name__}") from exc
        if response.status_code >= 400:
            raise self._error_from_response(response)
        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderError("The provider returned a non-JSON model list.") from exc

        rows = payload.get("data") if isinstance(payload, dict) else payload
        if not isinstance(rows, list):
            raise ProviderError("The provider returned an unexpected model list shape.")

        models: List[ModelDescriptor] = []
        for row in rows:
            if isinstance(row, str):
                model_id = row
                raw: Dict[str, Any] = {"id": row}
            elif isinstance(row, dict):
                raw = row
                model_id = str(row.get("id") or row.get("name") or "")
            else:
                continue
            if not model_id:
                continue
            context_length = (
                row.get("context_length")
                or row.get("context_window")
                or (row.get("top_provider") or {}).get("context_length")
                if isinstance(row, dict)
                else None
            )
            max_output = row.get("max_output_tokens") if isinstance(row, dict) else None
            capabilities: Dict[str, Any] = {"source": "discovery"}
            modalities = row.get("architecture", {}).get("input_modalities") if isinstance(row, dict) else None
            if modalities:
                capabilities["vision"] = "image" in modalities
            if isinstance(row, dict) and row.get("supports_vision") is True:
                capabilities["vision"] = True
            models.append(
                ModelDescriptor(
                    model_id=model_id,
                    display_name=str(
                        (row.get("name") if isinstance(row, dict) else None)
                        or (row.get("display_name") if isinstance(row, dict) else None)
                        or model_id
                    ),
                    context_length=int(context_length) if isinstance(context_length, (int, float)) else None,
                    max_output_tokens=int(max_output) if isinstance(max_output, (int, float)) else None,
                    capabilities=capabilities,
                    raw=raw if isinstance(raw, dict) else {"id": model_id},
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
            "messages": ([{"role": "system", "content": system}] if system else [])
            + self._clean_messages(messages),
            "stream": True,
        }
        if settings.temperature is not None:
            body["temperature"] = settings.temperature
        if settings.max_tokens:
            body["max_tokens"] = settings.max_tokens

        headers = {
            "Content-Type": "application/json",
            **self._auth_headers(),
            **self._preset_headers(),
        }

        async with self._client() as client:
            try:
                async with client.stream("POST", self._chat_url, json=body, headers=headers) as response:
                    if response.status_code >= 400:
                        await response.aread()
                        raise self._error_from_response(response)

                    async for line in response.aiter_lines():
                        line = line.strip()
                        if not line or line.startswith(":"):
                            continue
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            break
                        try:
                            chunk = json.loads(data)
                        except ValueError:
                            continue
                        if isinstance(chunk.get("error"), dict):
                            raise ProviderError(
                                str(chunk["error"].get("message") or "Provider error"),
                                details={"error": chunk["error"]},
                            )
                        choices = chunk.get("choices") or []
                        for choice in choices:
                            delta = choice.get("delta") or {}
                            text = delta.get("content")
                            if text:
                                yield {"type": "delta", "text": text}
                            if choice.get("finish_reason"):
                                yield {"type": "finish", "reason": choice["finish_reason"]}
                        usage = chunk.get("usage")
                        if isinstance(usage, dict):
                            yield {
                                "type": "usage",
                                "usage": {
                                    "prompt_tokens": usage.get("prompt_tokens"),
                                    "completion_tokens": usage.get("completion_tokens"),
                                    "total_tokens": usage.get("total_tokens"),
                                },
                            }
            except httpx.HTTPError as exc:
                raise ProviderError(f"Provider request failed: {exc.__class__.__name__}") from exc
