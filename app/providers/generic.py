"""Generic provider adapter and registry."""

from __future__ import annotations

from app.providers.anthropic import AnthropicAdapter
from app.providers.base import ProviderAdapter
from app.providers.copilot import CopilotAdapter
from app.providers.google import GoogleAdapter
from app.providers.openai import OpenAIAdapter


class GenericAdapter(ProviderAdapter):
    canonical_name = "generic"
    aliases = ("generic", "unknown")


_ADAPTERS: list[ProviderAdapter] = [
    AnthropicAdapter(),
    OpenAIAdapter(),
    GoogleAdapter(),
    CopilotAdapter(),
]


def get_provider_adapter(raw_provider: str | None) -> ProviderAdapter:
    """Resolve a raw provider name or model prefix to its adapter."""
    if not raw_provider:
        return GenericAdapter()
    lowered = raw_provider.strip().lower()
    for adapter in _ADAPTERS:
        if lowered == adapter.canonical_name or any(alias in lowered for alias in adapter.aliases):
            return adapter
    return GenericAdapter()
