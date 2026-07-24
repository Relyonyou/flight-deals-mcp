from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from flight_deals_mcp.domain.models import (
    FlightOption,
    FlightSegment,
    RiskLevel,
    StrategyType,
)

CHINA_TIME = timezone(timedelta(hours=8))


class OptionFactory:
    """构造满足领域模型约束的测试航班方案。"""

    def __call__(
        self,
        origin: str,
        destination: str,
        departure_time: str,
        arrival_time: str,
        price: str,
    ) -> FlightOption:
        """构造一张仅含一个直达航段的官方报价。"""
        departure = datetime.fromisoformat(
            f"2026-08-12T{departure_time}:00"
        ).replace(tzinfo=CHINA_TIME)
        arrival_day = (
            date(2026, 8, 13)
            if arrival_time < departure_time
            else date(2026, 8, 12)
        )
        arrival = datetime.fromisoformat(
            f"{arrival_day.isoformat()}T{arrival_time}:00"
        ).replace(tzinfo=CHINA_TIME)
        segment = FlightSegment(
            origin_city=origin,
            origin_airport={
                "北京": "PKX",
                "武汉": "WUH",
                "上海": "SHA",
                "杭州": "HGH",
            }.get(origin, origin),
            destination_city=destination,
            destination_airport={
                "北京": "PKX",
                "武汉": "WUH",
                "上海": "SHA",
                "杭州": "HGH",
            }.get(destination, destination),
            departure_at=departure,
            arrival_at=arrival,
            airline="测试航司",
            flight_number=f"T{departure_time.replace(':', '')}",
            cabin="经济舱",
        )
        return FlightOption(
            option_id=f"{origin}-{destination}-{departure_time}",
            strategy_type=StrategyType.OFFICIAL,
            true_destination=destination,
            ticketed_destination=destination,
            segments=[segment],
            total_price_cny=Decimal(price),
            total_duration_minutes=int(
                (arrival - departure).total_seconds() / 60
            ),
            purchase_links=["https://example.com/buy"],
            observed_at=datetime.now(CHINA_TIME),
        )

    def official(self, *, price: str, duration: int) -> FlightOption:
        """构造指定价格与总时长的官方基准报价。"""
        option = self("北京", "杭州", "08:00", "10:00", price)
        return option.model_copy(update={"total_duration_minutes": duration})

    def self_transfer(self, *, price: str, duration: int) -> FlightOption:
        """构造用于排序测试的两票自中转方案。"""
        option = self("北京", "杭州", "08:00", "13:00", price)
        return option.model_copy(
            update={
                "strategy_type": StrategyType.SELF_TRANSFER,
                "risk_level": RiskLevel.MEDIUM,
                "total_duration_minutes": duration,
                "ticket_count": 2,
            }
        )

    def hidden_city(self) -> FlightOption:
        """构造在杭州下机、票面终点为武汉的隐藏城市方案。"""
        first = self("北京", "杭州", "08:00", "10:00", "420")
        second = self("杭州", "武汉", "13:00", "14:30", "0")
        return first.model_copy(
            update={
                "strategy_type": StrategyType.HIDDEN_CITY,
                "true_destination": "杭州",
                "ticketed_destination": "武汉",
                "segments": [*first.segments, *second.segments],
                "risk_level": RiskLevel.HIGH,
            }
        )


@pytest.fixture
def option_factory() -> OptionFactory:
    """提供可复用的测试航班方案工厂。"""
    return OptionFactory()
