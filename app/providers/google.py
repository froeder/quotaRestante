"""Google / Gemini provider adapter."""

from app.providers.base import ProviderAdapter, QuotaWindowMetadata


class GoogleAdapter(ProviderAdapter):
    canonical_name = "google"
    aliases = ("google", "gemini", "gemini-cli", "antigravity", "google_ai")

    WINDOW_ALIASES = {
        **ProviderAdapter.WINDOW_ALIASES,
        "flash_daily": QuotaWindowMetadata("flash_daily_window", 24.0, True),
        "pro_daily": QuotaWindowMetadata("pro_daily_window", 24.0, True),
        "5h_quota": QuotaWindowMetadata("5h_window", 5.0, True),
    }
