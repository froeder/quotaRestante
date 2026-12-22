"""FastAPI routes for health, overview, cards, charts, risk ranking, and recommendations."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Request
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.alerts.recommendations import build_recommendations, build_risk_ranking
from app.config import Settings
from app.database.repository import PredictorRepository
from app.dashboard.auth import require_dashboard_auth
from app.forecasting.consumption import analyze_consumption
from app.scheduler import run_collection_cycle, run_forecasting_cycle

router = APIRouter()


def _get_session_factory(request: Request) -> sessionmaker[Session]:
    return request.app.state.session_factory


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


@router.get("/health")
def health_check(request: Request) -> dict:
    """Unauthenticated health check for Coolify/Docker."""
    session_factory = _get_session_factory(request)
    db_ok = False
    last_collection = None
    try:
        with session_factory() as session:
            session.execute(text("SELECT 1"))
            db_ok = True
            repo = PredictorRepository(session)
            logs = repo.get_recent_collection_logs(limit=1)
            if logs:
                last_collection = _iso(logs[0].created_at)
    except Exception:
        db_ok = False

    scheduler = getattr(request.app.state, "scheduler", None)
    return {
        "status": "ok" if db_ok else "degraded",
        "database": "connected" if db_ok else "error",
        "scheduler_running": bool(scheduler and scheduler.running),
        "last_collection_at": last_collection,
    }


@router.get("/api/overview")
def get_overview(
    request: Request,
    _user: str = Depends(require_dashboard_auth),
) -> dict:
    session_factory = _get_session_factory(request)
    with session_factory() as session:
        repo = PredictorRepository(session)
        providers = repo.list_providers()
        accounts = repo.list_accounts()
        snapshots = repo.get_latest_snapshots_per_window()
        predictions = repo.get_latest_predictions()
        logs = repo.get_recent_collection_logs(limit=5)

        critical_count = sum(1 for p in predictions if p.risk_level == "critical")
        at_risk_count = sum(1 for p in predictions if p.risk_level in ("critical", "high", "moderate"))

        upcoming_resets = sorted(
            [
                {
                    "provider": s.account.provider.provider_name if s.account and s.account.provider else "generic",
                    "account_name": s.account.account_name if s.account else f"Conta #{s.account_id}",
                    "quota_type": s.quota_type,
                    "reset_at": _iso(s.reset_at),
                }
                for s in snapshots
                if s.reset_at is not None
            ],
            key=lambda x: x["reset_at"] or "",
        )[:5]

        last_snap_ts = max((_iso(s.captured_at) for s in snapshots), default=None)
        last_log_ts = _iso(logs[0].created_at) if logs else None
        candidates = [ts for ts in (last_snap_ts, last_log_ts) if ts is not None]
        last_update = max(candidates) if candidates else None

        return {
            "omniroute_base_url": request.app.state.settings.omniroute_base_url,
            "providers_count": len(providers),
            "accounts_count": len(accounts),
            "windows_count": len(snapshots),
            "critical_quotas_count": critical_count,
            "at_risk_quotas_count": at_risk_count,
            "upcoming_resets": upcoming_resets,
            "last_updated_at": last_update,
        }


@router.get("/api/cards")
def get_provider_cards(
    request: Request,
    _user: str = Depends(require_dashboard_auth),
) -> list[dict]:
    session_factory = _get_session_factory(request)
    with session_factory() as session:
        repo = PredictorRepository(session)
        snapshots = repo.get_latest_snapshots_per_window()
        preds = {(p.account_id, p.quota_type): p for p in repo.get_latest_predictions()}

        cards = []
        for snap in snapshots:
            pred = preds.get((snap.account_id, snap.quota_type))
            provider_name = (
                snap.account.provider.provider_name
                if snap.account and snap.account.provider
                else "generic"
            )
            cards.append(
                {
                    "account_id": snap.account_id,
                    "provider": provider_name,
                    "account_identifier": snap.account.account_identifier if snap.account else str(snap.account_id),
                    "account_name": snap.account.account_name if snap.account else f"Conta #{snap.account_id}",
                    "quota_type": snap.quota_type,
                    "used_percent": snap.used_percent,
                    "remaining_percent": snap.remaining_percent,
                    "used_amount": snap.used_amount,
                    "limit_amount": snap.limit_amount,
                    "reset_at": _iso(snap.reset_at),
                    "captured_at": _iso(snap.captured_at),
                    "data_source": snap.data_source,
                    "data_quality": snap.data_quality,
                    "consumption_rate_per_hour": pred.estimated_consumption_rate if pred else None,
                    "estimated_hours_remaining": pred.estimated_hours_remaining if pred else None,
                    "optimistic_hours_remaining": pred.optimistic_hours_remaining if pred else None,
                    "pessimistic_hours_remaining": pred.pessimistic_hours_remaining if pred else None,
                    "predicted_exhaustion_at": _iso(pred.predicted_exhaustion_at) if pred else None,
                    "exhaustion_probability_before_reset": pred.exhaustion_probability_before_reset if pred else None,
                    "will_reset_before_exhaustion": pred.will_reset_before_exhaustion if pred else None,
                    "risk_level": pred.risk_level if pred else "unknown",
                    "confidence_level": pred.confidence_level if pred else "low",
                    "confidence_score": pred.confidence_score if pred else 0.0,
                }
            )
        return cards


@router.get("/api/charts/evolution")
def get_evolution_chart(
    request: Request,
    hours: int = 24,
    _user: str = Depends(require_dashboard_auth),
) -> dict:
    session_factory = _get_session_factory(request)
    since = datetime.now(timezone.utc) - timedelta(hours=max(1, min(168, hours)))
    with session_factory() as session:
        repo = PredictorRepository(session)
        latest = repo.get_latest_snapshots_per_window()
        series = []
        for snap in latest:
            window_snaps = repo.get_snapshots_for_window(snap.account_id, snap.quota_type, since=since)
            label = f"{snap.account.account_name if snap.account else snap.account_id} ({snap.quota_type})"
            series.append(
                {
                    "label": label,
                    "data_quality": snap.data_quality,
                    "points": [
                        {
                            "t": _iso(s.captured_at),
                            "used_percent": s.used_percent,
                            "used_amount": s.used_amount,
                        }
                        for s in window_snaps
                        if s.used_percent is not None or s.used_amount is not None
                    ],
                }
            )
        return {"series": series}


@router.get("/api/charts/comparison")
def get_comparison_chart(
    request: Request,
    _user: str = Depends(require_dashboard_auth),
) -> dict:
    cards = get_provider_cards(request, _user)
    return {
        "items": [
            {
                "label": f"{c['account_name']} ({c['quota_type']})",
                "account_name": c["account_name"],
                "account_identifier": c["account_identifier"],
                "quota_type": c["quota_type"],
                "provider": c["provider"],
                "used_percent": c["used_percent"],
                "remaining_percent": c["remaining_percent"],
                "used_amount": c["used_amount"],
                "estimated_hours_remaining": c["estimated_hours_remaining"],
                "data_quality": c["data_quality"],
            }
            for c in cards
        ]
    }


@router.get("/api/charts/temporal")
def get_temporal_charts(
    request: Request,
    _user: str = Depends(require_dashboard_auth),
) -> dict:
    settings: Settings = request.app.state.settings
    session_factory = _get_session_factory(request)
    with session_factory() as session:
        repo = PredictorRepository(session)
        latest = repo.get_latest_snapshots_per_window()
        hourly_agg: dict[int, list[float]] = {h: [] for h in range(24)}
        weekday_agg: dict[int, list[float]] = {d: [] for d in range(7)}

        for snap in latest:
            snaps = repo.get_snapshots_for_window(snap.account_id, snap.quota_type)
            metrics = analyze_consumption(snaps, tz_name=settings.timezone)
            for h, val in metrics.hourly_pattern.items():
                hourly_agg[h].append(val)
            for d, val in metrics.weekday_pattern.items():
                weekday_agg[d].append(val)

        return {
            "hourly": [
                {"hour": h, "rate_per_hour": round(sum(vals) / len(vals), 3) if vals else 0.0}
                for h, vals in hourly_agg.items()
            ],
            "weekday": [
                {"weekday": d, "rate_per_hour": round(sum(vals) / len(vals), 3) if vals else 0.0}
                for d, vals in weekday_agg.items()
            ],
        }


@router.get("/api/charts/accuracy")
def get_accuracy_chart(
    request: Request,
    _user: str = Depends(require_dashboard_auth),
) -> dict:
    session_factory = _get_session_factory(request)
    with session_factory() as session:
        repo = PredictorRepository(session)
        evals = repo.get_recent_evaluations(limit=30)
        return {
            "items": [
                {
                    "evaluated_at": _iso(e.evaluated_at),
                    "quota_type": e.quota_type,
                    "predicted_consumption": e.predicted_consumption,
                    "observed_consumption": e.observed_consumption,
                    "absolute_error": e.absolute_error,
                    "percentage_error": e.percentage_error,
                }
                for e in reversed(evals)
            ]
        }


@router.get("/api/risk-ranking")
def get_risk_ranking(
    request: Request,
    _user: str = Depends(require_dashboard_auth),
) -> list[dict]:
    session_factory = _get_session_factory(request)
    with session_factory() as session:
        repo = PredictorRepository(session)
        ranked = build_risk_ranking(repo.get_latest_predictions())
        return [
            {
                "account_id": p.account_id,
                "account_name": p.account.account_name if p.account else f"Conta #{p.account_id}",
                "provider": p.account.provider.provider_name if p.account and p.account.provider else "generic",
                "quota_type": p.quota_type,
                "risk_level": p.risk_level,
                "estimated_hours_remaining": p.estimated_hours_remaining,
                "exhaustion_probability_before_reset": p.exhaustion_probability_before_reset,
                "will_reset_before_exhaustion": p.will_reset_before_exhaustion,
                "confidence_level": p.confidence_level,
                "data_quality": p.data_quality,
            }
            for p in ranked
        ]


@router.get("/api/recommendations")
def get_recommendations(
    request: Request,
    _user: str = Depends(require_dashboard_auth),
) -> list[dict]:
    session_factory = _get_session_factory(request)
    with session_factory() as session:
        repo = PredictorRepository(session)
        recs = build_recommendations(repo.get_latest_predictions())
        return [
            {
                "severity": r.severity,
                "provider": r.provider,
                "account_name": r.account_name,
                "quota_type": r.quota_type,
                "message": r.message,
            }
            for r in recs
        ]


@router.get("/api/collection-logs")
def get_collection_logs(
    request: Request,
    _user: str = Depends(require_dashboard_auth),
) -> list[dict]:
    session_factory = _get_session_factory(request)
    with session_factory() as session:
        repo = PredictorRepository(session)
        logs = repo.get_recent_collection_logs(limit=30)
        return [
            {
                "endpoint": log.endpoint,
                "status": log.status,
                "error_message": log.error_message,
                "execution_time": log.execution_time,
                "created_at": _iso(log.created_at),
            }
            for log in logs
        ]


@router.post("/api/admin/collect")
async def trigger_collection(
    request: Request,
    _user: str = Depends(require_dashboard_auth),
) -> dict:
    """Trigger an immediate read-only collection and forecasting cycle."""
    settings: Settings = request.app.state.settings
    session_factory = _get_session_factory(request)
    col_stats = await run_collection_cycle(settings, session_factory, include_history=True)
    pred_count = run_forecasting_cycle(settings, session_factory)
    return {
        "status": "ok",
        "collected": col_stats,
        "predictions_updated": pred_count,
    }
