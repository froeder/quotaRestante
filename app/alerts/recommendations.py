"""Informative recommendations and risk ranking (strictly read-only)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from app.database.models import Prediction


@dataclass
class Recommendation:
    """Informative recommendation for the user (never modifies OmniRoute)."""

    severity: str  # critical | warning | info
    provider: str
    account_name: str
    quota_type: str
    message: str


def build_risk_ranking(predictions: Sequence[Prediction]) -> list[Prediction]:
    """Rank quota windows by exhaustion risk and probability before reset."""
    risk_order = {"critical": 0, "high": 1, "moderate": 2, "low": 3, "unknown": 4}
    return sorted(
        predictions,
        key=lambda p: (
            risk_order.get(p.risk_level, 4),
            -(p.exhaustion_probability_before_reset or 0.0),
            p.estimated_hours_remaining if p.estimated_hours_remaining is not None else 9999.0,
        ),
    )


def build_recommendations(predictions: Sequence[Prediction]) -> list[Recommendation]:
    """Generate informative recommendations from current predictions."""
    recs: list[Recommendation] = []
    ranked = build_risk_ranking(predictions)

    for pred in ranked:
        account_name = pred.account.account_name if pred.account else f"Conta #{pred.account_id}"
        provider = (
            pred.account.provider.provider_name
            if pred.account and pred.account.provider
            else "desconhecido"
        )

        if pred.risk_level in ("critical", "high"):
            if pred.will_reset_before_exhaustion is False:
                hrs = pred.estimated_hours_remaining
                hrs_txt = f"{hrs:.1f}h" if hrs is not None else "breve"
                recs.append(
                    Recommendation(
                        severity="critical" if pred.risk_level == "critical" else "warning",
                        provider=provider,
                        account_name=account_name,
                        quota_type=pred.quota_type,
                        message=(
                            f"A conta {account_name} ({provider} - {pred.quota_type}) apresenta "
                            f"consumo elevado e poderá atingir seu limite em ~{hrs_txt}, antes da renovação."
                        ),
                    )
                )
            else:
                recs.append(
                    Recommendation(
                        severity="warning",
                        provider=provider,
                        account_name=account_name,
                        quota_type=pred.quota_type,
                        message=(
                            f"A conta {account_name} ({provider} - {pred.quota_type}) está com "
                            f"consumo elevado, mas a janela deve renovar antes do esgotamento previsto."
                        ),
                    )
                )
        elif pred.risk_level == "low" and (pred.estimated_hours_remaining or 0) > 12:
            recs.append(
                Recommendation(
                    severity="info",
                    provider=provider,
                    account_name=account_name,
                    quota_type=pred.quota_type,
                    message=(
                        f"A conta {account_name} ({provider} - {pred.quota_type}) apresenta "
                        f"baixa utilização e possui maior disponibilidade estimada."
                    ),
                )
            )

        if pred.confidence_level == "low":
            recs.append(
                Recommendation(
                    severity="info",
                    provider=provider,
                    account_name=account_name,
                    quota_type=pred.quota_type,
                    message=(
                        f"A previsão para {account_name} ({pred.quota_type}) possui baixa confiança "
                        f"por falta de histórico suficiente."
                    ),
                )
            )

        if pred.data_quality != "real_quota":
            recs.append(
                Recommendation(
                    severity="info",
                    provider=provider,
                    account_name=account_name,
                    quota_type=pred.quota_type,
                    message=(
                        f"Os dados de {account_name} ({pred.quota_type}) são classificados como "
                        f"'{pred.data_quality}' (indicador indireto, não cota real de assinatura)."
                    ),
                )
            )

    return recs
