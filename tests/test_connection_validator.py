from datetime import timedelta
from decimal import Decimal

import pytest

from flight_deals_mcp.domain.models import RiskLevel, StrategyType
from flight_deals_mcp.route_engine.connection_validator import (
    combine_self_transfer,
)


def test_self_transfer_rejects_connection_under_150_minutes(option_factory):
    first = option_factory("北京", "武汉", "08:00", "10:00", "300")
    second = option_factory("武汉", "杭州", "12:29", "14:00", "200")

    assert combine_self_transfer(first, second) is None


def test_self_transfer_combines_connection_at_150_minutes(option_factory):
    first = option_factory("北京", "武汉", "08:00", "10:00", "300")
    second = option_factory("武汉", "杭州", "12:30", "14:00", "200")

    combined = combine_self_transfer(first, second)

    assert combined is not None
    assert combined.total_price_cny == Decimal(500)
    assert combined.total_duration_minutes == 360
    assert combined.ticket_count == 2
    assert combined.risk_level is RiskLevel.MEDIUM
    assert combined.risk_reasons == [
        "两张独立机票没有联程保护",
        "托运行李可能需要重新办理",
        "前序延误导致误机时，后序承运人通常不负责",
    ]
    assert combine_self_transfer(first, second).option_id == combined.option_id


def test_self_transfer_rejects_different_connection_cities(option_factory):
    first = option_factory("北京", "武汉", "08:00", "10:00", "300")
    second = option_factory("上海", "杭州", "13:00", "14:00", "200")

    assert combine_self_transfer(first, second) is None


@pytest.mark.parametrize("invalid_side", ["first", "second"])
@pytest.mark.parametrize("duration_minutes", [0, -1])
def test_self_transfer_rejects_zero_or_negative_segment_duration(
    option_factory,
    invalid_side,
    duration_minutes,
):
    first = option_factory("北京", "武汉", "08:00", "10:00", "300")
    second = option_factory("武汉", "杭州", "13:00", "14:30", "200")
    target = first if invalid_side == "first" else second
    segment = target.segments[0]
    invalid_segment = segment.model_copy(
        update={
            "arrival_at": segment.departure_at
            + timedelta(minutes=duration_minutes)
        }
    )
    if invalid_side == "first":
        first = first.model_copy(update={"segments": [invalid_segment]})
    else:
        second = second.model_copy(update={"segments": [invalid_segment]})

    assert combine_self_transfer(first, second) is None


def test_self_transfer_rejects_overlapping_segments(option_factory):
    first = option_factory("北京", "武汉", "08:00", "10:00", "300")
    second = option_factory("武汉", "杭州", "13:00", "14:30", "200")
    second_segment = second.segments[0].model_copy(
        update={
            "departure_at": first.segments[0].arrival_at,
            "arrival_at": first.segments[0].arrival_at + timedelta(hours=1),
        }
    )
    second = second.model_copy(update={"segments": [second_segment]})

    assert combine_self_transfer(first, second) is None


def test_self_transfer_rejects_non_positive_total_duration(option_factory):
    first = option_factory("北京", "武汉", "08:00", "10:00", "300")
    second = option_factory("武汉", "杭州", "12:30", "14:30", "200")
    second_segment = second.segments[0].model_copy(
        update={
            "arrival_at": first.segments[0].departure_at - timedelta(minutes=1)
        }
    )
    second = second.model_copy(update={"segments": [second_segment]})

    assert combine_self_transfer(first, second) is None


def test_self_transfer_rejects_degenerate_return_to_origin(option_factory):
    first = option_factory("北京", "武汉", "08:00", "10:00", "300")
    second = option_factory("武汉", "北京", "13:00", "15:00", "200")

    assert combine_self_transfer(first, second) is None


def test_self_transfer_applies_149_and_150_minute_threshold_across_midnight(
    option_factory,
):
    first = option_factory("北京", "武汉", "20:00", "23:30", "300")
    second = option_factory("武汉", "杭州", "02:00", "04:00", "200")
    second_segment = second.segments[0].model_copy(
        update={
            "departure_at": second.segments[0].departure_at + timedelta(days=1),
            "arrival_at": second.segments[0].arrival_at + timedelta(days=1),
        }
    )
    second = second.model_copy(update={"segments": [second_segment]})

    too_short_segment = second_segment.model_copy(
        update={"departure_at": second_segment.departure_at - timedelta(minutes=1)}
    )
    too_short = second.model_copy(update={"segments": [too_short_segment]})

    assert combine_self_transfer(first, too_short) is None
    assert combine_self_transfer(first, second) is not None


def test_airport_change_requires_at_least_240_minutes(option_factory):
    first = option_factory("北京", "武汉", "08:00", "10:00", "300")
    second = option_factory("武汉", "杭州", "13:59", "15:30", "200")
    second_segment = second.segments[0].model_copy(
        update={"origin_airport": "WUH-T2"}
    )
    second = second.model_copy(update={"segments": [second_segment]})

    assert combine_self_transfer(first, second) is None

    safe_segment = second_segment.model_copy(
        update={
            "departure_at": second_segment.departure_at.replace(
                hour=14, minute=0
            )
        }
    )
    safe_second = second.model_copy(update={"segments": [safe_segment]})
    combined = combine_self_transfer(first, safe_second)

    assert combined is not None
    assert combined.requires_airport_change is True
    assert combined.risk_reasons[-1] == "行程需要更换机场"


@pytest.mark.parametrize("invalid_side", ["first", "second"])
def test_self_transfer_rejects_a_ticket_with_multiple_segments(
    option_factory,
    invalid_side,
):
    first = option_factory("北京", "武汉", "08:00", "10:00", "300")
    second = option_factory("武汉", "杭州", "13:00", "14:30", "200")
    if invalid_side == "first":
        first = first.model_copy(update={"segments": [*first.segments, *first.segments]})
    else:
        second = second.model_copy(
            update={"segments": [*second.segments, *second.segments]}
        )

    assert combine_self_transfer(first, second) is None


@pytest.mark.parametrize("invalid_side", ["first", "second"])
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("strategy_type", StrategyType.DATE_FLEX),
        ("ticket_count", 2),
    ],
)
def test_self_transfer_rejects_non_official_single_ticket_quotes(
    option_factory,
    invalid_side,
    field,
    value,
):
    first = option_factory("北京", "武汉", "08:00", "10:00", "300")
    second = option_factory("武汉", "杭州", "13:00", "14:30", "200")
    if invalid_side == "first":
        first = first.model_copy(update={field: value})
    else:
        second = second.model_copy(update={field: value})

    assert combine_self_transfer(first, second) is None
