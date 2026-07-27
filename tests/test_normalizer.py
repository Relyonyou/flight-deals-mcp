import json
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from flight_deals_mcp.domain.models import (
    FlightOption,
    FlightSearchQuery,
    FlightSegment,
    StrategyType,
)
from flight_deals_mcp.providers.normalizer import normalize_flyai

FIXTURE_PATH = Path("tests/fixtures/flyai_search_success.json")
QUERY = FlightSearchQuery(
    origin_city="北京",
    destination_city="杭州",
    departure_date=date(2026, 8, 12),
)
AWARE_TIME = datetime(2026, 8, 1, 12, 0, tzinfo=UTC)


def load_success_payload() -> dict:
    """读取忠实保存的 FlyAI 成功响应 fixture。"""
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def add_connected_second_segment(payload: dict) -> None:
    """向成功 fixture 添加一段时间和城市均连续的后续航段。"""
    second_segment = deepcopy(payload["data"]["itemList"][0]["journeys"][0]["segments"][0])
    second_segment.update(
        {
            "depCityCode": "HGH",
            "depCityName": "杭州",
            "depStationCode": "HGH",
            "depDateTime": "2026-08-12 10:00:00",
            "arrCityCode": "CAN",
            "arrCityName": "广州",
            "arrStationCode": "CAN",
            "arrDateTime": "2026-08-12 12:20:00",
            "marketingTransportNo": "JD9999",
        }
    )
    payload["data"]["itemList"][0]["journeys"][0]["segments"].append(second_segment)
    first_segment = payload["data"]["itemList"][0]["journeys"][0]["segments"][0]
    last_segment = payload["data"]["itemList"][0]["journeys"][0]["segments"][-1]
    dep = datetime.strptime(
        first_segment["depDateTime"], "%Y-%m-%d %H:%M:%S"
    ).replace(tzinfo=UTC)
    arr = datetime.strptime(
        last_segment["arrDateTime"], "%Y-%m-%d %H:%M:%S"
    ).replace(tzinfo=UTC)
    payload["data"]["itemList"][0]["totalDuration"] = str(
        int((arr - dep).total_seconds() // 60)
    )


def test_normalize_flyai_direct_offer():
    options = normalize_flyai(load_success_payload(), QUERY, observed_at=AWARE_TIME)

    assert len(options) == 1
    assert options[0].strategy_type is StrategyType.OFFICIAL
    assert options[0].total_price_cny == 350
    assert options[0].segments[0].flight_number == "JD5908"
    assert options[0].segments[0].departure_at.utcoffset() == timedelta(hours=8)
    assert options[0].model_dump(mode="json")["purchase_links"] == [
        "https://a.feizhu.com/example"
    ]


def test_normalize_flyai_raises_for_upstream_failure():
    with pytest.raises(ValueError, match="FlyAI returned failure: unavailable"):
        normalize_flyai({"status": 1, "message": "unavailable"}, QUERY)


@pytest.mark.parametrize(
    "payload",
    [
        {"status": 0},
        {"status": 0, "data": {}},
        {"status": 0, "data": {"itemList": None}},
        {"status": 0, "data": {"itemList": {}}},
    ],
)
def test_normalize_flyai_rejects_missing_or_invalid_result_container(payload: dict):
    with pytest.raises(ValueError, match="FlyAI payload invalid"):
        normalize_flyai(payload, QUERY)


def test_normalize_flyai_allows_explicit_empty_item_list():
    assert normalize_flyai({"status": 0, "data": {"itemList": []}}, QUERY) == []


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("journeys",), []),
        (("journeys",), {}),
        (("journeys", 0, "segments"), []),
        (("journeys", 0, "segments"), {}),
        (("ticketPrice",), "not-a-decimal"),
        (("totalDuration",), "not-a-duration"),
        (("jumpUrl",), None),
    ],
)
def test_normalize_flyai_rejects_malformed_offer_fields(
    path: tuple[str | int, ...], value: object
):
    payload = load_success_payload()
    target: dict | list = payload["data"]["itemList"][0]
    for key in path[:-1]:
        target = target[key]  # type: ignore[index]
    target[path[-1]] = value  # type: ignore[index]

    with pytest.raises(ValueError, match="FlyAI payload invalid"):
        normalize_flyai(payload, QUERY)


