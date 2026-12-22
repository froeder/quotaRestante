"""Base collector types and normalized DTOs."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class NormalizedQuota:
    """Normalized quota snapshot ready for persistence."""

    provider_name: str
    account_identifier: str
    account_name: str
    quota_type: str
    used_percent: float | None
    remaining_percent: float | None
    used_amount: float | None
    limit_amount: float | None
    reset_at: datetime | None
    captured_at: datetime
    data_source: str
    data_quality: str  # real_quota | budget_limit | api_credits | token_estimate | request_limit | unknown


@dataclass
class NormalizedUsageEvent:
    """Normalized usage event ready for persistence."""

    provider_name: str
    account_identifier: str
    account_name: str
    model: str | None
    tokens: int
    cost_usd: float | None
    timestamp: datetime
    request_status: str
    external_event_id: str | None = None


@dataclass
class EndpointFetchResult:
    """Outcome of querying a single OmniRoute endpoint."""

    endpoint: str
    status: str  # success | unauthorized | not_found | error
    http_status: int | None
    execution_time: float
    payload: dict | list | None = None
    error_message: str | None = None


@dataclass
class CollectionBatchResult:
    """Aggregated result of a collection cycle."""

    quotas: list[NormalizedQuota] = field(default_factory=list)
    usage_events: list[NormalizedUsageEvent] = field(default_factory=list)
    endpoint_results: list[EndpointFetchResult] = field(default_factory=list)
