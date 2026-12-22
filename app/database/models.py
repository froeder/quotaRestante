"""SQLAlchemy ORM models for OmniRoute Quota Predictor."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.engine import Base


def utcnow() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class Provider(Base):
    """AI provider connected to OmniRoute (e.g., anthropic, openai, google, copilot)."""

    __tablename__ = "providers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider_name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False, index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    accounts: Mapped[list["Account"]] = relationship("Account", back_populates="provider")


class Account(Base):
    """Individual provider account/connection monitored via OmniRoute."""

    __tablename__ = "accounts"
    __table_args__ = (
        UniqueConstraint("provider_id", "account_identifier", name="uq_provider_account_identifier"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider_id: Mapped[int] = mapped_column(ForeignKey("providers.id"), nullable=False, index=True)
    account_identifier: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    account_name: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    provider: Mapped["Provider"] = relationship("Provider", back_populates="accounts")
    quota_snapshots: Mapped[list["QuotaSnapshot"]] = relationship("QuotaSnapshot", back_populates="account")
    usage_events: Mapped[list["UsageEvent"]] = relationship("UsageEvent", back_populates="account")
    predictions: Mapped[list["Prediction"]] = relationship("Prediction", back_populates="account")


class QuotaSnapshot(Base):
    """Point-in-time snapshot of a specific quota window for an account."""

    __tablename__ = "quota_snapshots"
    __table_args__ = (
        Index("ix_snapshots_account_quota_captured", "account_id", "quota_type", "captured_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), nullable=False, index=True)
    quota_type: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    used_percent: Mapped[float | None] = mapped_column(Float, nullable=True)
    remaining_percent: Mapped[float | None] = mapped_column(Float, nullable=True)
    used_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    limit_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    reset_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)
    data_source: Mapped[str] = mapped_column(String(120), nullable=False)
    data_quality: Mapped[str] = mapped_column(String(60), nullable=False, default="unknown")

    account: Mapped["Account"] = relationship("Account", back_populates="quota_snapshots")


class UsageEvent(Base):
    """Individual usage/consumption event recorded from OmniRoute history or logs."""

    __tablename__ = "usage_events"
    __table_args__ = (
        Index("ix_usage_events_account_ts", "account_id", "timestamp"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    model: Mapped[str | None] = mapped_column(String(160), nullable=True)
    tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    request_status: Mapped[str] = mapped_column(String(60), nullable=False, default="success")
    external_event_id: Mapped[str | None] = mapped_column(String(255), unique=True, nullable=True)

    account: Mapped["Account"] = relationship("Account", back_populates="usage_events")


class Prediction(Base):
    """Preserved statistical forecast for an account and quota window."""

    __tablename__ = "predictions"
    __table_args__ = (
        Index("ix_predictions_account_quota_gen", "account_id", "quota_type", "generated_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), nullable=False, index=True)
    quota_type: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    predicted_exhaustion_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    estimated_hours_remaining: Mapped[float | None] = mapped_column(Float, nullable=True)
    estimated_consumption_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    optimistic_hours_remaining: Mapped[float | None] = mapped_column(Float, nullable=True)
    pessimistic_hours_remaining: Mapped[float | None] = mapped_column(Float, nullable=True)
    exhaustion_probability_before_reset: Mapped[float | None] = mapped_column(Float, nullable=True)
    estimated_percent_at_reset: Mapped[float | None] = mapped_column(Float, nullable=True)
    will_reset_before_exhaustion: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    risk_level: Mapped[str] = mapped_column(String(30), nullable=False, default="unknown")
    confidence_level: Mapped[str] = mapped_column(String(30), nullable=False, default="low")
    confidence_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    data_quality: Mapped[str] = mapped_column(String(60), nullable=False, default="unknown")
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)

    account: Mapped["Account"] = relationship("Account", back_populates="predictions")
    evaluation: Mapped["PredictionEvaluation | None"] = relationship(
        "PredictionEvaluation", back_populates="prediction", uselist=False
    )


class PredictionEvaluation(Base):
    """Comparison between a past prediction and observed consumption/exhaustion."""

    __tablename__ = "prediction_evaluations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    prediction_id: Mapped[int] = mapped_column(ForeignKey("predictions.id"), unique=True, nullable=False)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), nullable=False, index=True)
    quota_type: Mapped[str] = mapped_column(String(120), nullable=False)
    predicted_exhaustion_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    actual_exhaustion_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    predicted_consumption: Mapped[float | None] = mapped_column(Float, nullable=True)
    observed_consumption: Mapped[float | None] = mapped_column(Float, nullable=True)
    absolute_error: Mapped[float | None] = mapped_column(Float, nullable=True)
    percentage_error: Mapped[float | None] = mapped_column(Float, nullable=True)
    evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)

    prediction: Mapped["Prediction"] = relationship("Prediction", back_populates="evaluation")


class CollectionLog(Base):
    """Audit log of OmniRoute API collection attempts."""

    __tablename__ = "collection_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    endpoint: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(40), nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    execution_time: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)
