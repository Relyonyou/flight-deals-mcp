from __future__ import annotations

from flight_deals_mcp.domain.models import (
    FlightOption,
    RiskLevel,
    RiskPreference,
    SearchRequest,
    StrategyType,
)

HIDDEN_CITY_RISK_REASONS = [
    "航变可能绕过真实目的地",
    "未使用航段可能导致后续票联失效",
    "航司可能按实际行程重新计价",
    "托运行李可能运往票面目的地",
]


def apply_risk(
    option: FlightOption,
    request: SearchRequest,
) -> FlightOption | None:
    """按用户约束过滤方案，并完整标注不可省略的业务风险。"""
    if option.total_duration_minutes > request.max_duration_hours * 60:
        return None

    if option.strategy_type is StrategyType.HIDDEN_CITY:
        # 隐藏城市只面向明确接受高风险且不托运行李的探索型用户。
        if (
            request.checked_baggage
            or request.risk_preference is not RiskPreference.EXPLORATORY
        ):
            return None
        return option.model_copy(
            update={
                "checked_baggage_compatible": False,
                "risk_level": RiskLevel.HIGH,
                # 补齐固定提示，同时保留数据源已经提供的额外风险信息。
                "risk_reasons": list(
                    dict.fromkeys(
                        [*option.risk_reasons, *HIDDEN_CITY_RISK_REASONS]
                    )
                ),
            }
        )
    return option
