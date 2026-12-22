"""Anthropic / Claude provider adapter."""

from app.providers.base import ProviderAdapter, QuotaWindowMetadata


class AnthropicAdapter(ProviderAdapter):
    canonical_name = "anthropic"
    aliases = ("anthropic", "claude", "claude-code", "claude_pro", "claude_max")

    WINDOW_ALIASES = {
        **ProviderAdapter.WINDOW_ALIASES,
        "sonnet_weekly": QuotaWindowMetadata("sonnet_weekly_window", 168.0, True),
        "opus_weekly": QuotaWindowMetadata("opus_weekly_window", 168.0, True),
        "5h_session": QuotaWindowMetadata("5h_window", 5.0, True),
    }
