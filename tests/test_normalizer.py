"""Tests for provider identification, account separation, window separation, and data quality."""

from __future__ import annotations

from app.collectors.normalizer import normalize_quota_payload


def test_provider_account_and_window_separation():
    payload = {
        "accounts": [
            {
                "provider": "claude",
                "accountId": "acc-claude-1",
                "accountName": "Claude Pessoal",
                "windows": [
                    {"quotaType": "5h", "usedPercent": 60.0, "resetAt": "2026-12-22T17:00:00Z"},
                    {"quotaType": "weekly", "usedPercent": 25.0, "resetAt": "2026-12-28T00:00:00Z"},
                ],
            },
            {
                "provider": "claude",
                "accountId": "acc-claude-2",
                "accountName": "Claude Trabalho",
                "windows": [
                    {"quotaType": "5h", "usedPercent": 15.0, "resetAt": "2026-12-22T17:00:00Z"},
                ],
            },
            {
                "provider": "chatgpt",
                "accountId": "acc-openai-1",
                "accountName": "ChatGPT Pro",
                "windows": [
                    {"quotaType": "codex_5h", "usedPercent": 30.0},
                    {"quotaType": "budget", "used": 12.5, "limit": 50.0},
                ],
            },
            {
                "provider": "gemini",
                "accountId": "acc-gem-1",
                "accountName": "Gemini CLI",
                "quotaType": "daily",
                "remainingPercent": 80.0,
            },
            {
                "provider": "github-copilot",
                "accountId": "acc-gh-1",
                "accountName": "Copilot Pro",
                "quotaType": "premium_requests",
                "used": 150,
                "limit": 300,
            },
        ]
    }

    normalized = normalize_quota_payload(payload, data_source="/api/usage/quota")
    assert len(normalized) == 7

    by_key = {(q.provider_name, q.account_identifier, q.quota_type): q for q in normalized}

    assert ("anthropic", "acc-claude-1", "5h_window") in by_key
    assert ("anthropic", "acc-claude-1", "weekly_window") in by_key
    assert ("anthropic", "acc-claude-2", "5h_window") in by_key
    assert by_key[("anthropic", "acc-claude-1", "5h_window")].used_percent == 60.0
    assert by_key[("anthropic", "acc-claude-2", "5h_window")].used_percent == 15.0

    # Budget limit must NOT be labeled as real_quota
    budget_q = by_key[("openai", "acc-openai-1", "financial_budget")]
    assert budget_q.data_quality == "budget_limit"
    assert budget_q.used_percent == 25.0

    # Real quota windows
    assert by_key[("google", "acc-gem-1", "daily_window")].used_percent == 20.0
    assert by_key[("google", "acc-gem-1", "daily_window")].data_quality == "real_quota"
    assert by_key[("copilot", "acc-gh-1", "monthly_premium_requests")].used_percent == 50.0
