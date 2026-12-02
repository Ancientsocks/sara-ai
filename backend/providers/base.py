"""Provider adapter interface.

Every adapter exposes the same two capabilities so the chat pipeline does not
need to know which vendor is behind a connection:

* ``list_models``  — truthful discovery against the provider endpoint.
* ``stream_chat``  — an async iterator of ``delta`` / ``usage`` / ``finish`` events.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Dict, List, Optional

import httpx


class ProviderError(Exception):
    """A provider-facing failure with a safe, user-visible message."""

    def __init__(
        self,
        message: str,
        status_code: Optional[int] = None,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.details = details or {}

    def as_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"message": self.message}
        if self.status_code is not None:
            payload["status_code"] = self.status_code
        payload.update(self.details)
        return payload


@dataclass
class ProviderConfig:
    name: str
    provider_type: str
    base_url: str
    api_key: Optional[str] = None
    timeout_seconds: int = 60
    connect_timeout_seconds: int = 15
    max_retries: int = 3
    verify_tls: bool = True
    auth_method: str = "bearer"
    api_key_header: Optional[str] = None
    models_path: Optional[str] = None
    headers: Dict[str, str] = field(default_factory=dict)
    category: str = "external"


@dataclass
class ModelDescriptor:
    model_id: str
    display_name: str
    context_length: Optional[int] = None
    max_output_tokens: Optional[int] = None
    capabilities: Dict[str, Any] = field(default_factory=dict)
    raw: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ChatSettings:
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None


class BaseProvider:
    provider_type = "custom"
    api_format = "openai"
    supports_model_discovery = True
    supports_streaming = True
    supports_vision = False
    supports_tools = False
    requires_api_key = False
    default_category = "external"

    def __init__(self, config: ProviderConfig) -> None:
        self.config = config

    # -- HTTP plumbing ---------------------------------------------------------------

    def _timeout(self) -> httpx.Timeout:
        return httpx.Timeout(
            self.config.timeout_seconds,
            connect=self.config.connect_timeout_seconds,
        )

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=self._timeout(),
            verify=self.config.verify_tls,
            follow_redirects=True,
            headers={"User-Agent": "SARA-AI/1.0"},
        )

    def _base(self) -> str:
        return (self.config.base_url or "").rstrip("/")

    def _auth_headers(self) -> Dict[str, str]:
        headers: Dict[str, str] = {}
        key = self.config.api_key
        if key:
            if self.config.auth_method == "header":
                headers[self.config.api_key_header or "x-api-key"] = key
            elif self.config.auth_method != "none":
                headers["Authorization"] = f"Bearer {key}"
        headers.update({k: v for k, v in (self.config.headers or {}).items() if v})
        return headers

    @staticmethod
    def _error_from_response(response: httpx.Response) -> ProviderError:
        detail = ""
        try:
            body = response.json()
            if isinstance(body, dict):
                detail = str(
                    body.get("error", {}).get("message")
                    if isinstance(body.get("error"), dict)
                    else body.get("error") or body.get("message") or body.get("detail") or ""
                )
        except Exception:
            detail = (response.text or "")[:300]
        message = f"Provider returned HTTP {response.status_code}"
        if detail:
            message = f"{message}: {detail}"
        return ProviderError(message, status_code=response.status_code)

    # -- Capabilities ----------------------------------------------------------------

    async def list_models(self) -> List[ModelDescriptor]:
        raise ProviderError(f"Model discovery is not supported for {self.provider_type}.")
        # pragma: no cover - keeps type checkers happy about async generators
        yield  # type: ignore[unreachable]

    async def stream_chat(
        self,
        model: str,
        messages: List[Dict[str, str]],
        system: Optional[str] = None,
        settings: Optional[ChatSettings] = None,
    ) -> AsyncIterator[Dict[str, Any]]:
        raise ProviderError(f"Chat is not supported for {self.provider_type}.")
        # pragma: no cover
        yield {}  # type: ignore[unreachable]

    async def chat(
        self,
        model: str,
        messages: List[Dict[str, str]],
        system: Optional[str] = None,
        settings: Optional[ChatSettings] = None,
    ) -> Dict[str, Any]:
        """Collect a full response. Adapters may override for efficiency."""

        chunks: List[str] = []
        usage: Dict[str, Any] = {}
        finish_reason: Optional[str] = None
        async for event in self.stream_chat(model, messages, system, settings):
            if event.get("type") == "delta":
                chunks.append(event.get("text") or "")
            elif event.get("type") == "usage":
                usage = event.get("usage") or {}
            elif event.get("type") == "finish":
                finish_reason = event.get("reason")
        return {
            "content": "".join(chunks),
            "usage": usage,
            "finish_reason": finish_reason,
        }

    # -- Utilities -------------------------------------------------------------------

    @staticmethod
    def _clean_messages(messages: List[Dict[str, str]]) -> List[Dict[str, str]]:
        return [
            {"role": m["role"], "content": m["content"]}
            for m in messages
            if m.get("content", "").strip()
        ][-40:]