def test_normalize_flyai_rejects_segment_missing_required_field():
    payload = load_success_payload()
    del payload["data"]["itemList"][0]["journeys"][0]["segments"][0]["depCityName"]

    with pytest.raises(ValueError, match="FlyAI payload invalid"):
        normalize_flyai(payload, QUERY)


def test_normalize_flyai_flattens_multiple_segments():
    payload = load_success_payload()
    add_connected_second_segment(payload)
    query = QUERY.model_copy(update={"destination_city": "广州"})

    options = normalize_flyai(payload, query, observed_at=AWARE_TIME)

    assert [segment.flight_number for segment in options[0].segments] == ["JD5908", "JD9999"]
    assert options[0].ticketed_destination == "广州"
    assert options[0].requires_airport_change is False


@pytest.mark.parametrize("price", ["350", "350.0", "350.00"])
def test_normalize_flyai_uses_same_option_id_for_equivalent_price_formats(price: str):
    equivalent_price_payload = load_success_payload()
    equivalent_price_payload["data"]["itemList"][0]["ticketPrice"] = price

    decimal_price_option = normalize_flyai(load_success_payload(), QUERY, observed_at=AWARE_TIME)[0]
    equivalent_price_option = normalize_flyai(
        equivalent_price_payload, QUERY, observed_at=AWARE_TIME
    )[0]

    assert equivalent_price_option.option_id == decimal_price_option.option_id


def test_normalize_flyai_rejects_price_with_more_than_two_decimal_places():
    payload = load_success_payload()
    payload["data"]["itemList"][0]["ticketPrice"] = "350.004"

    with pytest.raises(ValueError, match="FlyAI payload invalid.*ticketPrice"):
        normalize_flyai(payload, QUERY)


def test_normalize_flyai_rejects_negative_price():
    payload = load_success_payload()
    payload["data"]["itemList"][0]["ticketPrice"] = "-1.00"

    with pytest.raises(ValueError, match="FlyAI payload invalid.*ticketPrice"):
        normalize_flyai(payload, QUERY)


def test_normalize_flyai_rejects_extreme_finite_price_with_provider_context():
    payload = load_success_payload()
    payload["data"]["itemList"][0]["ticketPrice"] = f"{'9' * 100}.00"

    with pytest.raises(ValueError, match="FlyAI payload invalid.*ticketPrice"):
        normalize_flyai(payload, QUERY)


def test_normalize_flyai_rejects_first_segment_on_a_different_local_date():
    payload = load_success_payload()
    payload["data"]["itemList"][0]["journeys"][0]["segments"][0]["depDateTime"] = (
        "2026-08-13 07:25:00"
    )
    payload["data"]["itemList"][0]["journeys"][0]["segments"][0]["arrDateTime"] = (
        "2026-08-13 09:25:00"
    )

    with pytest.raises(ValueError, match="FlyAI payload invalid.*departure date"):
        normalize_flyai(payload, QUERY)


def test_normalize_flyai_rejects_multiple_segments_when_direct_only():
    payload = load_success_payload()
    add_connected_second_segment(payload)
    direct_query = QUERY.model_copy(update={"destination_city": "广州", "direct_only": True})

    with pytest.raises(ValueError, match="FlyAI payload invalid.*direct_only"):
        normalize_flyai(payload, direct_query)


def test_normalize_flyai_marks_same_city_airport_change():
    payload = load_success_payload()
    add_connected_second_segment(payload)
    payload["data"]["itemList"][0]["journeys"][0]["segments"][1]["depStationCode"] = (
        "HGH-T2"
    )

    option = normalize_flyai(
        payload,
        QUERY.model_copy(update={"destination_city": "广州"}),
        observed_at=AWARE_TIME,
    )[0]

    assert option.requires_airport_change is True


def test_normalize_flyai_accepts_requested_intermediate_transfer_city():
    payload = load_success_payload()
    add_connected_second_segment(payload)
    query = QUERY.model_copy(
        update={"destination_city": "广州", "transfer_city": "杭州"}
    )

    options = normalize_flyai(payload, query, observed_at=AWARE_TIME)

    assert len(options) == 1
    assert options[0].segments[0].destination_city == "杭州"


def test_normalize_flyai_rejects_unmatched_requested_transfer_city():
    payload = load_success_payload()
    add_connected_second_segment(payload)
    query = QUERY.model_copy(
        update={"destination_city": "广州", "transfer_city": "上海"}
    )

    with pytest.raises(ValueError, match="FlyAI payload invalid.*transfer_city"):
        normalize_flyai(payload, query)


