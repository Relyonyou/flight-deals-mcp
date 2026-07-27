from __future__ import annotations

from flight_deals_mcp.domain.models import (
    FlightOption,
    RiskLevel,
    RiskPreference,
    SearchRequest,
    StrategyType,
)

DATE_FLEX_RISK_REASONS = [
    "出发日期与请求不同，需接受日期调整",
]
SAME_CITY_AIRPORT_RISK_REASONS = [
    "起降机场与基准不同，可能需要地面交通",
]
HIDDEN_CITY_RISK_REASONS = [
    "航变可能绕过真实目的地",
    "未使用航段可能导致后续票联失效",
    "航司可能按实际行程重新计价",
    "托运行李可能运往票面目的地",
    "未乘坐航段能否退还部分税费取决于票规和渠道，不计入节省金额",
]
SELF_TRANSFER_RISK_REASONS = [
    "两张独立机票没有联程保护",
    "托运行李可能需要重新办理",
    "前序延误导致误机时，后序承运人通常不负责",
]
AIRPORT_CHANGE_RISK_REASON = "行程需要更换机场"


def apply_risk(
    option: FlightOption,
    request: SearchRequest,
) -> FlightOption | None:
    """按用户时长与风险偏好过滤方案。

    隐藏城市仅向无托运行李的探索型请求开放；接受时强制标记高风险，
    稳定去重并保留已有提示，同时补齐全部不可省略的固定风险文案。
    """
    if option.total_duration_minutes > request.max_duration_hours * 60:
        return None

    if option.strategy_type is StrategyType.DATE_FLEX:
        return option.model_copy(
            update={
                "risk_level": RiskLevel.MEDIUM,
                "risk_reasons": list(
                    dict.fromkeys([*option.risk_reasons, *DATE_FLEX_RISK_REASONS])
                ),
            }
        )
    if option.strategy_type is StrategyType.SAME_CITY_AIRPORT:
        return option.model_copy(
            update={
                "risk_level": RiskLevel.MEDIUM,
                "risk_reasons": list(
                    dict.fromkeys(
                        [*option.risk_reasons, *SAME_CITY_AIRPORT_RISK_REASONS]
                    )
                ),
            }
        )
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
