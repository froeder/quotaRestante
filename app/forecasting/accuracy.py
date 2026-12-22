"""Continuous prediction-vs-reality accuracy evaluation and calibration."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Sequence

from app.database.models import Prediction, PredictionEvaluation, QuotaSnapshot
from app.database.repository import PredictorRepository


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def compute_calibration_factor(evaluations: Sequence[PredictionEvaluation]) -> float:
    """Compute a bounded calibration multiplier from historical prediction errors."""
    ratios: list[float] = []
    for ev in evaluations:
        if ev.predicted_consumption and ev.predicted_consumption > 0.5 and ev.observed_consumption is not None:
            ratios.append(ev.observed_consumption / ev.predicted_consumption)
    if not ratios:
        return 1.0
    avg_ratio = sum(ratios) / len(ratios)
    return round(max(0.6, min(1.5, avg_ratio)), 3)


def evaluate_past_predictions(
    repo: PredictorRepository,
    min_age_minutes: int = 30,
    now: datetime | None = None,
) -> list[PredictionEvaluation]:
    """Compare past predictions against observed quota snapshots without mutating predictions."""
    ref_now = _utc(now or datetime.now(timezone.utc))
    unevaluated = repo.get_unevaluated_predictions(min_age_minutes=min_age_minutes)
    created: list[PredictionEvaluation] = []

    for pred in unevaluated:
        gen_ts = _utc(pred.generated_at)
        snapshots: Sequence[QuotaSnapshot] = repo.get_snapshots_for_window(
            account_id=pred.account_id,
            quota_type=pred.quota_type,
            since=gen_ts,
        )
        if len(snapshots) < 2:
            continue

        first = snapshots[0]
        last = snapshots[-1]
        if first.used_percent is None or last.used_percent is None:
            continue

        # Detect if a reset occurred between first and last; if so, evaluate up to pre-reset peak
        observed_delta = 0.0
        actual_exhaustion: datetime | None = None
        for prev, curr in zip(snapshots, snapshots[1:]):
            if prev.used_percent is None or curr.used_percent is None:
                continue
            diff = curr.used_percent - prev.used_percent
            if diff >= -15.0:
                observed_delta += max(0.0, diff)
            if actual_exhaustion is None and (
                (curr.remaining_percent is not None and curr.remaining_percent <= 1.0)
                or curr.used_percent >= 99.0
            ):
                actual_exhaustion = _utc(curr.captured_at)

        elapsed_hours = (_utc(last.captured_at) - gen_ts).total_seconds() / 3600.0
        if elapsed_hours <= 0.05:
            continue

        predicted_consumption: float | None = None
        abs_err: float | None = None
        pct_err: float | None = None

        if pred.estimated_consumption_rate is not None:
            predicted_consumption = round(min(100.0, pred.estimated_consumption_rate * elapsed_hours), 3)
            abs_err = round(abs(predicted_consumption - observed_delta), 3)
            if observed_delta > 0.01:
                pct_err = round((abs_err / observed_delta) * 100.0, 2)

        evaluation = PredictionEvaluation(
            prediction_id=pred.id,
            account_id=pred.account_id,
            quota_type=pred.quota_type,
            predicted_exhaustion_at=pred.predicted_exhaustion_at,
            actual_exhaustion_at=actual_exhaustion,
            predicted_consumption=predicted_consumption,
            observed_consumption=round(observed_delta, 3),
            absolute_error=abs_err,
            percentage_error=pct_err,
            evaluated_at=ref_now,
        )
        repo.session.add(evaluation)
        created.append(evaluation)

    return created
