"""GitHub Copilot provider adapter."""

from app.providers.base import ProviderAdapter, QuotaWindowMetadata


class CopilotAdapter(ProviderAdapter):
    canonical_name = "copilot"
    aliases = ("copilot", "github", "github-copilot", "github_copilot")

    WINDOW_ALIASES = {
        **ProviderAdapter.WINDOW_ALIASES,
        "premium_requests": QuotaWindowMetadata("monthly_premium_requests", 720.0, True),
        "chat_monthly": QuotaWindowMetadata("monthly_window", 720.0, True),
    }
