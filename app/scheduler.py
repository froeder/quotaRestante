"""Background scheduler for OmniRoute collection, forecasting, and accuracy evaluation."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy.orm import Session, sessionmaker

from app.collectors.omniroute import OmniRouteCollector
from app.config import Settings
from app.database.repository import PredictorRepository
from app.forecasting.accuracy import compute_calibration_factor, evaluate_past_predictions
from app.forecasting.prediction import forecast_to_model, generate_forecast

logger = logging.getLogger(__name__)


async def run_collection_cycle(
    settings: Settings,
    session_factory: sessionmaker[Session],
    include_history: bool = True,
) -> dict[str, int]:
    """Execute one read-only collection cycle and persist snapshots, events, and logs."""
    collector = OmniRouteCollector(settings)
    batch = await collector.collect(include_history=include_history)

    saved_snapshots = 0
    saved_events = 0

    with session_factory() as session:
        repo = PredictorRepository(session)
        repo.deduplicate_generic_accounts()
        for res in batch.endpoint_results:
            repo.add_collection_log(
                endpoint=res.endpoint,
                status=res.status,
                error_message=res.error_message,
                execution_time=res.execution_time,
            )

        for q in batch.quotas:
            provider = repo.get_or_create_provider(q.provider_name)
            account = repo.get_or_create_account(provider, q.account_identifier, q.account_name)
            snap = repo.add_quota_snapshot_if_changed(
                account=account,
                quota_type=q.quota_type,
                used_percent=q.used_percent,
                remaining_percent=q.remaining_percent,
                used_amount=q.used_amount,
                limit_amount=q.limit_amount,
                reset_at=q.reset_at,
                captured_at=q.captured_at,
                data_source=q.data_source,
                data_quality=q.data_quality,
            )
            if snap is not None:
                saved_snapshots += 1

        for ev in batch.usage_events:
            provider = repo.get_or_create_provider(ev.provider_name)
            account = repo.get_or_create_account(provider, ev.account_identifier, ev.account_name)
            inserted = repo.add_usage_event_dedup(
                account=account,
                provider_name=ev.provider_name,
                model=ev.model,
                tokens=ev.tokens,
                cost_usd=ev.cost_usd,
                timestamp=ev.timestamp,
                request_status=ev.request_status,
                external_event_id=ev.external_event_id,
            )
            if inserted is not None:
                saved_events += 1

        session.flush()

        # If an account has usage events but no real quota snapshots, synthesize an explicit indirect token_estimate snapshot
        now_utc = datetime.now(timezone.utc)
        existing_windows = {(s.account_id, s.quota_type) for s in repo.get_latest_snapshots_per_window()}
        for acc in repo.list_accounts():
            has_real = any(aid == acc.id for aid, _ in existing_windows)
            if has_real:
                continue
            events = repo.get_usage_events(account_id=acc.id)
            if not events:
                continue
            total_tokens = sum(e.tokens for e in events)
            snap = repo.add_quota_snapshot_if_changed(
                account=acc,
                quota_type="token_consumption",
                used_percent=None,
                remaining_percent=None,
                used_amount=float(total_tokens),
                limit_amount=None,
                reset_at=None,
                captured_at=now_utc,
                data_source="usage_events_aggregate",
                data_quality="token_estimate",
            )
            if snap is not None:
                saved_snapshots += 1

        session.commit()

    logger.info(
        "Collection cycle finished: snapshots=%d, usage_events=%d, endpoints=%d",
        saved_snapshots,
        saved_events,
        len(batch.endpoint_results),
    )
    return {"snapshots": saved_snapshots, "usage_events": saved_events}


def run_forecasting_cycle(
    settings: Settings,
    session_factory: sessionmaker[Session],
) -> int:
    """Evaluate past predictions and generate fresh predictions for all active windows."""
    generated = 0
    now = datetime.now(timezone.utc)

    with session_factory() as session:
        repo = PredictorRepository(session)
        repo.deduplicate_generic_accounts()
        evaluate_past_predictions(repo, min_age_minutes=30, now=now)
        recent_evals = repo.get_recent_evaluations(limit=50)
        calibration = compute_calibration_factor(recent_evals)

        latest_snapshots = repo.get_latest_snapshots_per_window()
        for latest in latest_snapshots:
            window_snaps = repo.get_snapshots_for_window(latest.account_id, latest.quota_type)
            if not window_snaps:
                continue
            forecast = generate_forecast(
                account_id=latest.account_id,
                quota_type=latest.quota_type,
                snapshots=window_snaps,
                recent_evaluations=recent_evals,
                calibration_factor=calibration,
                now=now,
                tz_name=settings.timezone,
            )
            repo.add_prediction(forecast_to_model(forecast, generated_at=now))
            generated += 1

        session.commit()

    logger.info("Forecasting cycle finished: predictions_generated=%d", generated)
    return generated


def create_scheduler(
    settings: Settings,
    session_factory: sessionmaker[Session],
) -> AsyncIOScheduler:
    """Create and configure APScheduler for periodic collection and forecasting."""
    scheduler = AsyncIOScheduler(timezone=settings.timezone)

    scheduler.add_job(
        run_collection_cycle,
        trigger="interval",
        seconds=max(15, settings.collection_interval_seconds),
        args=[settings, session_factory, False],
        id="collect_quotas",
        max_instances=1,
        coalesce=True,
    )

    scheduler.add_job(
        run_collection_cycle,
        trigger="interval",
        seconds=max(60, settings.analytics_interval_seconds),
        args=[settings, session_factory, True],
        id="collect_history",
        max_instances=1,
        coalesce=True,
    )

    scheduler.add_job(
        run_forecasting_cycle,
        trigger="interval",
        seconds=max(60, settings.analytics_interval_seconds),
        args=[settings, session_factory],
        id="update_predictions",
        max_instances=1,
        coalesce=True,
    )

    return scheduler