def test_normalize_flyai_rejects_direct_offer_for_requested_transfer_city():
    query = QUERY.model_copy(update={"transfer_city": "杭州"})

    with pytest.raises(ValueError, match="FlyAI payload invalid.*transfer_city"):
        normalize_flyai(load_success_payload(), query)


def test_normalize_flyai_rejects_first_segment_origin_mismatch():
    payload = load_success_payload()
    payload["data"]["itemList"][0]["journeys"][0]["segments"][0]["depCityName"] = "上海"

    with pytest.raises(ValueError, match="FlyAI payload invalid.*origin city"):
        normalize_flyai(payload, QUERY)


def test_normalize_flyai_rejects_last_segment_destination_mismatch():
    payload = load_success_payload()
    payload["data"]["itemList"][0]["journeys"][0]["segments"][0]["arrCityName"] = "广州"

    with pytest.raises(ValueError, match="FlyAI payload invalid.*destination city"):
        normalize_flyai(payload, QUERY)


def test_normalize_flyai_rejects_disconnected_segments():
    payload = load_success_payload()
    add_connected_second_segment(payload)
    payload["data"]["itemList"][0]["journeys"][0]["segments"][1]["depCityName"] = "上海"

    with pytest.raises(ValueError, match="FlyAI payload invalid.*not connected"):
        normalize_flyai(payload, QUERY.model_copy(update={"destination_city": "广州"}))


def test_normalize_flyai_rejects_segment_with_inverted_times():
    payload = load_success_payload()
    payload["data"]["itemList"][0]["journeys"][0]["segments"][0]["arrDateTime"] = (
        "2026-08-12 07:00:00"
    )

    with pytest.raises(ValueError, match="FlyAI payload invalid.*arrival"):
        normalize_flyai(payload, QUERY)


def test_normalize_flyai_rejects_next_segment_departing_before_previous_arrival():
    payload = load_success_payload()
    add_connected_second_segment(payload)
    payload["data"]["itemList"][0]["journeys"][0]["segments"][1]["depDateTime"] = (
        "2026-08-12 08:00:00"
    )

    with pytest.raises(ValueError, match="FlyAI payload invalid.*before previous arrival"):
        normalize_flyai(payload, QUERY.model_copy(update={"destination_city": "广州"}))


def test_normalize_flyai_rejects_conflicting_total_duration():
    payload = load_success_payload()
    payload["data"]["itemList"][0]["totalDuration"] = "999"

    with pytest.raises(ValueError, match="totalDuration conflicts with segment times"):
        normalize_flyai(payload, QUERY, observed_at=AWARE_TIME)


def test_normalize_flyai_rejects_naive_observed_at_even_with_no_results():
    with pytest.raises(ValueError, match="observed_at must be timezone-aware"):
        normalize_flyai(
            {"status": 0, "data": {"itemList": []}},
            QUERY,
            observed_at=datetime(2026, 8, 1, 12, 0),  # noqa: DTZ001
        )


@pytest.mark.parametrize("field_name", ["departure_at", "arrival_at"])
def test_flight_segment_rejects_naive_times(field_name: str):
    values = {
        "origin_city": "北京",
        "origin_airport": "PKX",
        "destination_city": "杭州",
        "destination_airport": "HGH",
        "departure_at": AWARE_TIME,
        "arrival_at": AWARE_TIME,
        "airline": "首都航空",
        "flight_number": "JD5908",
        "cabin": "经济舱",
    }
    values[field_name] = datetime(2026, 8, 1, 12, 0)  # noqa: DTZ001

    with pytest.raises(ValueError, match="timezone-aware"):
        FlightSegment(**values)


def test_flight_option_rejects_naive_observed_at():
    segment = normalize_flyai(load_success_payload(), QUERY, observed_at=AWARE_TIME)[0].segments[0]

    with pytest.raises(ValueError, match="timezone-aware"):
        FlightOption(
            option_id="option",
            strategy_type=StrategyType.OFFICIAL,
            true_destination="杭州",
            ticketed_destination="杭州",
            segments=[segment],
            total_price_cny=Decimal("350.00"),
            total_duration_minutes=120,
            purchase_links=["https://a.feizhu.com/example"],
            observed_at=datetime(2026, 8, 1, 12, 0),  # noqa: DTZ001
        )
