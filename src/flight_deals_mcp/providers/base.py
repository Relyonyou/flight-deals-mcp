from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Protocol

from flight_deals_mcp.domain.models import (
    FlightOption,
    FlightSearchQuery,
    StrategyType,
)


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


async def verify_via_search(
    search: SearchCallable,
    option: FlightOption,
) -> FlightOption | None:
    """按原票结构重新搜索；自拼票必须分别核验每一张票。"""
    if option.strategy_type is StrategyType.SELF_TRANSFER:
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
            current = next(
                (
                    candidate
                    for candidate in matches
                    if len(candidate.segments) == 1
                    and candidate.segments[0].flight_number
                    == original_segment.flight_number
                ),
                None,
            )
            if current is None:
                return None
            current_parts.append(current)
        return option.model_copy(
            update={
                "segments": [
                    segment
                    for part in current_parts
                    for segment in part.segments
                ],
                "total_price_cny": sum(
                    (part.total_price_cny for part in current_parts),
                    start=option.total_price_cny * 0,
                ),
                "purchase_links": [
                    link for part in current_parts for link in part.purchase_links
                ],
                "observed_at": max(part.observed_at for part in current_parts),
            }
        )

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
    matches = await search(query)
    numbers = [segment.flight_number for segment in option.segments]
    return next(
        (
            candidate.model_copy(
                update={
                    "option_id": option.option_id,
                    "strategy_type": option.strategy_type,
                    "true_destination": option.true_destination,
                }
            )
            for candidate in matches
            if [segment.flight_number for segment in candidate.segments] == numbers
        ),
        None,
    )
