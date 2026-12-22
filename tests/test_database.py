"""Tests for database persistence, deduplication, and restart survival."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.config import Settings
from app.database.engine import create_db_engine, create_session_factory, init_db
from app.database.repository import PredictorRepository


def test_snapshot_persistence_dedup_and_restart_survival(tmp_path):
    db_path = tmp_path / "restart_test.db"
    settings = Settings(app_env="testing", database_url=f"sqlite:///{db_path}")

    engine1 = create_db_engine(settings.database_url)
    init_db(engine1)
    factory1 = create_session_factory(engine1)

    now = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
    with factory1() as session:
        repo = PredictorRepository(session)
        prov = repo.get_or_create_provider("anthropic")
        acc = repo.get_or_create_account(prov, "acc-1", "Claude Main")

        s1 = repo.add_quota_snapshot_if_changed(
            account=acc,
            quota_type="5h_window",
            used_percent=20.0,
            remaining_percent=80.0,
            used_amount=None,
            limit_amount=None,
            reset_at=now + timedelta(hours=3),
            captured_at=now,
            data_source="/api/usage/quota",
            data_quality="real_quota",
        )
        # Identical snapshot 10 seconds later should be deduplicated
        s2 = repo.add_quota_snapshot_if_changed(
            account=acc,
            quota_type="5h_window",
            used_percent=20.0,
            remaining_percent=80.0,
            used_amount=None,
            limit_amount=None,
            reset_at=now + timedelta(hours=3),
            captured_at=now + timedelta(seconds=10),
            data_source="/api/usage/quota",
            data_quality="real_quota",
        )
        assert s1 is not None
        assert s2 is None
        session.commit()
    engine1.dispose()

    # Simulate container restart with a fresh engine pointing to the same SQLite file
    engine2 = create_db_engine(settings.database_url)
    init_db(engine2)
    factory2 = create_session_factory(engine2)
    with factory2() as session:
        repo = PredictorRepository(session)
        latest = repo.get_latest_snapshots_per_window()
        assert len(latest) == 1
        assert latest[0].used_percent == 20.0
        assert latest[0].account.account_name == "Claude Main"
    engine2.dispose()
