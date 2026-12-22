"""Normalizer for OmniRoute API payloads into provider/account/window entities."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.collectors.base import NormalizedQuota, NormalizedUsageEvent
from app.providers.generic import get_provider_adapter


def _parse_datetime(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        # Support epoch seconds or milliseconds
        ts = float(value)
        if ts > 1e12:
            ts /= 1000.0
        return datetime.fromtimestamp(ts, tz=timezone.utc)
    if isinstance(value, str):
        raw = value.strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(raw)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def _to_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _clamp_percent(val: float | None) -> float | None:
    if val is None:
        return None
    return round(max(0.0, min(100.0, val)), 4)


def _extract_provider_name(item: dict[str, Any]) -> str:
    for key in ("provider", "providerName", "provider_name", "service", "vendor"):
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            return get_provider_adapter(val).canonical_name
    model = item.get("model")
    if isinstance(model, str) and "/" in model:
        return get_provider_adapter(model.split("/", 1)[0]).canonical_name
    return "generic"


def _extract_account(item: dict[str, Any], provider_name: str) -> tuple[str, str]:
    ident = None
    for key in ("accountId", "account_id", "connectionId", "connection_id", "keyId", "apiKeyId", "id", "email"):
        val = item.get(key)
        if val is not None and str(val).strip():
            ident = str(val).strip()
            break
    if not ident:
        ident = f"{provider_name}-default"

    name = None
    for key in (
        "accountName",
        "account_name",
        "connectionName",
        "displayName",
        "display_name",
        "alias",
        "name",
        "label",
        "email",
        "username",
    ):
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            name = val.strip()
            break
    return ident, (name or ident)


def _build_quota_item(
    item: dict[str, Any],
    provider_name: str,
    account_id: str,
    account_name: str,
    raw_quota_type: str | None,
    captured_at: datetime,
    data_source: str,
    explicit_quality: str | None = None,
) -> NormalizedQuota:
    adapter = get_provider_adapter(provider_name)
    quota_type = adapter.normalize_quota_type(raw_quota_type)

    used_amount = _to_float(
        next(
            (
                item.get(k)
                for k in (
                    "used",
                    "used_amount",
                    "usedAmount",
                    "consumed",
                    "currentUsage",
                    "usedTokens",
                    "tokensUsed",
                    "totalTokens",
                    "requestsUsed",
                    "spent",
                )
                if item.get(k) is not None
            ),
            None,
        )
    )
    limit_amount = _to_float(
        next(
            (
                item.get(k)
                for k in (
                    "limit",
                    "limit_amount",
                    "limitAmount",
                    "max",
                    "quotaLimit",
                    "tokenLimit",
                    "maxTokens",
                    "requestsLimit",
                    "budget",
                    "monthlyLimit",
                    "dailyLimit",
                )
                if item.get(k) is not None
            ),
            None,
        )
    )
    remaining_amount = _to_float(
        next(
            (
                item.get(k)
                for k in ("remaining", "remainingAmount", "remaining_amount", "remainingTokens", "tokensRemaining")
                if item.get(k) is not None
            ),
            None,
        )
    )

    if used_amount is None and limit_amount is not None and remaining_amount is not None:
        used_amount = max(0.0, limit_amount - remaining_amount)

    used_pct = _to_float(
        next(
            (
                item.get(k)
                for k in ("usedPercent", "used_percent", "percentUsed", "usedPercentage", "percentage", "utilization")
                if item.get(k) is not None
            ),
            None,
        )
    )
    rem_pct = _to_float(
        next(
            (
                item.get(k)
                for k in ("remainingPercent", "remaining_percent", "percentRemaining", "remainingPercentage")
                if item.get(k) is not None
            ),
            None,
        )
    )

    # Handle utilization expressed as 0..1 ratio when <= 1.0 and no percent symbol
    if used_pct is not None and 0.0 < used_pct <= 1.0 and "utilization" in item and used_pct == item.get("utilization"):
        used_pct = used_pct * 100.0

    has_real_percent = used_pct is not None or rem_pct is not None
    if used_pct is None and rem_pct is not None:
        used_pct = 100.0 - rem_pct
    if rem_pct is None and used_pct is not None:
        rem_pct = 100.0 - used_pct

    if used_pct is None and used_amount is not None and limit_amount and limit_amount > 0:
        used_pct = (used_amount / limit_amount) * 100.0
        rem_pct = 100.0 - used_pct

    reset_at = None
    for key in ("resetAt", "reset_at", "resetsAt", "resets_at", "nextResetAt", "resetTime", "windowEnd", "expiresAt"):
        reset_at = _parse_datetime(item.get(key))
        if reset_at is not None:
            break

    data_quality = explicit_quality or adapter.infer_data_quality(
        raw_quota_type,
        has_real_percent=has_real_percent,
        has_limit=limit_amount is not None and limit_amount > 0,
    )

    return NormalizedQuota(
        provider_name=provider_name,
        account_identifier=account_id,
        account_name=account_name,
        quota_type=quota_type,
        used_percent=_clamp_percent(used_pct),
        remaining_percent=_clamp_percent(rem_pct),
        used_amount=used_amount,
        limit_amount=limit_amount,
        reset_at=reset_at,
        captured_at=captured_at,
        data_source=data_source,
        data_quality=data_quality,
    )


def normalize_quota_payload(
    payload: Any,
    data_source: str,
    captured_at: datetime | None = None,
) -> list[NormalizedQuota]:
    """Normalize /api/usage/quota or /api/providers payloads into distinct account/window snapshots."""
    now = captured_at or datetime.now(timezone.utc)
    results: list[NormalizedQuota] = []

    if payload is None:
        return results

    items: list[dict[str, Any]] = []
    if isinstance(payload, list):
        items = [x for x in payload if isinstance(x, dict)]
    elif isinstance(payload, dict):
        for list_key in ("quotas", "accounts", "connections", "providers", "data", "items"):
            candidate = payload.get(list_key)
            if isinstance(candidate, list):
                items.extend(x for x in candidate if isinstance(x, dict))
            elif isinstance(candidate, dict):
                for k, v in candidate.items():
                    if isinstance(v, dict):
                        enriched = dict(v)
                        enriched.setdefault("provider", k)
                        items.append(enriched)
        if not items and any(k in payload for k in ("usedPercent", "used_percent", "limit", "windows", "provider")):
            items = [payload]
        elif not items:
            # Handle top-level dict keyed by provider or connection id
            for k, v in payload.items():
                if isinstance(v, dict):
                    enriched = dict(v)
                    enriched.setdefault("provider", k)
                    items.append(enriched)

    for item in items:
        provider_name = _extract_provider_name(item)
        account_id, account_name = _extract_account(item, provider_name)

        # Case 1: item has nested quota windows list or dict
        windows = item.get("windows") or item.get("quotas") or item.get("rateLimits")
        if isinstance(windows, list) and windows:
            for win in windows:
                if isinstance(win, dict):
                    raw_type = win.get("quotaType") or win.get("quota_type") or win.get("window") or win.get("type") or win.get("name")
                    results.append(
                        _build_quota_item(win, provider_name, account_id, account_name, raw_type, now, data_source)
                    )
            continue
        if isinstance(windows, dict) and windows:
            for win_name, win in windows.items():
                if isinstance(win, dict):
                    raw_type = win.get("quotaType") or win.get("quota_type") or str(win_name)
                    results.append(
                        _build_quota_item(win, provider_name, account_id, account_name, raw_type, now, data_source)
                    )
            continue

        # Case 2: nested single quota/usage object inside connection/provider
        nested_quota = item.get("quota") or item.get("rateLimit") or item.get("usage")
        if isinstance(nested_quota, dict):
            raw_type = nested_quota.get("quotaType") or nested_quota.get("quota_type") or nested_quota.get("window") or "default_quota"
            results.append(
                _build_quota_item(nested_quota, provider_name, account_id, account_name, raw_type, now, data_source)
            )
            continue

        # Case 3: flat quota object
        raw_type = item.get("quotaType") or item.get("quota_type") or item.get("window") or item.get("type")
        if any(
            item.get(k) is not None
            for k in ("usedPercent", "used_percent", "remainingPercent", "remaining_percent", "limit", "limit_amount", "used", "utilization")
        ):
            results.append(
                _build_quota_item(item, provider_name, account_id, account_name, raw_type, now, data_source)
            )

    return results


def normalize_usage_history_payload(payload: Any) -> list[NormalizedUsageEvent]:
    """Normalize /api/usage/history or /api/usage/call-logs payloads into UsageEvents."""
    if payload is None:
        return []

    items: list[dict[str, Any]] = []
    if isinstance(payload, list):
        items = [x for x in payload if isinstance(x, dict)]
    elif isinstance(payload, dict):
        for list_key in ("history", "logs", "items", "data", "requests", "events", "records", "entries", "callLogs"):
            candidate = payload.get(list_key)
            if isinstance(candidate, list):
                items.extend(x for x in candidate if isinstance(x, dict))

    events: list[NormalizedUsageEvent] = []
    for item in items:
        provider_name = _extract_provider_name(item)
        account_id, account_name = _extract_account(item, provider_name)

        ts = None
        for key in ("timestamp", "createdAt", "created_at", "time", "date", "startedAt"):
            ts = _parse_datetime(item.get(key))
            if ts is not None:
                break
        if ts is None:
            continue

        raw_tokens = item.get("totalTokens", item.get("total_tokens", item.get("tokens")))
        if isinstance(raw_tokens, dict):
            tokens = int(
                (_to_float(raw_tokens.get("total", 0)) or 0.0)
                or (
                    (_to_float(raw_tokens.get("input", raw_tokens.get("prompt", 0))) or 0.0)
                    + (_to_float(raw_tokens.get("output", raw_tokens.get("completion", 0))) or 0.0)
                )
            )
        elif raw_tokens is None:
            usage_obj = item.get("usage") if isinstance(item.get("usage"), dict) else {}
            prompt_t = _to_float(
                item.get(
                    "promptTokens",
                    item.get("prompt_tokens", item.get("inputTokens", usage_obj.get("prompt_tokens", usage_obj.get("input_tokens", 0)))),
                )
            ) or 0.0
            comp_t = _to_float(
                item.get(
                    "completionTokens",
                    item.get("completion_tokens", item.get("outputTokens", usage_obj.get("completion_tokens", usage_obj.get("output_tokens", 0)))),
                )
            ) or 0.0
            tokens = int(_to_float(usage_obj.get("total_tokens")) or (prompt_t + comp_t))
        else:
            tokens = int(_to_float(raw_tokens) or 0)

        cost = _to_float(item.get("costUsd", item.get("cost_usd", item.get("cost"))))
        model = item.get("model")
        status = str(item.get("status", item.get("request_status", "success")))
        ext_id = item.get("id") or item.get("requestId") or item.get("correlation_id")

        events.append(
            NormalizedUsageEvent(
                provider_name=provider_name,
                account_identifier=account_id,
                account_name=account_name,
                model=str(model) if model else None,
                tokens=max(0, tokens),
                cost_usd=cost,
                timestamp=ts,
                request_status=status,
                external_event_id=str(ext_id) if ext_id is not None else None,
            )
        )

    return events


def normalize_analytics_payload(
    payload: Any,
    data_source: str = "/api/usage/analytics",
    captured_at: datetime | None = None,
) -> list[NormalizedQuota]:
    """Extract indirect token_estimate snapshots from /api/usage/analytics (byAccount / byProvider)."""
    if not isinstance(payload, dict):
        return []
    now = captured_at or datetime.now(timezone.utc)
    results: list[NormalizedQuota] = []

    by_account = payload.get("byAccount")
    entries: list[dict[str, Any]] = []
    if isinstance(by_account, list):
        entries = [x for x in by_account if isinstance(x, dict)]
    elif isinstance(by_account, dict):
        for k, v in by_account.items():
            if isinstance(v, dict):
                row = dict(v)
                row.setdefault("accountId", k)
                entries.append(row)

    for item in entries:
        provider_name = _extract_provider_name(item)
        account_id, account_name = _extract_account(item, provider_name)
        tokens = _to_float(
            item.get("totalTokens")
            if item.get("totalTokens") is not None
            else item.get("tokens", item.get("usedTokens"))
        )
        if tokens is None:
            p_tok = _to_float(item.get("promptTokens", item.get("inputTokens", 0))) or 0.0
            c_tok = _to_float(item.get("completionTokens", item.get("outputTokens", 0))) or 0.0
            tokens = p_tok + c_tok
        results.append(
            NormalizedQuota(
                provider_name=provider_name,
                account_identifier=account_id,
                account_name=account_name,
                quota_type="token_consumption",
                used_percent=None,
                remaining_percent=None,
                used_amount=float(tokens or 0.0),
                limit_amount=None,
                reset_at=None,
                captured_at=now,
                data_source=data_source,
                data_quality="token_estimate",
            )
        )

    return results
