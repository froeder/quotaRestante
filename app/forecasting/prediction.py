"""Hybrid statistical quota exhaustion and risk prediction engine."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Sequence

from app.database.models import Prediction, PredictionEvaluation, QuotaSnapshot
from app.forecasting.consumption import ConsumptionMetrics, analyze_consumption


@dataclass
class ForecastResult:
    """Computed forecast for a single account and quota window."""

    account_id: int
    quota_type: str
    current_used_percent: float | None
    current_remaining_percent: float | None
    reset_at: datetime | None
    estimated_consumption_rate: float | None
    estimated_hours_remaining: float | None
    optimistic_hours_remaining: float | None
    pessimistic_hours_remaining: float | None
    predicted_exhaustion_at: datetime | None
    exhaustion_probability_before_reset: float | None
    estimated_percent_at_reset: float | None
    will_reset_before_exhaustion: bool | None
    risk_level: str  # critical | high | moderate | low | unknown
    confidence_level: str  # high | medium | low
    confidence_score: float
    data_quality: str
    metrics: ConsumptionMetrics


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _compute_confidence(
    metrics: ConsumptionMetrics,
    data_quality: str,
    recent_evaluations: Sequence[PredictionEvaluation] = (),
) -> tuple[str, float]:
    """Score forecast confidence based on sample volume, span, regularity, quality, and accuracy."""
    # Sample count factor (0..0.35)
    sample_factor = min(1.0, metrics.sample_count / 30.0) * 0.35

    # History span factor (0..0.25)
    span_factor = min(1.0, metrics.history_span_hours / 12.0) * 0.25

    # Regularity factor (0..0.20)
    regularity_factor = max(0.0, 1.0 - min(1.0, metrics.rate_variability)) * 0.20

    # Data quality factor (0..0.15)
    quality_weights = {
        "real_quota": 0.15,
        "request_limit": 0.12,
        "api_credits": 0.11,
        "budget_limit": 0.10,
        "token_estimate": 0.05,
        "unknown": 0.03,
    }
    quality_factor = quality_weights.get(data_quality, 0.03)

    # Past accuracy bonus/penalty (-0.05..+0.05)
    acc_factor = 0.025
    errors = [e.percentage_error for e in recent_evaluations if e.percentage_error is not None]
    if errors:
        avg_err = sum(errors) / len(errors)
        acc_factor = max(-0.05, min(0.05, 0.05 * (1.0 - avg_err / 100.0)))

    score = round(max(0.05, min(0.99, sample_factor + span_factor + regularity_factor + quality_factor + acc_factor)), 2)

    if metrics.sample_count < 5 or metrics.history_span_hours < 0.5 or score < 0.4:
        return "low", score
    if score < 0.72:
        return "medium", score
    return "high", score


def _classify_risk(
    hours_remaining: float | None,
    will_reset_before_exhaustion: bool | None,
    remaining_percent: float | None,
) -> str:
    if remaining_percent is not None and remaining_percent <= 0.0:
        return "critical"
    if hours_remaining is None:
        return "unknown"

    # If quota resets safely before exhaustion, cap risk below critical/high unless nearly empty
    if will_reset_before_exhaustion is True:
        if hours_remaining <= 1.5 and (remaining_percent is not None and remaining_percent < 10.0):
            return "moderate"
        return "low"

    if hours_remaining <= 1.0:
        return "critical"
    if hours_remaining <= 3.0:
        return "high"
    if hours_remaining <= 8.0:
        return "moderate"
    return "low"


def generate_forecast(
    account_id: int,
    quota_type: str,
    snapshots: Sequence[QuotaSnapshot],
    recent_evaluations: Sequence[PredictionEvaluation] = (),
    calibration_factor: float = 1.0,
    now: datetime | None = None,
    tz_name: str = "America/Sao_Paulo",
) -> ForecastResult:
    """Generate a reset-aware statistical forecast for one account's quota window."""
    ref_now = _utc(now or datetime.now(timezone.utc))
    ordered = sorted(snapshots, key=lambda s: _utc(s.captured_at))
    latest = ordered[-1]

    used_pct = latest.used_percent
    rem_pct = latest.remaining_percent
    if rem_pct is None and used_pct is not None:
        rem_pct = max(0.0, 100.0 - used_pct)
    if used_pct is None and rem_pct is not None:
        used_pct = max(0.0, 100.0 - rem_pct)

    reset_at = _utc(latest.reset_at) if latest.reset_at else None
    metrics = analyze_consumption(ordered, now=ref_now, tz_name=tz_name)
    confidence_level, confidence_score = _compute_confidence(
        metrics, latest.data_quality, recent_evaluations
    )

    rate = metrics.weighted_rate_per_hour
    if rate is not None and rate > 0:
        rate = round(rate * max(0.5, min(2.0, calibration_factor)), 4)

    est_hours: float | None = None
    opt_hours: float | None = None
    pess_hours: float | None = None
    exhaustion_at: datetime | None = None

    if rem_pct is not None and rem_pct <= 0.0:
        est_hours = 0.0
        opt_hours = 0.0
        pess_hours = 0.0
        exhaustion_at = ref_now
    elif rem_pct is not None and rate is not None and rate > 0:
        est_hours = round(rem_pct / rate, 2)
        exhaustion_at = ref_now + timedelta(hours=est_hours)
        if metrics.optimistic_rate_per_hour and metrics.optimistic_rate_per_hour > 0:
            opt_hours = round(rem_pct / (metrics.optimistic_rate_per_hour * calibration_factor), 2)
        else:
            opt_hours = round(est_hours * 1.35, 2)
        if metrics.pessimistic_rate_per_hour and metrics.pessimistic_rate_per_hour > 0:
            pess_hours = round(rem_pct / (metrics.pessimistic_rate_per_hour * calibration_factor), 2)
        else:
            pess_hours = round(est_hours * 0.7, 2)

    will_reset_before: bool | None = None
    prob_before_reset: float | None = None
    pct_at_reset: float | None = None

    if reset_at is not None and reset_at > ref_now:
        hours_to_reset = (reset_at - ref_now).total_seconds() / 3600.0
        if used_pct is not None and rate is not None:
            pct_at_reset = round(min(100.0, used_pct + rate * hours_to_reset), 2)
        if est_hours is not None:
            will_reset_before = est_hours > hours_to_reset
            # Logistic probability centered on ratio hours_to_reset / est_hours
            if est_hours <= 0:
                prob_before_reset = 1.0
            else:
                ratio = hours_to_reset / est_hours
                prob_before_reset = round(1.0 / (1.0 + math.exp(-4.0 * (ratio - 1.0))), 3)
        elif rate == 0.0:
            will_reset_before = True
            prob_before_reset = 0.02

    risk_level = _classify_risk(est_hours, will_reset_before, rem_pct)

    return ForecastResult(
        account_id=account_id,
        quota_type=quota_type,
        current_used_percent=used_pct,
        current_remaining_percent=rem_pct,
        reset_at=reset_at,
        estimated_consumption_rate=rate,
        estimated_hours_remaining=est_hours,
        optimistic_hours_remaining=opt_hours,
        pessimistic_hours_remaining=pess_hours,
        predicted_exhaustion_at=exhaustion_at,
        exhaustion_probability_before_reset=prob_before_reset,
        estimated_percent_at_reset=pct_at_reset,
        will_reset_before_exhaustion=will_reset_before,
        risk_level=risk_level,
        confidence_level=confidence_level,
        confidence_score=confidence_score,
        data_quality=latest.data_quality,
        metrics=metrics,
    )


def forecast_to_model(result: ForecastResult, generated_at: datetime | None = None) -> Prediction:
    """Convert a ForecastResult into a Prediction ORM record (preserving history)."""
    return Prediction(
        account_id=result.account_id,
        quota_type=result.quota_type,
        predicted_exhaustion_at=result.predicted_exhaustion_at,
        estimated_hours_remaining=result.estimated_hours_remaining,
        estimated_consumption_rate=result.estimated_consumption_rate,
        optimistic_hours_remaining=result.optimistic_hours_remaining,
        pessimistic_hours_remaining=result.pessimistic_hours_remaining,
        exhaustion_probability_before_reset=result.exhaustion_probability_before_reset,
        estimated_percent_at_reset=result.estimated_percent_at_reset,
        will_reset_before_exhaustion=result.will_reset_before_exhaustion,
        risk_level=result.risk_level,
        confidence_level=result.confidence_level,
        confidence_score=result.confidence_score,
        data_quality=result.data_quality,
        generated_at=generated_at or datetime.now(timezone.utc),
    )
