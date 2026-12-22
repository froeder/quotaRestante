"""Shared pytest fixtures."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.config import Settings
from app.database.engine import create_db_engine, create_session_factory, init_db


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    db_file = tmp_path / "test_predictor.db"
    return Settings(
        app_env="testing",
        omniroute_base_url="http://mock-omniroute:20128",
        omniroute_api_token="sk-secret-test-token-123456",
        database_url=f"sqlite:///{db_file}",
        dashboard_username="admin",
        dashboard_password="test-password-strong",
        cors_origins="http://localhost:8000",
    )


@pytest.fixture
def db_session_factory(test_settings: Settings):
    engine = create_db_engine(test_settings.database_url)
    init_db(engine)
    factory = create_session_factory(engine)
    yield factory
    engine.dispose()
