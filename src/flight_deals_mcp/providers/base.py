from __future__ import annotations

from collections.abc import Awaitable, Callable
from itertools import pairwise
from typing import Protocol

from flight_deals_mcp.domain.models import (
    FlightOption,
    FlightSearchQuery,
    FlightSegment,
    RiskLevel,
    StrategyType,
)

SELF_TRANSFER_RISK_REASONS = [
    "两张独立机票没有联程保护",
    "托运行李可能需要重新办理",
]
AIRPORT_CHANGE_RISK_REASON = "行程需要更换机场"


class FlightProvider(Protocol):
    """隔离实时航班数据源，使路线算法不依赖 FlyAI 实现。"""

    async def search(self, query: FlightSearchQuery) -> list[FlightOption]:
        """搜索符合单次查询约束的实时航班报价。"""
        raise NotImplementedError

    async def verify(self, option: FlightOption) -> FlightOption | None:
        """重新搜索并返回仍然可售的最新报价。"""
        raise NotImplementedError

    async def health_check(self) -> bool:
        """检查数据源是否具备服务条件。"""
        raise NotImplementedError


SearchCallable = Callable[
    [FlightSearchQuery],
    Awaitable[list[FlightOption]],
]


def _same_segment_identity(
    original: FlightSegment,
    candidate: FlightSegment,
) -> bool:
    """匹配稳定航段身份，允许同一出发日期内的时刻更新。"""
    return (
        candidate.flight_number == original.flight_number
        and candidate.origin_airport == original.origin_airport
        and candidate.destination_airport == original.destination_airport
        and candidate.cabin == original.cabin
        and candidate.departure_at.date() == original.departure_at.date()
    )


def _same_segment_sequence(
    original: FlightOption,
    candidate: FlightOption,
) -> bool:
    """确认候选报价逐段对应原始航段身份。"""
    return len(candidate.segments) == len(original.segments) and all(
        _same_segment_identity(original_segment, candidate_segment)
        for original_segment, candidate_segment in zip(
            original.segments,
            candidate.segments,
            strict=True,
        )
    )


async def verify_via_search(
    search: SearchCallable,
    option: FlightOption,
) -> FlightOption | None:
    """按原票结构重新搜索；自拼票必须分别核验每一张票。"""
    if option.strategy_type is StrategyType.SELF_TRANSFER:
        if not option.segments or option.ticket_count != len(option.segments):
            raise ValueError(
                "self-transfer verification requires one direct segment per ticket"
            )
        current_parts: list[FlightOption] = []
        for original_segment in option.segments:
            matches = await search(
                FlightSearchQuery(
                    origin_city=original_segment.origin_city,
                    destination_city=original_segment.destination_city,
                    departure_date=original_segment.departure_at.date(),
                    direct_only=True,
                )
            )
            identity_matches = [
                candidate
                for candidate in matches
                if len(candidate.segments) == 1
                and _same_segment_identity(
                    original_segment,
                    candidate.segments[0],
                )
            ]
            if len(identity_matches) != 1:
                return None
            current_parts.append(identity_matches[0])

        current_segments = [
            segment for part in current_parts for segment in part.segments
        ]
        for previous, current in pairwise(current_segments):
            if current.departure_at < previous.arrival_at:
                return None
        total_duration_minutes = int(
            (
                current_segments[-1].arrival_at
                - current_segments[0].departure_at
            ).total_seconds()
            // 60
        )
        requires_airport_change = any(
            previous.destination_airport != current.origin_airport
            for previous, current in pairwise(current_segments)
        )
        risk_reasons = [*SELF_TRANSFER_RISK_REASONS]
        if requires_airport_change:
            risk_reasons.append(AIRPORT_CHANGE_RISK_REASON)
        return option.model_copy(
            update={
                "segments": current_segments,
                "ticketed_destination": current_segments[-1].destination_city,
                "ticket_count": len(current_parts),
                "total_price_cny": sum(
                    (part.total_price_cny for part in current_parts),
                    start=option.total_price_cny * 0,
                ),
                "baseline_savings_cny": None,
                "total_duration_minutes": total_duration_minutes,
                "requires_airport_change": requires_airport_change,
                "risk_level": RiskLevel.MEDIUM,
                "risk_reasons": risk_reasons,
                "purchase_links": [
                    link for part in current_parts for link in part.purchase_links
                ],
                "observed_at": max(part.observed_at for part in current_parts),
                "score": None,
            }
        )

    if not option.segments:
        return None
    query = FlightSearchQuery(
        origin_city=option.segments[0].origin_city,
        destination_city=option.ticketed_destination,
        departure_date=option.segments[0].departure_at.date(),
        transfer_city=(
            option.true_destination
            if option.strategy_type is StrategyType.HIDDEN_CITY
            else None
        ),
    )
    matches = [
        candidate
        for candidate in await search(query)
        if _same_segment_sequence(option, candidate)
    ]
    if len(matches) != 1:
        return None
    update = {
        "option_id": option.option_id,
        "strategy_type": option.strategy_type,
        "true_destination": option.true_destination,
        "baseline_savings_cny": None,
        "score": None,
    }
    if option.strategy_type is StrategyType.HIDDEN_CITY:
        # 隐藏城市风险来自票务结构，不能被低风险的官方候选覆盖。
        update.update(
            risk_level=option.risk_level,
            risk_reasons=[*option.risk_reasons],
            checked_baggage_compatible=option.checked_baggage_compatible,
        )
    return matches[0].model_copy(update=update)
