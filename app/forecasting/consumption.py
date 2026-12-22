"""Consumption rate and temporal pattern analysis from quota snapshots."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Sequence
from zoneinfo import ZoneInfo

from app.database.models import QuotaSnapshot


@dataclass
class ConsumptionMetrics:
    """Consumption rates (percent/hour) and temporal breakdowns."""

    rate_15m: float | None
    rate_1h: float | None
    rate_6h: float | None
    rate_24h: float | None
    weighted_rate_per_hour: float | None
    optimistic_rate_per_hour: float | None
    pessimistic_rate_per_hour: float | None
    sample_count: int
    history_span_hours: float
    hourly_pattern: dict[int, float]
    weekday_pattern: dict[int, float]
    rate_variability: float  # coefficient of variation across windows


def _utc(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _segment_rates(snapshots: Sequence[QuotaSnapshot]) -> list[tuple[datetime, float, float]]:
    """Return list of (end_time, delta_percent_used, duration_hours) ignoring window resets."""
    segments: list[tuple[datetime, float, float]] = []
    if len(snapshots) < 2:
        return segments

    ordered = sorted(snapshots, key=lambda s: _utc(s.captured_at))
    for prev, curr in zip(ordered, ordered[1:]):
        if prev.used_percent is None or curr.used_percent is None:
            continue
        t0 = _utc(prev.captured_at)
        t1 = _utc(curr.captured_at)
        dt_hours = (t1 - t0).total_seconds() / 3600.0
        if dt_hours <= 0.0005:  # < ~1.8s
            continue
        delta = curr.used_percent - prev.used_percent
        # Sharp drop (>15%) indicates a quota window reset; skip this segment
        if delta < -15.0:
            continue
        segments.append((t1, max(0.0, delta), dt_hours))
    return segments


def _window_rate(
    segments: list[tuple[datetime, float, float]],
    now: datetime,
    hours: float,
) -> float | None:
    cutoff = now - timedelta(hours=hours)
    matching = [(delta, dur) for ts, delta, dur in segments if ts >= cutoff]
    if not matching:
        return None
    per_segment_rates = [delta / dur for delta, dur in matching if dur > 0]
    if not per_segment_rates:
        return None
    total_delta = sum(d for d, _ in matching)
    total_dur = sum(dur for _, dur in matching)
    avg_rate = total_delta / total_dur if total_dur > 0 else 0.0
    med_rate = median(per_segment_rates)
    # Blend median and total-window average to dampen single-spike distortion
    return round(0.6 * med_rate + 0.4 * avg_rate, 4)


def analyze_consumption(
    snapshots: Sequence[QuotaSnapshot],
    now: datetime | None = None,
    tz_name: str = "America/Sao_Paulo",
) -> ConsumptionMetrics:
    """Compute multi-window consumption rates and hourly/weekday patterns."""
    ref_now = _utc(now or datetime.now(timezone.utc))
    ordered = sorted(snapshots, key=lambda s: _utc(s.captured_at))
    segments = _segment_rates(ordered)

    span_hours = 0.0
    if len(ordered) >= 2:
        span_hours = (_utc(ordered[-1].captured_at) - _utc(ordered[0].captured_at)).total_seconds() / 3600.0

    r15 = _window_rate(segments, ref_now, 0.25)
    r1h = _window_rate(segments, ref_now, 1.0)
    r6h = _window_rate(segments, ref_now, 6.0)
    r24h = _window_rate(segments, ref_now, 24.0)

    # Weighted hybrid rate: recent windows carry higher weight when available
    candidates: list[tuple[float, float]] = []
    if r15 is not None:
        candidates.append((r15, 0.35))
    if r1h is not None:
        candidates.append((r1h, 0.35))
    if r6h is not None:
        candidates.append((r6h, 0.20))
    if r24h is not None:
        candidates.append((r24h, 0.10))

    weighted_rate: float | None = None
    optimistic_rate: float | None = None
    pessimistic_rate: float | None = None
    variability = 0.0

    if candidates:
        total_w = sum(w for _, w in candidates)
        weighted_rate = round(sum(r * w for r, w in candidates) / total_w, 4)

        rates_only = [r for r, _ in candidates]
        med = median(rates_only)
        # Blend weighted mean and median
        weighted_rate = round(0.7 * weighted_rate + 0.3 * med, 4)

        min_r = min(rates_only)
        max_r = max(rates_only)
        optimistic_rate = round(max(0.0, min(weighted_rate * 0.75, min_r if min_r > 0 else weighted_rate * 0.75)), 4)
        pessimistic_rate = round(max(weighted_rate * 1.35, max_r), 4)

        if weighted_rate > 0 and len(rates_only) > 1:
            mean_r = sum(rates_only) / len(rates_only)
            variance = sum((r - mean_r) ** 2 for r in rates_only) / len(rates_only)
            variability = round((variance ** 0.5) / mean_r, 4) if mean_r > 0 else 0.0

    # Temporal patterns in configured timezone
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = timezone.utc

    hourly_buckets: dict[int, list[float]] = {h: [] for h in range(24)}
    weekday_buckets: dict[int, list[float]] = {d: [] for d in range(7)}

    for ts, delta, dur in segments:
        local_ts = ts.astimezone(tz)
        rate = delta / dur
        hourly_buckets[local_ts.hour].append(rate)
        weekday_buckets[local_ts.weekday()].append(rate)

    hourly_pattern = {
        h: round(median(vals), 4) for h, vals in hourly_buckets.items() if vals
    }
    weekday_pattern = {
        d: round(median(vals), 4) for d, vals in weekday_buckets.items() if vals
    }

    return ConsumptionMetrics(
        rate_15m=r15,
        rate_1h=r1h,
        rate_6h=r6h,
        rate_24h=r24h,
        weighted_rate_per_hour=weighted_rate,
        optimistic_rate_per_hour=optimistic_rate,
        pessimistic_rate_per_hour=pessimistic_rate,
        sample_count=len(ordered),
        history_span_hours=round(span_hours, 2),
        hourly_pattern=hourly_pattern,
        weekday_pattern=weekday_pattern,
        rate_variability=variability,
    )
