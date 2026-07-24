"""生成数量受限且可复现的航线搜索候选。"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from importlib.resources import files

from flight_deals_mcp.domain.models import (
    FlightSearchQuery,
    RiskPreference,
    SearchRequest,
)

DEFAULT_HUBS = ["上海", "广州", "深圳", "成都", "重庆", "武汉", "西安", "南京"]
MAX_DATE_QUERIES = 3
MAX_SELF_TRANSFER_HUBS = 8
MAX_HIDDEN_CITY_QUERIES = 10

def _unique_bounded[T](values: list[T], limit: int) -> list[T]:
    """按输入顺序去重，并把候选数量限制在给定上限内。"""
    result: list[T] = []
    for value in values:
        if value not in result:
            result.append(value)
        if len(result) == limit:
            break
    return result


def _current_china_date() -> date:
    """返回固定 UTC+08:00 时区下的当前日期，供日期候选过滤使用。"""
    return datetime.now(timezone(timedelta(hours=8))).date()


class CandidateGenerator:
    """按固定预算生成候选，避免路线扩展造成查询数量爆炸。"""

    def __init__(self) -> None:
        """加载随包发布的保守静态城市与机场数据。"""
        data_dir = files("flight_deals_mcp.data")
        self.airports: dict[str, list[str]] = json.loads(
            data_dir.joinpath("airports.json").read_text(encoding="utf-8")
        )
        self.onward: dict[str, list[str]] = json.loads(
            data_dir.joinpath("onward_destinations.json").read_text(encoding="utf-8")
        )

    def _has_supported_endpoints(self, request: SearchRequest) -> bool:
        """确认出发地和目的地均在受支持的国内机场映射内。"""
        return (
            request.origin_city in self.airports
            and request.destination_city in self.airports
        )

    def date_queries(self, request: SearchRequest) -> list[FlightSearchQuery]:
        """按日期顺序生成最多三个普通搜索查询。"""
        if not self._has_supported_endpoints(request):
            return []

        today = _current_china_date()
        if request.departure_date < today:
            return []

        flex_days = min(request.date_flex_days, (MAX_DATE_QUERIES - 1) // 2)
        return [
            FlightSearchQuery(
                origin_city=request.origin_city,
                destination_city=request.destination_city,
                departure_date=request.departure_date + timedelta(days=offset),
            )
            for offset in range(-flex_days, flex_days + 1)
            if request.departure_date + timedelta(days=offset) >= today
        ]

    def self_transfer_hubs(self, request: SearchRequest) -> list[str]:
        """排除出发地和目的地后，返回最多八个自拼中转城市。"""
        if not self._has_supported_endpoints(request):
            return []

        # 枢纽候选只供后续任务拆成两张直达票查询，端点和重复城市没有搜索价值。
        eligible_hubs = [
            city
            for city in DEFAULT_HUBS
            if city not in {request.origin_city, request.destination_city}
        ]
        return _unique_bounded(eligible_hubs, MAX_SELF_TRANSFER_HUBS)

    def hidden_city_queries(self, request: SearchRequest) -> list[FlightSearchQuery]:
        """仅在探索模式且无托运行李时生成隐藏城市票面终点候选。"""
        if (
            not self._has_supported_endpoints(request)
            or request.departure_date < _current_china_date()
        ):
            return []
        if (
            request.risk_preference is not RiskPreference.EXPLORATORY
            or request.checked_baggage
        ):
            return []

        # 这些仅是待核验的票面终点；不在候选阶段推断其可售性或价格优势。
        destinations = _unique_bounded(
            [
                city
                for city in self.onward.get(request.destination_city, [])
                if city not in {request.origin_city, request.destination_city}
            ],
            MAX_HIDDEN_CITY_QUERIES,
        )
        return [
            FlightSearchQuery(
                origin_city=request.origin_city,
                destination_city=ticketed_destination,
                departure_date=request.departure_date,
                transfer_city=request.destination_city,
            )
            for ticketed_destination in destinations
        ]
