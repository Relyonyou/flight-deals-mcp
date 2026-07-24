from __future__ import annotations

from decimal import Decimal

from flight_deals_mcp.domain.models import (
    FlightOption,
    RiskLevel,
    RiskPreference,
    SearchRequest,
    StrategyType,
)

TIME_PENALTY_PER_HOUR = Decimal(20)
AIRPORT_CHANGE_PENALTY = Decimal(80)
HIDDEN_CITY_PENALTY = Decimal(300)
SELF_TRANSFER_PENALTY = {
    RiskPreference.CONSERVATIVE: Decimal(200),
    RiskPreference.BALANCED: Decimal(100),
    RiskPreference.EXPLORATORY: Decimal(50),
}
RISK_ORDER = {
    RiskLevel.LOW: 0,
    RiskLevel.MEDIUM: 1,
    RiskLevel.HIGH: 2,
}


def _score_option(
    option: FlightOption,
    baseline: FlightOption,
    request: SearchRequest,
) -> FlightOption:
    """依据真实基准价和明确罚分计算单个方案的可解释分值。"""
    saving = baseline.total_price_cny - option.total_price_cny
    extra_minutes = max(
        0,
        option.total_duration_minutes - baseline.total_duration_minutes,
    )
    penalty = (
        Decimal(extra_minutes) * TIME_PENALTY_PER_HOUR / Decimal(60)
    )
    if option.requires_airport_change:
        penalty += AIRPORT_CHANGE_PENALTY
    if option.strategy_type is StrategyType.SELF_TRANSFER:
        penalty += SELF_TRANSFER_PENALTY[request.risk_preference]
    if option.strategy_type is StrategyType.HIDDEN_CITY:
        penalty += HIDDEN_CITY_PENALTY
    return option.model_copy(
        update={
            "baseline_savings_cny": saving,
            "score": saving - penalty,
        }
    )


def rank_options(
    options: list[FlightOption],
    baseline: FlightOption,
    request: SearchRequest,
) -> list[FlightOption]:
    """用可解释分值确定性排序；分值用于比较，不代表真实货币损失。"""
    ranked = [
        _score_option(option, baseline, request)
        for option in options
    ]
    return sorted(
        ranked,
        key=lambda option: (
            RISK_ORDER[option.risk_level],
            -option.score,
            option.total_price_cny,
            option.total_duration_minutes,
            option.option_id,
        ),
    )
