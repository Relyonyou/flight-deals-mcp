from __future__ import annotations

import hashlib
from datetime import timedelta

from flight_deals_mcp.domain.models import FlightOption, RiskLevel, StrategyType
from flight_deals_mcp.domain.risk import (
    AIRPORT_CHANGE_RISK_REASON,
    SELF_TRANSFER_RISK_REASONS,
)

MIN_SELF_TRANSFER = timedelta(minutes=150)
MIN_AIRPORT_CHANGE = timedelta(minutes=240)


def _is_single_official_ticket(option: FlightOption) -> bool:
    """判断报价是否为恰含一个直达航段的一张官方机票。"""
    return (
        option.strategy_type is StrategyType.OFFICIAL
        and option.ticket_count == 1
        and len(option.segments) == 1
    )


def combine_self_transfer(
    first: FlightOption,
    second: FlightOption,
) -> FlightOption | None:
    """组合两张官方单票直达报价。

    任一票不是单航段、航段或总行程时序非正、城市不衔接、回到出发城市，
    或同机场/换机场衔接时间不足时返回 ``None``。
    """
    # MVP 的风险文案和后续逐票核验都依赖“一张票等于一个航段”。
    if not _is_single_official_ticket(first) or not _is_single_official_ticket(
        second
    ):
        return None

    first_segment = first.segments[0]
    second_segment = second.segments[0]
    if (
        first_segment.arrival_at <= first_segment.departure_at
        or second_segment.arrival_at <= second_segment.departure_at
    ):
        return None
    if first_segment.destination_city != second_segment.origin_city:
        return None
    if second_segment.destination_city == first_segment.origin_city:
        return None
    # 重叠或首尾相接也不构成可执行的自中转衔接。
    if second_segment.departure_at <= first_segment.arrival_at:
        return None
    if second_segment.arrival_at <= first_segment.departure_at:
        return None

    airport_change = (
        first_segment.destination_airport != second_segment.origin_airport
    )
    minimum = MIN_AIRPORT_CHANGE if airport_change else MIN_SELF_TRANSFER
    if second_segment.departure_at - first_segment.arrival_at < minimum:
        return None

    identity = (
        f"{first.option_id}|{first_segment.flight_number}|"
        f"{first_segment.departure_at.isoformat()}|{second.option_id}|"
        f"{second_segment.flight_number}|{second_segment.departure_at.isoformat()}"
    )
    risk_reasons = [*SELF_TRANSFER_RISK_REASONS]
    if airport_change:
        risk_reasons.append(AIRPORT_CHANGE_RISK_REASON)

    return FlightOption(
        option_id=hashlib.sha256(identity.encode()).hexdigest()[:16],
        strategy_type=StrategyType.SELF_TRANSFER,
        true_destination=second.true_destination,
        ticketed_destination=second.ticketed_destination,
        segments=[first_segment, second_segment],
        ticket_count=2,
        total_price_cny=first.total_price_cny + second.total_price_cny,
        total_duration_minutes=int(
            (
                second_segment.arrival_at - first_segment.departure_at
            ).total_seconds()
            // 60
        ),
        requires_airport_change=airport_change,
        checked_baggage_compatible=True,
        risk_level=RiskLevel.MEDIUM,
        risk_reasons=risk_reasons,
        purchase_links=[*first.purchase_links, *second.purchase_links],
        observed_at=max(first.observed_at, second.observed_at),
    )
