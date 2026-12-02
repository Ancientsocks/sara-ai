"""Registry mapping provider types to adapters and catalog metadata."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional, Type

from providers.anthropic import AnthropicProvider
from providers.base import BaseProvider, ProviderConfig
from providers.google import GoogleProvider
from providers.ollama import OllamaProvider
from providers.openai_compatible import OpenAICompatibleProvider


@dataclass(frozen=True)
class ProviderSpec:
    type: str
    display_name: str
    adapter: Type[BaseProvider]
    default_base_url: Optional[str]
    requires_api_key: bool
    api_format: str
    default_category: str
    supports_model_discovery: bool = True
    supports_streaming: bool = True
    supports_vision: bool = False
    supports_tools: bool = False
    supports_custom_paths: bool = False


PROVIDER_SPECS: Dict[str, ProviderSpec] = {
    spec.type: spec
    for spec in [
        ProviderSpec(
            type="ollama",
            display_name="Ollama (local)",
            adapter=OllamaProvider,
            default_base_url="http://localhost:11434",
            requires_api_key=False,
            api_format="ollama",
            default_category="local",
            supports_vision=True,
        ),
        ProviderSpec(
            type="openai",
            display_name="OpenAI",
            adapter=OpenAICompatibleProvider,
            default_base_url="https://api.openai.com/v1",
            requires_api_key=True,
            api_format="openai",
            default_category="external",
            supports_vision=True,
            supports_tools=True,
        ),
        ProviderSpec(
            type="nvidia",
            display_name="NVIDIA NIM",
            adapter=OpenAICompatibleProvider,
            default_base_url="https://integrate.api.nvidia.com/v1",
            requires_api_key=True,
            api_format="openai",
            default_category="external",
            supports_vision=True,
            supports_tools=True,
        ),
        ProviderSpec(
            type="openrouter",
            display_name="OpenRouter",
            adapter=OpenAICompatibleProvider,
            default_base_url="https://openrouter.ai/api/v1",
            requires_api_key=True,
            api_format="openai",
            default_category="external",
            supports_vision=True,
            supports_tools=True,
        ),
        ProviderSpec(
            type="groq",
            display_name="Groq",
            adapter=OpenAICompatibleProvider,
            default_base_url="https://api.groq.com/openai/v1",
            requires_api_key=True,
            api_format="openai",
            default_category="external",
            supports_vision=True,
            supports_tools=True,
        ),
        ProviderSpec(
            type="together",
            display_name="Together AI",
            adapter=OpenAICompatibleProvider,
            default_base_url="https://api.together.xyz/v1",
            requires_api_key=True,
            api_format="openai",
            default_category="external",
            supports_vision=True,
            supports_tools=True,
        ),
        ProviderSpec(
            type="cerebras",
            display_name="Cerebras",
            adapter=OpenAICompatibleProvider,
            default_base_url="https://api.cerebras.ai/v1",
            requires_api_key=True,
            api_format="openai",
            default_category="external",
            supports_tools=True,
        ),
        ProviderSpec(
            type="deepseek",
            display_name="DeepSeek",
            adapter=OpenAICompatibleProvider,
            default_base_url="https://api.deepseek.com/v1",
            requires_api_key=True,
            api_format="openai",
            default_category="external",
            supports_tools=True,
        ),
        ProviderSpec(
            type="mistral",
            display_name="Mistral AI",
            adapter=OpenAICompatibleProvider,
            default_base_url="https://api.mistral.ai/v1",
            requires_api_key=True,
            api_format="openai",
            default_category="external",
            supports_vision=True,
            supports_tools=True,
        ),
        ProviderSpec(
            type="anthropic",
            display_name="Anthropic",
            adapter=AnthropicProvider,
            default_base_url="https://api.anthropic.com/v1",
            requires_api_key=True,
            api_format="anthropic",
            default_category="external",
            supports_vision=True,
            supports_tools=True,
        ),
        ProviderSpec(
            type="google",
            display_name="Google Gemini",
            adapter=GoogleProvider,
            default_base_url="https://generativelanguage.googleapis.com/v1beta",
            requires_api_key=True,
            api_format="gemini",
            default_category="external",
            supports_vision=True,
            supports_tools=True,
        ),
        ProviderSpec(
            type="custom",
            display_name="Custom OpenAI-compatible",
            adapter=OpenAICompatibleProvider,
            default_base_url=None,
            requires_api_key=False,
            api_format="openai",
            default_category="auto",
            supports_vision=True,
            supports_tools=True,
            supports_custom_paths=True,
        ),
    ]
}


def get_spec(provider_type: str) -> Optional[ProviderSpec]:
    return PROVIDER_SPECS.get(provider_type)


def build_adapter(config: ProviderConfig) -> BaseProvider:
    spec = get_spec(config.provider_type)
    adapter_cls = spec.adapter if spec else OpenAICompatibleProvider
    return adapter_cls(config)


def catalog_payload() -> list[dict]:
    rows = []
    for spec in PROVIDER_SPECS.values():
        rows.append(
            {
                "type": spec.type,
                "display_name": spec.display_name,
                "default_base_url": spec.default_base_url,
                "requires_api_key": spec.requires_api_key,
                "supports_model_discovery": spec.supports_model_discovery,
                "supports_streaming": spec.supports_streaming,
                "supports_vision": spec.supports_vision,
                "supports_tools": spec.supports_tools,
                "api_format": spec.api_format,
                "default_category": spec.default_category,
                "supports_custom_paths": spec.supports_custom_paths,
            }
        )
    return rows
