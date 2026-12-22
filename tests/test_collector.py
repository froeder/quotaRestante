"""Tests for OmniRoute read-only HTTPX collector, auth, failures, and secret redaction."""

from __future__ import annotations

import httpx
import pytest

from app.collectors.omniroute import OmniRouteCollector
from app.config import Settings, redact_secrets


@pytest.mark.asyncio
async def test_collector_auth_header_and_success(test_settings: Settings):
    captured_headers = {}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"  # Strictly read-only
        captured_headers.update(dict(request.headers))
        if request.url.path == "/api/usage/quota":
            return httpx.Response(
                200,
                json={
                    "quotas": [
                        {
                            "provider": "anthropic",
                            "accountId": "claude-acc-1",
                            "accountName": "Claude Pro",
                            "quotaType": "5h",
                            "usedPercent": 42.5,
                            "resetAt": "2026-12-22T18:00:00Z",
                        }
                    ]
                },
            )
        if request.url.path == "/api/usage/history":
            return httpx.Response(
                200,
                json={
                    "history": [
                        {
                            "id": "evt-1",
                            "provider": "anthropic",
                            "accountId": "claude-acc-1",
                            "model": "claude-sonnet-4",
                            "totalTokens": 1500,
                            "timestamp": "2026-12-22T11:30:00Z",
                            "status": "success",
                        }
                    ]
                },
            )
        return httpx.Response(404, json={"error": "not found"})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(base_url="http://mock-omniroute:20128", transport=transport) as client:
        collector = OmniRouteCollector(test_settings, client=client)
        batch = await collector.collect(include_history=True)

    assert captured_headers.get("authorization") == f"Bearer {test_settings.omniroute_api_token}"
    assert len(batch.quotas) == 1
    assert batch.quotas[0].provider_name == "anthropic"
    assert batch.quotas[0].used_percent == 42.5
    assert len(batch.usage_events) == 1
    assert batch.usage_events[0].tokens == 1500


@pytest.mark.asyncio
async def test_collector_handles_unauthorized_and_network_errors(test_settings: Settings):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/usage/quota":
            return httpx.Response(403, json={"error": "Invalid management token"})
        raise httpx.ConnectError(f"Failed connecting with Bearer {test_settings.omniroute_api_token}")

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(base_url="http://mock-omniroute:20128", transport=transport) as client:
        collector = OmniRouteCollector(test_settings, client=client)
        batch = await collector.collect(include_history=False)

    assert batch.quotas == []
    statuses = {r.endpoint: r for r in batch.endpoint_results}
    assert statuses["/api/usage/quota"].status == "unauthorized"
    assert statuses["/api/providers"].status == "error"
    # Token must be redacted from error messages
    assert test_settings.omniroute_api_token not in (statuses["/api/providers"].error_message or "")


def test_redact_secrets():
    raw = "Authorization: Bearer my-secret-jwt-123 and sk-908eb9941c70b2f6-b2e24e"
    cleaned = redact_secrets(raw, ["my-secret-jwt-123"])
    assert "my-secret-jwt-123" not in cleaned
    assert "sk-908eb9941c70b2f6" not in cleaned
    assert "***REDACTED***" in cleaned
