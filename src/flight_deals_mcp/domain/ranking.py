from __future__ import annotations

import json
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


def _option_fingerprint(option: FlightOption) -> str:
    """生成不受字段声明顺序和排名派生值影响的完整方案指纹。"""
    payload = option.model_dump(mode="json")
    payload.pop("baseline_savings_cny", None)
    payload.pop("score", None)
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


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
    """按真实基准价计算分值并确定性排序。

    价格保持 ``Decimal`` 精度，时间、换机场和策略风险分别罚分；函数返回
    新模型而不修改输入。前置排序键及 ``option_id`` 均碰撞时，以清除评分
    派生字段后的完整方案指纹收束顺序。
    """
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
            _option_fingerprint(option),
        ),
    )
