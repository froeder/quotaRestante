"""Repository layer for persisting and querying quota, usage, and prediction data."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Sequence

from sqlalchemy import desc, select
from sqlalchemy.orm import Session, joinedload

from app.database.models import (
    Account,
    CollectionLog,
    Prediction,
    PredictionEvaluation,
    Provider,
    QuotaSnapshot,
    UsageEvent,
)


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class PredictorRepository:
    """Data access helpers with deduplication and historical preservation."""

    def __init__(self, session: Session):
        self.session = session

    def get_or_create_provider(self, provider_name: str) -> Provider:
        normalized = provider_name.strip().lower() or "generic"
        provider = self.session.execute(
            select(Provider).where(Provider.provider_name == normalized)
        ).scalar_one_or_none()
        if provider is None:
            provider = Provider(provider_name=normalized, enabled=True)
            self.session.add(provider)
            self.session.flush()
        return provider

    def get_or_create_account(
        self,
        provider: Provider,
        account_identifier: str,
        account_name: str | None = None,
    ) -> Account:
        ident = account_identifier.strip() or "default"
        clean_name = account_name.strip() if account_name and account_name.strip() else None

        account = self.session.execute(
            select(Account).where(
                Account.provider_id == provider.id,
                Account.account_identifier == ident,
            )
        ).scalar_one_or_none()
        if account is not None:
            if clean_name and (account.account_name == ident or clean_name != ident):
                account.account_name = clean_name
            return account

        # Avoid creating a duplicate under 'generic' if a real provider already owns this account_identifier
        if provider.provider_name == "generic":
            existing_real = self.session.execute(
                select(Account)
                .join(Provider, Account.provider_id == Provider.id)
                .where(Account.account_identifier == ident, Provider.provider_name != "generic")
                .limit(1)
            ).scalar_one_or_none()
            if existing_real is not None:
                if clean_name and existing_real.account_name == ident and clean_name != ident:
                    existing_real.account_name = clean_name
                return existing_real
        else:
            # If a 'generic' account already exists for this identifier, promote it to the real provider
            existing_generic = self.session.execute(
                select(Account)
                .join(Provider, Account.provider_id == Provider.id)
                .where(Account.account_identifier == ident, Provider.provider_name == "generic")
                .limit(1)
            ).scalar_one_or_none()
            if existing_generic is not None:
                existing_generic.provider_id = provider.id
                if clean_name and clean_name != ident:
                    existing_generic.account_name = clean_name
                self.session.flush()
                return existing_generic

        account = Account(
            provider_id=provider.id,
            account_identifier=ident,
            account_name=clean_name or ident,
            is_active=True,
        )
        self.session.add(account)
        self.session.flush()
        return account

    def deduplicate_generic_accounts(self) -> int:
        """Merge any existing duplicate 'generic' accounts into matching real-provider accounts."""
        generic_accounts = self.session.execute(
            select(Account)
            .join(Provider, Account.provider_id == Provider.id)
            .where(Provider.provider_name == "generic")
        ).scalars().all()
        merged = 0
        for gen_acc in generic_accounts:
            real_acc = self.session.execute(
                select(Account)
                .join(Provider, Account.provider_id == Provider.id)
                .where(
                    Account.account_identifier == gen_acc.account_identifier,
                    Provider.provider_name != "generic",
                )
                .limit(1)
            ).scalar_one_or_none()
            if real_acc is None:
                continue
            for snap in self.session.execute(select(QuotaSnapshot).where(QuotaSnapshot.account_id == gen_acc.id)).scalars().all():
                snap.account_id = real_acc.id
            for ev in self.session.execute(select(UsageEvent).where(UsageEvent.account_id == gen_acc.id)).scalars().all():
                ev.account_id = real_acc.id
            for pred in self.session.execute(select(Prediction).where(Prediction.account_id == gen_acc.id)).scalars().all():
                pred.account_id = real_acc.id
            for pe in self.session.execute(select(PredictionEvaluation).where(PredictionEvaluation.account_id == gen_acc.id)).scalars().all():
                pe.account_id = real_acc.id
            self.session.flush()
            self.session.delete(gen_acc)
            merged += 1
        if merged:
            self.session.flush()
        return merged

    def add_quota_snapshot_if_changed(
        self,
        account: Account,
        quota_type: str,
        used_percent: float | None,
        remaining_percent: float | None,
        used_amount: float | None,
        limit_amount: float | None,
        reset_at: datetime | None,
        captured_at: datetime,
        data_source: str,
        data_quality: str,
        min_interval_seconds: int = 30,
    ) -> QuotaSnapshot | None:
        """Store a quota snapshot, avoiding duplicate identical records within min_interval_seconds."""
        captured_utc = _ensure_utc(captured_at) or datetime.now(timezone.utc)
        reset_utc = _ensure_utc(reset_at)

        latest = self.session.execute(
            select(QuotaSnapshot)
            .where(
                QuotaSnapshot.account_id == account.id,
                QuotaSnapshot.quota_type == quota_type,
            )
            .order_by(desc(QuotaSnapshot.captured_at))
            .limit(1)
        ).scalar_one_or_none()

        if latest is not None:
            latest_ts = _ensure_utc(latest.captured_at)
            if latest_ts is not None:
                elapsed = (captured_utc - latest_ts).total_seconds()
                same_values = (
                    latest.used_percent == used_percent
                    and latest.remaining_percent == remaining_percent
                    and latest.used_amount == used_amount
                    and latest.limit_amount == limit_amount
                    and _ensure_utc(latest.reset_at) == reset_utc
                    and latest.data_quality == data_quality
                )
                if elapsed < min_interval_seconds and same_values:
                    return None

        snapshot = QuotaSnapshot(
            account_id=account.id,
            quota_type=quota_type,
            used_percent=used_percent,
            remaining_percent=remaining_percent,
            used_amount=used_amount,
            limit_amount=limit_amount,
            reset_at=reset_utc,
            captured_at=captured_utc,
            data_source=data_source,
            data_quality=data_quality,
        )
        self.session.add(snapshot)
        self.session.flush()
        return snapshot

    def add_usage_event_dedup(
        self,
        account: Account,
        provider_name: str,
        model: str | None,
        tokens: int,
        cost_usd: float | None,
        timestamp: datetime,
        request_status: str,
        external_event_id: str | None = None,
    ) -> UsageEvent | None:
        """Insert a usage event if not already recorded."""
        ts_utc = _ensure_utc(timestamp) or datetime.now(timezone.utc)
        if external_event_id:
            existing = self.session.execute(
                select(UsageEvent.id).where(UsageEvent.external_event_id == external_event_id)
            ).scalar_one_or_none()
            if existing is not None:
                return None

        event = UsageEvent(
            account_id=account.id,
            provider=provider_name,
            model=model,
            tokens=max(0, int(tokens)),
            cost_usd=cost_usd,
            timestamp=ts_utc,
            request_status=request_status,
            external_event_id=external_event_id,
        )
        self.session.add(event)
        return event

    def add_collection_log(
        self,
        endpoint: str,
        status: str,
        error_message: str | None,
        execution_time: float,
    ) -> CollectionLog:
        log = CollectionLog(
            endpoint=endpoint,
            status=status,
            error_message=error_message,
            execution_time=execution_time,
        )
        self.session.add(log)
        return log

    def list_accounts(self) -> Sequence[Account]:
        return self.session.execute(
            select(Account).options(joinedload(Account.provider)).order_by(Account.id)
        ).scalars().all()

    def list_providers(self) -> Sequence[Provider]:
        return self.session.execute(select(Provider).order_by(Provider.provider_name)).scalars().all()

    def get_latest_snapshots_per_window(self) -> list[QuotaSnapshot]:
        """Return the most recent snapshot for every (account_id, quota_type) pair."""
        all_snapshots = self.session.execute(
            select(QuotaSnapshot)
            .options(joinedload(QuotaSnapshot.account).joinedload(Account.provider))
            .order_by(desc(QuotaSnapshot.captured_at))
        ).scalars().all()
        seen: set[tuple[int, str]] = set()
        latest: list[QuotaSnapshot] = []
        for snap in all_snapshots:
            key = (snap.account_id, snap.quota_type)
            if key not in seen:
                seen.add(key)
                latest.append(snap)
        return latest

    def get_snapshots_for_window(
        self,
        account_id: int,
        quota_type: str,
        since: datetime | None = None,
    ) -> Sequence[QuotaSnapshot]:
        stmt = select(QuotaSnapshot).where(
            QuotaSnapshot.account_id == account_id,
            QuotaSnapshot.quota_type == quota_type,
        )
        if since is not None:
            stmt = stmt.where(QuotaSnapshot.captured_at >= _ensure_utc(since))
        stmt = stmt.order_by(QuotaSnapshot.captured_at.asc())
        return self.session.execute(stmt).scalars().all()

    def get_usage_events(
        self,
        account_id: int | None = None,
        since: datetime | None = None,
    ) -> Sequence[UsageEvent]:
        stmt = select(UsageEvent)
        if account_id is not None:
            stmt = stmt.where(UsageEvent.account_id == account_id)
        if since is not None:
            stmt = stmt.where(UsageEvent.timestamp >= _ensure_utc(since))
        stmt = stmt.order_by(UsageEvent.timestamp.asc())
        return self.session.execute(stmt).scalars().all()

    def add_prediction(self, prediction: Prediction) -> Prediction:
        self.session.add(prediction)
        return prediction

    def get_latest_predictions(self) -> list[Prediction]:
        rows = self.session.execute(
            select(Prediction)
            .options(joinedload(Prediction.account).joinedload(Account.provider))
            .order_by(desc(Prediction.generated_at))
        ).scalars().all()
        seen: set[tuple[int, str]] = set()
        latest: list[Prediction] = []
        for pred in rows:
            key = (pred.account_id, pred.quota_type)
            if key not in seen:
                seen.add(key)
                latest.append(pred)
        return latest

    def get_unevaluated_predictions(self, min_age_minutes: int = 30) -> Sequence[Prediction]:
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=min_age_minutes)
        evaluated_ids = select(PredictionEvaluation.prediction_id)
        return self.session.execute(
            select(Prediction)
            .where(
                Prediction.generated_at <= cutoff,
                ~Prediction.id.in_(evaluated_ids),
            )
            .order_by(Prediction.generated_at.asc())
        ).scalars().all()

    def get_recent_evaluations(self, limit: int = 50) -> Sequence[PredictionEvaluation]:
        return self.session.execute(
            select(PredictionEvaluation)
            .order_by(desc(PredictionEvaluation.evaluated_at))
            .limit(limit)
        ).scalars().all()

    def get_recent_collection_logs(self, limit: int = 30) -> Sequence[CollectionLog]:
        return self.session.execute(
            select(CollectionLog).order_by(desc(CollectionLog.created_at)).limit(limit)
        ).scalars().all()
