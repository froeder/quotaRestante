"""OpenAI / ChatGPT / Codex provider adapter."""

from app.providers.base import ProviderAdapter, QuotaWindowMetadata


class OpenAIAdapter(ProviderAdapter):
    canonical_name = "openai"
    aliases = ("openai", "chatgpt", "codex", "chatgpt_plus", "chatgpt_pro")

    WINDOW_ALIASES = {
        **ProviderAdapter.WINDOW_ALIASES,
        "codex_5h": QuotaWindowMetadata("5h_window", 5.0, True),
        "codex_weekly": QuotaWindowMetadata("weekly_window", 168.0, True),
        "primary": QuotaWindowMetadata("5h_window", 5.0, True),
        "secondary": QuotaWindowMetadata("weekly_window", 168.0, True),
    }
