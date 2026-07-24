"""将外部航班数据源响应转换为领域模型。"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from flight_deals_mcp.domain.models import (
    FlightOption,
    FlightSearchQuery,
    FlightSegment,
    StrategyType,
)

FLYAI_DATETIME_FORMAT = "%Y-%m-%d %H:%M:%S"
FLYAI_TIMEZONE = timezone(timedelta(hours=8), name="Asia/Shanghai")


def _option_id(segments: list[FlightSegment], price: Decimal) -> str:
    """基于航段身份和价格生成稳定的报价标识。"""
    identity = "|".join(
        f"{segment.flight_number}:{segment.departure_at.isoformat()}" for segment in segments
    )
    return hashlib.sha256(f"{identity}|{price}".encode()).hexdigest()[:16]


def normalize_flyai(
    payload: dict,
    query: FlightSearchQuery,
    *,
    observed_at: datetime | None = None,
) -> list[FlightOption]:
    """将 FlyAI 响应转换为稳定领域模型，失败响应不会伪装成空报价。"""
    # 非成功响应通常代表上游拒绝或查询失败；继续解析会把故障误报成无可售航班。
    if payload.get("status") != 0:
        raise ValueError(f"FlyAI returned failure: {payload.get('message')}")

    observed_at = observed_at or datetime.now().astimezone()
    options: list[FlightOption] = []
    for item in payload.get("data", {}).get("itemList", []):
        segments = [
            FlightSegment(
                origin_city=raw["depCityName"],
                origin_airport=raw["depStationCode"],
                destination_city=raw["arrCityName"],
                destination_airport=raw["arrStationCode"],
                # FlyAI 时间字符串不携带偏移；国内航班按北京时间解释，避免后续跨源比较混入 naive 时间。
                departure_at=datetime.strptime(
                    raw["depDateTime"], FLYAI_DATETIME_FORMAT
                ).replace(tzinfo=FLYAI_TIMEZONE),
                arrival_at=datetime.strptime(
                    raw["arrDateTime"], FLYAI_DATETIME_FORMAT
                ).replace(tzinfo=FLYAI_TIMEZONE),
                airline=raw["marketingTransportName"],
                flight_number=raw["marketingTransportNo"],
                cabin=raw.get("seatClassName", "经济舱"),
            )
            for journey in item["journeys"]
            for raw in journey["segments"]
        ]
        price = Decimal(item["ticketPrice"])
        options.append(
            FlightOption(
                option_id=_option_id(segments, price),
                strategy_type=StrategyType.OFFICIAL,
                true_destination=query.destination_city,
                ticketed_destination=segments[-1].destination_city,
                segments=segments,
                total_price_cny=price,
                total_duration_minutes=int(item["totalDuration"]),
                purchase_links=[item["jumpUrl"]],
                observed_at=observed_at,
            )
        )
    return options
