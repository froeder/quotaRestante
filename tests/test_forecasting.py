"""Tests for statistical forecasting, risk levels, reset handling, low data confidence, and accuracy evaluation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.database.models import QuotaSnapshot
from app.database.repository import PredictorRepository
from app.forecasting.accuracy import evaluate_past_predictions
from app.forecasting.prediction import forecast_to_model, generate_forecast


def _make_snapshots(
    account_id: int,
    quota_type: str,
    start: datetime,
    points: list[tuple[float, float]],
    reset_at: datetime | None = None,
    data_quality: str = "real_quota",
) -> list[QuotaSnapshot]:
    return [
        QuotaSnapshot(
            account_id=account_id,
            quota_type=quota_type,
            used_percent=used,
            remaining_percent=100.0 - used,
            reset_at=reset_at,
            captured_at=start + timedelta(minutes=mins),
            data_source="/api/usage/quota",
            data_quality=data_quality,
        )
        for mins, used in points
    ]


def test_consumption_rate_and_critical_risk():
    start = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)
    # 50% -> 90% over 2 hours => ~20%/h, 10% remaining => ~0.5h remaining => critical
    points = [(0, 50.0), (30, 60.0), (60, 70.0), (90, 80.0), (120, 90.0)]
    now = start + timedelta(minutes=120)
    reset_at = now + timedelta(hours=3)
    snaps = _make_snapshots(1, "5h_window", start, points, reset_at=reset_at)

    forecast = generate_forecast(1, "5h_window", snaps, now=now)
    assert forecast.estimated_consumption_rate is not None
    assert 18.0 <= forecast.estimated_consumption_rate <= 22.0
    assert forecast.estimated_hours_remaining is not None
    assert forecast.estimated_hours_remaining <= 1.0
    assert forecast.will_reset_before_exhaustion is False
    assert forecast.risk_level == "critical"


def test_reset_before_exhaustion_scenario():
    """40% remaining, 5h to exhaustion, 3h to reset => resets before exhaustion."""
    start = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)
    # ~8%/h consumption: 44% -> 60% over 2 hours => 40% remaining => 5h to exhaustion
    points = [(0, 44.0), (30, 48.0), (60, 52.0), (90, 56.0), (120, 60.0)]
    now = start + timedelta(minutes=120)
    reset_at = now + timedelta(hours=3)
    snaps = _make_snapshots(1, "5h_window", start, points, reset_at=reset_at)

    forecast = generate_forecast(1, "5h_window", snaps, now=now)
    assert forecast.estimated_hours_remaining is not None
    assert 4.5 <= forecast.estimated_hours_remaining <= 5.5
    assert forecast.will_reset_before_exhaustion is True
    assert forecast.risk_level == "low"


def test_low_data_gives_low_confidence():
    start = datetime(2026, 12, 22, 11, 50, tzinfo=timezone.utc)
    points = [(0, 10.0), (5, 12.0)]
    snaps = _make_snapshots(1, "5h_window", start, points, data_quality="token_estimate")

    forecast = generate_forecast(1, "5h_window", snaps, now=start + timedelta(minutes=5))
    assert forecast.confidence_level == "low"
    assert forecast.data_quality == "token_estimate"


def test_prediction_accuracy_evaluation_preserves_original(db_session_factory):
    base = datetime(2026, 12, 22, 8, 0, tzinfo=timezone.utc)
    with db_session_factory() as session:
        repo = PredictorRepository(session)
        prov = repo.get_or_create_provider("openai")
        acc = repo.get_or_create_account(prov, "acc-1", "OpenAI")

        for mins, used in [(0, 10.0), (30, 15.0), (60, 20.0), (90, 25.0)]:
            repo.add_quota_snapshot_if_changed(
                acc, "5h_window", used, 100.0 - used, None, None, None,
                base + timedelta(minutes=mins), "/api/usage/quota", "real_quota", min_interval_seconds=0
            )
        session.flush()

        snaps = repo.get_snapshots_for_window(acc.id, "5h_window")
        pred_time = base + timedelta(minutes=30)
        forecast = generate_forecast(acc.id, "5h_window", snaps[:2], now=pred_time)
        pred_model = forecast_to_model(forecast, generated_at=pred_time)
        repo.add_prediction(pred_model)
        session.commit()

        # Evaluate 1 hour later
        evals = evaluate_past_predictions(repo, min_age_minutes=30, now=base + timedelta(minutes=90))
        session.commit()

        assert len(evals) == 1
        assert evals[0].observed_consumption == 10.0
        assert evals[0].absolute_error is not None
        # Original prediction remains untouched
        assert pred_model.estimated_consumption_rate == forecast.estimated_consumption_rate
