"""Base provider adapter and canonical provider/window resolution."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class QuotaWindowMetadata:
    """Metadata describing a quota window for a provider."""

    canonical_quota_type: str
    default_window_hours: float | None
    is_subscription_quota: bool


class ProviderAdapter:
    """Base adapter for interpreting provider-specific quota windows."""

    canonical_name: str = "generic"
    aliases: tuple[str, ...] = ()

    WINDOW_ALIASES: dict[str, QuotaWindowMetadata] = {
        "5h": QuotaWindowMetadata("5h_window", 5.0, True),
        "5_hour": QuotaWindowMetadata("5h_window", 5.0, True),
        "5_hours": QuotaWindowMetadata("5h_window", 5.0, True),
        "five_hour": QuotaWindowMetadata("5h_window", 5.0, True),
        "session": QuotaWindowMetadata("5h_window", 5.0, True),
        "daily": QuotaWindowMetadata("daily_window", 24.0, True),
        "1d": QuotaWindowMetadata("daily_window", 24.0, True),
        "24h": QuotaWindowMetadata("daily_window", 24.0, True),
        "weekly": QuotaWindowMetadata("weekly_window", 168.0, True),
        "7d": QuotaWindowMetadata("weekly_window", 168.0, True),
        "monthly": QuotaWindowMetadata("monthly_window", 720.0, True),
        "30d": QuotaWindowMetadata("monthly_window", 720.0, True),
        "budget": QuotaWindowMetadata("financial_budget", None, False),
        "financial_budget": QuotaWindowMetadata("financial_budget", None, False),
        "credits": QuotaWindowMetadata("api_credits", None, False),
        "api_credits": QuotaWindowMetadata("api_credits", None, False),
        "tokens": QuotaWindowMetadata("token_consumption", None, False),
        "token_limit": QuotaWindowMetadata("token_consumption", None, False),
        "requests": QuotaWindowMetadata("request_limit", None, False),
        "rpm": QuotaWindowMetadata("request_limit", None, False),
        "rpd": QuotaWindowMetadata("request_limit", 24.0, False),
    }

    def normalize_quota_type(self, raw_quota_type: str | None) -> str:
        if not raw_quota_type:
            return "default_quota"
        cleaned = raw_quota_type.strip().lower().replace("-", "_").replace(" ", "_")
        if cleaned in self.WINDOW_ALIASES:
            return self.WINDOW_ALIASES[cleaned].canonical_quota_type
        return cleaned

    def infer_data_quality(
        self,
        raw_quota_type: str | None,
        has_real_percent: bool,
        has_limit: bool,
    ) -> str:
        """Classify data quality without conflating estimates/budgets with real subscription quotas."""
        qtype = (raw_quota_type or "").lower()
        if any(k in qtype for k in ("budget", "cost", "spend", "usd", "money")):
            return "budget_limit"
        if any(k in qtype for k in ("credit", "balance")):
            return "api_credits"
        if any(k in qtype for k in ("token_est", "estimate")):
            return "token_estimate"
        if any(k in qtype for k in ("request", "rpm", "rpd")):
            return "request_limit"
        if has_real_percent or has_limit:
            return "real_quota"
        return "token_estimate"
