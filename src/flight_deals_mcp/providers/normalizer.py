"""将外部航班数据源响应转换为领域模型。"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import urlparse

from pydantic import ValidationError

from flight_deals_mcp.domain.models import (
    FlightOption,
    FlightSearchQuery,
    FlightSegment,
    StrategyType,
)

FLYAI_DATETIME_FORMAT = "%Y-%m-%d %H:%M:%S"
FLYAI_TIMEZONE = timezone(timedelta(hours=8), name="Asia/Shanghai")
_CENT = Decimal("0.01")
_REQUIRED_SEGMENT_FIELDS = (
    "depCityName",
    "depStationCode",
    "depDateTime",
    "arrCityName",
    "arrStationCode",
    "arrDateTime",
    "marketingTransportName",
    "marketingTransportNo",
)


def _payload_error(detail: str) -> ValueError:
    """创建带有数据源上下文的载荷错误。"""
    return ValueError(f"FlyAI payload invalid: {detail}")


def _require_mapping(value: object, field_name: str) -> dict:
    """确认 FlyAI 对象字段仍是 JSON 对象。"""
    if not isinstance(value, dict):
        raise _payload_error(f"{field_name} must be an object")
    return value


def _require_list(value: object, field_name: str) -> list:
    """确认 FlyAI 数组字段仍是 JSON 数组。"""
    if not isinstance(value, list):
        raise _payload_error(f"{field_name} must be a list")
    return value


def _require_non_empty_string(value: object, field_name: str) -> str:
    """确认需要被保留的 FlyAI 字符串字段存在且非空。"""
    if not isinstance(value, str) or not value.strip():
        raise _payload_error(f"{field_name} must be a non-empty string")
    return value


def _require_aware_observed_at(observed_at: datetime | None) -> datetime:
    """生成或校验带时区的报价观测时间。"""
    if observed_at is None:
        return datetime.now().astimezone()
    if observed_at.tzinfo is None or observed_at.utcoffset() is None:
        raise ValueError("observed_at must be timezone-aware")
    return observed_at


def _parse_price(value: object) -> Decimal:
    """解析 FlyAI 票价并拒绝无法表达为十进制金额的数据。"""
    if isinstance(value, bool) or not isinstance(value, str | int | float | Decimal):
        raise _payload_error("ticketPrice must be a decimal number")
    try:
        price = Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise _payload_error("ticketPrice must be a decimal number") from error
    if not price.is_finite():
        raise _payload_error("ticketPrice must be finite")
    try:
        price_in_cents = price.quantize(_CENT)
    except InvalidOperation as error:
        raise _payload_error("ticketPrice cannot be represented in cents") from error
    if price_in_cents < 0:
        raise _payload_error("ticketPrice must not be negative")
    if price != price_in_cents:
        raise _payload_error("ticketPrice must not have more than two decimal places")
    return price_in_cents


def _parse_duration(value: object) -> int:
    """解析 FlyAI 总时长并拒绝非正整数。"""
    if isinstance(value, bool) or not isinstance(value, str | int):
        raise _payload_error("totalDuration must be an integer")
    try:
        duration = int(value)
    except ValueError as error:
        raise _payload_error("totalDuration must be an integer") from error
    if duration <= 0:
        raise _payload_error("totalDuration must be positive")
    return duration


def _parse_flyai_datetime(value: object, field_name: str) -> datetime:
    """解析 FlyAI 无时区时间字符串并明确按北京时间标注。"""
    raw_datetime = _require_non_empty_string(value, field_name)
    try:
        return datetime.strptime(raw_datetime, FLYAI_DATETIME_FORMAT).replace(
            tzinfo=FLYAI_TIMEZONE
        )
    except ValueError as error:
        raise _payload_error(f"{field_name} has an invalid datetime") from error


def _parse_purchase_url(value: object) -> str:
    """校验可传入领域模型的 HTTPS 购买链接。"""
    jump_url = _require_non_empty_string(value, "jumpUrl")
    parsed_url = urlparse(jump_url)
    if parsed_url.scheme != "https" or not parsed_url.netloc:
        raise _payload_error("jumpUrl must be an absolute HTTPS URL")
    return jump_url


def _segments_from_item(item: dict) -> list[FlightSegment]:
    """展开一条 FlyAI 报价中的全部航段，并验证每层结构。"""
    journeys = _require_list(item.get("journeys"), "journeys")
    if not journeys:
        raise _payload_error("journeys must not be empty")

    segments: list[FlightSegment] = []
    for journey_index, journey_value in enumerate(journeys):
        journey = _require_mapping(journey_value, f"journeys[{journey_index}]")
        raw_segments = _require_list(
            journey.get("segments"), f"journeys[{journey_index}].segments"
        )
        if not raw_segments:
            raise _payload_error(f"journeys[{journey_index}].segments must not be empty")
        for segment_index, raw_value in enumerate(raw_segments):
            raw = _require_mapping(
                raw_value, f"journeys[{journey_index}].segments[{segment_index}]"
            )
            missing_fields = [field for field in _REQUIRED_SEGMENT_FIELDS if field not in raw]
            if missing_fields:
                raise _payload_error(
                    f"journeys[{journey_index}].segments[{segment_index}] missing "
                    f"{', '.join(missing_fields)}"
                )
            # FlyAI 时间没有偏移信息；国内航班统一按北京时间解释，避免跨源比较混入 naive 时间。
            segments.append(
                FlightSegment(
                    origin_city=_require_non_empty_string(raw["depCityName"], "depCityName"),
                    origin_airport=_require_non_empty_string(
                        raw["depStationCode"], "depStationCode"
                    ),
                    destination_city=_require_non_empty_string(
                        raw["arrCityName"], "arrCityName"
                    ),
                    destination_airport=_require_non_empty_string(
                        raw["arrStationCode"], "arrStationCode"
                    ),
                    departure_at=_parse_flyai_datetime(raw["depDateTime"], "depDateTime"),
                    arrival_at=_parse_flyai_datetime(raw["arrDateTime"], "arrDateTime"),
                    airline=_require_non_empty_string(
                        raw["marketingTransportName"], "marketingTransportName"
                    ),
                    flight_number=_require_non_empty_string(
                        raw["marketingTransportNo"], "marketingTransportNo"
                    ),
                    cabin=_require_non_empty_string(raw.get("seatClassName", "经济舱"), "seatClassName"),
                )
            )
    return segments


def _validate_official_segment_chain(
    segments: list[FlightSegment], query: FlightSearchQuery
) -> bool:
    """校验官方报价航段链，并返回是否需要同城换机场。"""
    # 官方联程应完整表达同一趟搜索：错配不能作为可售官方报价返回给后续比较逻辑。
    if segments[0].origin_city != query.origin_city:
        raise _payload_error("first segment origin city does not match query")
    if segments[-1].destination_city != query.destination_city:
        raise _payload_error("last segment destination city does not match query")
    if segments[0].departure_at.date() != query.departure_date:
        raise _payload_error("first segment departure date does not match query")
    if query.direct_only and len(segments) != 1:
        raise _payload_error("direct_only query must have exactly one segment")
    if query.transfer_city is not None:
        # 指定中转城市是结果约束；只把非末段落地城市视作实际连接点。
        if len(segments) < 2:
            raise _payload_error("transfer_city requires at least two segments")
        intermediate_cities = {segment.destination_city for segment in segments[:-1]}
        if query.transfer_city not in intermediate_cities:
            raise _payload_error("transfer_city does not appear in the segment chain")

    requires_airport_change = False
    for index, segment in enumerate(segments):
        if segment.arrival_at <= segment.departure_at:
            raise _payload_error(f"segment {index} arrival must be after departure")
        if index == 0:
            continue
        previous_segment = segments[index - 1]
        if previous_segment.destination_city != segment.origin_city:
            raise _payload_error(f"segment {index} is not connected to previous segment")
        # 城市连续但机场不同仍是可售联程；显式标记后由后续风险与行李逻辑决策。
        if previous_segment.destination_airport != segment.origin_airport:
            requires_airport_change = True
        if segment.departure_at < previous_segment.arrival_at:
            raise _payload_error(f"segment {index} departs before previous arrival")
    return requires_airport_change


def _compute_duration_from_segments(segments: list[FlightSegment]) -> int:
    """由有序航段起降时间计算总耗时。"""
    if not segments:
        raise _payload_error("segments must not be empty for duration")
    duration = int(
        (segments[-1].arrival_at - segments[0].departure_at).total_seconds() // 60
    )
    if duration <= 0:
        raise _payload_error("computed duration must be positive")
    return duration


def _resolve_duration(
    segments: list[FlightSegment],
    upstream_duration: object | None,
) -> int:
    """优先使用航段计算耗时，并与上游 totalDuration 做一致性校验。"""
    computed = _compute_duration_from_segments(segments)
    if upstream_duration is None:
        return computed
    reported = _parse_duration(upstream_duration)
    if abs(reported - computed) > 30:
        raise _payload_error("totalDuration conflicts with segment times")
    return computed


def _option_id(segments: list[FlightSegment], price: Decimal) -> str:
    """基于航段身份和以分规范化后的价格生成稳定报价标识。"""
    identity = "|".join(
        f"{segment.flight_number}:{segment.departure_at.isoformat()}" for segment in segments
    )
    price_in_fen = int((price.quantize(_CENT) * 100).to_integral_value())
    return hashlib.sha256(f"{identity}|{price_in_fen}".encode()).hexdigest()[:16]


def normalize_flyai(
    payload: dict,
    query: FlightSearchQuery,
    *,
    observed_at: datetime | None = None,
) -> list[FlightOption]:
    """将 FlyAI 响应转换为稳定领域模型，损坏载荷会产生带来源上下文的异常。"""
    response = _require_mapping(payload, "response")
    if response.get("status") != 0:
        raise ValueError(f"FlyAI returned failure: {response.get('message')}")

    observed_at = _require_aware_observed_at(observed_at)
    data = _require_mapping(response.get("data"), "data")
    items = _require_list(data.get("itemList"), "data.itemList")
    options: list[FlightOption] = []
    for item_index, item_value in enumerate(items):
        item = _require_mapping(item_value, f"data.itemList[{item_index}]")
        try:
            segments = _segments_from_item(item)
            price = _parse_price(item.get("ticketPrice"))
            purchase_url = _parse_purchase_url(item.get("jumpUrl"))
            requires_airport_change = _validate_official_segment_chain(segments, query)
            duration = _resolve_duration(segments, item.get("totalDuration"))
            options.append(
                FlightOption(
                    option_id=_option_id(segments, price),
                    strategy_type=StrategyType.OFFICIAL,
                    true_destination=query.destination_city,
                    ticketed_destination=segments[-1].destination_city,
                    segments=segments,
                    total_price_cny=price,
                    total_duration_minutes=duration,
                    requires_airport_change=requires_airport_change,
                    purchase_links=[purchase_url],
                    observed_at=observed_at,
                )
            )
        except ValidationError as error:
            raise _payload_error(f"data.itemList[{item_index}] failed validation") from error
    return options
