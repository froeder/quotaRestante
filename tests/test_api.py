"""Tests for FastAPI dashboard routes, authentication, and security headers."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.config import Settings
from app.database.repository import PredictorRepository
from app.main import create_app


def test_health_and_auth_protection(test_settings: Settings):
    app = create_app(test_settings, enable_scheduler=False)
    with TestClient(app) as client:
        # Health endpoint is accessible without auth
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"
        assert health.headers["x-content-type-options"] == "nosniff"
        assert health.headers["x-frame-options"] == "DENY"

        # Protected endpoints reject unauthenticated requests
        assert client.get("/api/overview").status_code == 401
        assert client.post("/api/admin/collect").status_code == 401

        # Wrong password rejected
        assert client.get("/api/overview", auth=("admin", "wrong")).status_code == 401

        # Valid credentials succeed
        ok = client.get("/api/overview", auth=("admin", "test-password-strong"))
        assert ok.status_code == 200
        assert ok.json()["providers_count"] == 0


def test_cards_and_recommendations_with_data(test_settings: Settings):
    app = create_app(test_settings, enable_scheduler=False)
    with TestClient(app) as client:
        now = datetime.now(timezone.utc)
        with app.state.session_factory() as session:
            repo = PredictorRepository(session)
            prov = repo.get_or_create_provider("anthropic")
            acc = repo.get_or_create_account(prov, "c1", "Claude Pro")
            repo.add_quota_snapshot_if_changed(
                acc, "5h_window", 85.0, 15.0, None, None,
                now + timedelta(hours=2), now, "/api/usage/quota", "real_quota"
            )
            session.commit()

        cards = client.get("/api/cards", auth=("admin", "test-password-strong"))
        assert cards.status_code == 200
        data = cards.json()
        assert len(data) == 1
        assert data[0]["provider"] == "anthropic"
        assert data[0]["used_percent"] == 85.0
        assert data[0]["data_quality"] == "real_quota"
