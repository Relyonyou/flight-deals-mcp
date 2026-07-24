"""受限路线候选生成的行为测试。"""

import re
from datetime import date

import pytest

from flight_deals_mcp.domain.models import RiskPreference, SearchRequest
from flight_deals_mcp.route_engine import candidate_generator
from flight_deals_mcp.route_engine.candidate_generator import CandidateGenerator


def _request(**changes: object) -> SearchRequest:
    """返回可被各测试按需调整的基准搜索请求。"""
    values: dict[str, object] = {
        "origin_city": "北京",
        "destination_city": "杭州",
        "departure_date": date(2026, 8, 12),
    }
    values.update(changes)
    return SearchRequest(**values)


def test_date_flex_generates_previous_requested_and_next_day() -> None:
    """日期浮动按日期顺序生成前一天、当天和后一天。"""
    queries = CandidateGenerator().date_queries(_request(date_flex_days=1))

    assert [query.departure_date for query in queries] == [
        date(2026, 8, 11),
        date(2026, 8, 12),
        date(2026, 8, 13),
    ]
    assert len(queries) == 3


def test_airport_data_keeps_same_city_airports_together() -> None:
    """同城多机场数据保留北京的首都与大兴机场。"""
    assert CandidateGenerator().airports["北京"] == ["PEK", "PKX"]


def test_self_transfer_hubs_exclude_endpoints_deduplicate_and_stay_bounded(
    monkeypatch,
) -> None:
    """自拼枢纽排除端点、稳定去重，并最多生成八个城市。"""
    monkeypatch.setattr(
        "flight_deals_mcp.route_engine.candidate_generator.DEFAULT_HUBS",
        ["上海", "北京", "广州", "上海", "杭州", "深圳", "成都", "重庆", "武汉", "西安"],
    )

    hubs = CandidateGenerator().self_transfer_hubs(_request())

    assert hubs == ["上海", "广州", "深圳", "成都", "重庆", "武汉", "西安"]
    assert len(hubs) <= 8


def test_hidden_city_requires_exploratory_and_no_checked_baggage() -> None:
    """隐藏城市仅向无托运行李的探索型请求开放。"""
    generator = CandidateGenerator()
    exploratory = _request(risk_preference=RiskPreference.EXPLORATORY)

    assert generator.hidden_city_queries(_request()) == []
    assert generator.hidden_city_queries(
        exploratory.model_copy(update={"checked_baggage": True})
    ) == []
    assert 0 < len(generator.hidden_city_queries(exploratory)) <= 10


def test_hidden_city_queries_are_unique_bounded_and_exclude_origin() -> None:
    """隐藏城市只产生可供后续核验的唯一票面终点候选。"""
    generator = CandidateGenerator()
    generator.onward["杭州"] = [
        "武汉",
        "武汉",
        "北京",
        "广州",
        "深圳",
        "厦门",
        "重庆",
        "成都",
        "西安",
        "长沙",
        "昆明",
        "青岛",
    ]

    queries = generator.hidden_city_queries(
        _request(risk_preference=RiskPreference.EXPLORATORY)
    )

    assert [query.destination_city for query in queries] == [
        "武汉",
        "广州",
        "深圳",
        "厦门",
        "重庆",
        "成都",
        "西安",
        "长沙",
        "昆明",
        "青岛",
    ]
    assert all(query.transfer_city == "杭州" for query in queries)
    assert all(query.destination_city != "北京" for query in queries)
    assert len(queries) == 10


@pytest.mark.parametrize(
    ("field", "unknown_city"),
    [("origin_city", "东京"), ("destination_city", "东京")],
)
def test_all_generators_reject_unknown_endpoint(field: str, unknown_city: str) -> None:
    """任一端点不在国内机场映射时，不生成任何类型的查询。"""
    request = _request(
        **{field: unknown_city, "risk_preference": RiskPreference.EXPLORATORY}
    )
    generator = CandidateGenerator()

    assert generator.date_queries(request) == []
    assert generator.self_transfer_hubs(request) == []
    assert generator.hidden_city_queries(request) == []


def test_hidden_city_excludes_origin_and_true_destination() -> None:
    """隐藏城市候选不能退化为出发地或真实目的地的普通行程。"""
    generator = CandidateGenerator()
    generator.onward["杭州"] = ["杭州", "北京", "武汉"]

    queries = generator.hidden_city_queries(
        _request(risk_preference=RiskPreference.EXPLORATORY)
    )

    assert [query.destination_city for query in queries] == ["武汉"]


def test_date_queries_skip_past_dates_and_keep_today_and_future(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """日期浮动不生成过去日期，今天请求仍保留今天与明天。"""
    today = date(2026, 8, 12)
    monkeypatch.setattr(candidate_generator, "_current_china_date", lambda: today)
    generator = CandidateGenerator()

    assert generator.date_queries(_request(departure_date=date(2026, 8, 11))) == []
    assert generator.hidden_city_queries(
        _request(
            departure_date=date(2026, 8, 11),
            risk_preference=RiskPreference.EXPLORATORY,
        )
    ) == []
    assert [query.departure_date for query in generator.date_queries(_request(date_flex_days=1))] == [
        date(2026, 8, 12),
        date(2026, 8, 13),
    ]


def test_static_candidate_data_is_consistent_domestic_seed_data() -> None:
    """机场与后续目的地数据仅包含互相可解析的国内候选城市。"""
    generator = CandidateGenerator()

    for city, airports in generator.airports.items():
        assert city
        assert airports
        assert all(re.fullmatch(r"[A-Z]{3}", airport) for airport in airports)
        assert len(airports) == len(set(airports))

    for departure_city, destinations in generator.onward.items():
        assert departure_city in generator.airports
        assert destinations
        assert len(destinations) == len(set(destinations))
        assert departure_city not in destinations
        assert all(destination_city in generator.airports for destination_city in destinations)
