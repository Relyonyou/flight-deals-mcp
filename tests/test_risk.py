from datetime import date

import pytest

from flight_deals_mcp.domain.models import RiskLevel, RiskPreference, SearchRequest, StrategyType
from flight_deals_mcp.domain.risk import apply_risk


def _request(**updates) -> SearchRequest:
    values = {
        "origin_city": "北京",
        "destination_city": "杭州",
        "departure_date": date(2026, 8, 12),
    }
    values.update(updates)
    return SearchRequest(**values)


def test_risk_removes_an_option_over_the_duration_limit(option_factory):
    option = option_factory.official(price="700", duration=721)

    assert apply_risk(option, _request(max_duration_hours=12)) is None


def test_risk_keeps_an_option_at_the_duration_limit(option_factory):
    option = option_factory.official(price="700", duration=720)

    assert apply_risk(option, _request(max_duration_hours=12)) is option


def test_hidden_city_is_removed_when_checked_baggage(option_factory):
    option = option_factory.hidden_city()
    request = _request(
        checked_baggage=True,
        risk_preference=RiskPreference.EXPLORATORY,
    )

    assert apply_risk(option, request) is None


@pytest.mark.parametrize(
    "preference",
    [RiskPreference.CONSERVATIVE, RiskPreference.BALANCED],
)
def test_hidden_city_is_removed_without_exploratory_preference(
    option_factory,
    preference,
):
    assert (
        apply_risk(
            option_factory.hidden_city(),
            _request(risk_preference=preference),
        )
        is None
    )


def test_hidden_city_keeps_existing_and_all_required_warnings(option_factory):
    accepted = apply_risk(
        option_factory.hidden_city().model_copy(
            update={
                "risk_level": RiskLevel.LOW,
                "risk_reasons": [
                    "旧提示",
                    "航变可能绕过真实目的地",
                    "旧提示",
                ],
            }
        ),
        _request(risk_preference=RiskPreference.EXPLORATORY),
    )

    assert accepted is not None
    assert accepted.checked_baggage_compatible is False
    assert accepted.risk_level is RiskLevel.HIGH
    assert accepted.risk_reasons == [
        "旧提示",
        "航变可能绕过真实目的地",
        "未使用航段可能导致后续票联失效",
        "航司可能按实际行程重新计价",
        "托运行李可能运往票面目的地",
        "未乘坐航段能否退还部分税费取决于票规和渠道，不计入节省金额",
    ]


def test_date_flex_is_marked_medium_risk(option_factory):
    option = option_factory.official(price="600", duration=120).model_copy(
        update={"strategy_type": StrategyType.DATE_FLEX}
    )

    accepted = apply_risk(option, _request(risk_preference=RiskPreference.BALANCED))

    assert accepted is not None
    assert accepted.risk_level is RiskLevel.MEDIUM
    assert "日期" in accepted.risk_reasons[0]


def test_same_city_airport_is_marked_medium_risk(option_factory):
    option = option_factory.official(price="600", duration=120).model_copy(
        update={"strategy_type": StrategyType.SAME_CITY_AIRPORT}
    )

    accepted = apply_risk(option, _request(risk_preference=RiskPreference.BALANCED))

    assert accepted is not None
    assert accepted.risk_level is RiskLevel.MEDIUM
    assert "地面交通" in accepted.risk_reasons[0]
