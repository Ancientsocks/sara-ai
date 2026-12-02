"""Google Gemini adapter (Generative Language API)."""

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


class GoogleProvider(BaseProvider):
    provider_type = "google"
    api_format = "gemini"
    supports_model_discovery = True
    supports_streaming = True
    supports_vision = True
    supports_tools = True
    requires_api_key = True

    async def list_models(self) -> List[ModelDescriptor]:
        params = {"key": self.config.api_key or ""}
        async with self._client() as client:
            try:
                response = await client.get(f"{self._base()}/models", params=params)
            except httpx.HTTPError as exc:
                raise ProviderError(f"Could not reach Google: {exc.__class__.__name__}") from exc
        if response.status_code >= 400:
            raise self._error_from_response(response)
        try:
            payload = response.json()
        except ValueError as exc:
            raise ProviderError("Google returned a non-JSON model list.") from exc

        models: List[ModelDescriptor] = []
        for row in payload.get("models", []) or []:
            raw_name = str(row.get("name") or "")
            if not raw_name:
                continue
            methods = row.get("supportedGenerationMethods") or []
            if methods and "generateContent" not in methods:
                continue
            model_id = raw_name.split("/")[-1]
            models.append(
                ModelDescriptor(
                    model_id=model_id,
                    display_name=str(row.get("displayName") or model_id),
                    context_length=row.get("inputTokenLimit"),
                    max_output_tokens=row.get("outputTokenLimit"),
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
        contents = []
        for message in self._clean_messages(messages):
            role = "model" if message["role"] == "assistant" else "user"
            contents.append({"role": role, "parts": [{"text": message["content"]}]})

        generation_config: Dict[str, Any] = {}
        if settings.temperature is not None:
            generation_config["temperature"] = settings.temperature
        if settings.max_tokens:
            generation_config["maxOutputTokens"] = settings.max_tokens

        body: Dict[str, Any] = {"contents": contents}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        if generation_config:
            body["generationConfig"] = generation_config

        params = {"alt": "sse", "key": self.config.api_key or ""}
        url = f"{self._base()}/models/{model}:streamGenerateContent"

        async with self._client() as client:
            try:
                async with client.stream("POST", url, params=params, json=body) as response:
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
                            chunk = json.loads(data)
                        except ValueError:
                            continue
                        if chunk.get("error"):
                            raise ProviderError(str((chunk.get("error") or {}).get("message")))
                        for candidate in chunk.get("candidates") or []:
                            for part in (candidate.get("content") or {}).get("parts") or []:
                                text = part.get("text")
                                if text:
                                    yield {"type": "delta", "text": text}
                            if candidate.get("finishReason"):
                                yield {
                                    "type": "finish",
                                    "reason": str(candidate["finishReason"]).lower(),
                                }
                        usage = chunk.get("usageMetadata")
                        if isinstance(usage, dict):
                            yield {
                                "type": "usage",
                                "usage": {
                                    "prompt_tokens": usage.get("promptTokenCount"),
                                    "completion_tokens": usage.get("candidatesTokenCount"),
                                    "total_tokens": usage.get("totalTokenCount"),
                                },
                            }
            except httpx.HTTPError as exc:
                raise ProviderError(f"Google request failed: {exc.__class__.__name__}") from exc
