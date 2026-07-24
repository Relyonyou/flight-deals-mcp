from datetime import date
from decimal import Decimal

import pytest

from flight_deals_mcp.domain.models import (
    RiskPreference,
    SearchRequest,
    StrategyType,
)
from flight_deals_mcp.domain.ranking import rank_options


def _request(preference: RiskPreference = RiskPreference.BALANCED) -> SearchRequest:
    return SearchRequest(
        origin_city="北京",
        destination_city="杭州",
        departure_date=date(2026, 8, 12),
        risk_preference=preference,
    )


def test_ranker_applies_time_and_self_transfer_penalties(option_factory):
    baseline = option_factory.official(price="700", duration=120)
    cheaper_split = option_factory.self_transfer(price="500", duration=300)

    ranked = rank_options([baseline, cheaper_split], baseline, _request())

    assert ranked[0].strategy_type is StrategyType.OFFICIAL
    assert ranked[1].baseline_savings_cny == Decimal(200)
    assert ranked[1].score == Decimal(40)  # 200 saving - 60 time - 100 risk


@pytest.mark.parametrize(
    ("preference", "expected_score"),
    [
        (RiskPreference.CONSERVATIVE, Decimal(-60)),
        (RiskPreference.BALANCED, Decimal(40)),
        (RiskPreference.EXPLORATORY, Decimal(90)),
    ],
)
def test_ranker_uses_risk_preference_for_self_transfer_penalty(
    option_factory,
    preference,
    expected_score,
):
    baseline = option_factory.official(price="700", duration=120)
    split = option_factory.self_transfer(price="500", duration=300)

    ranked = rank_options([split], baseline, _request(preference))

    assert ranked[0].score == expected_score


def test_ranker_penalizes_airport_changes(option_factory):
    baseline = option_factory.official(price="700", duration=120)
    changed_airport = option_factory.official(price="600", duration=120).model_copy(
        update={"requires_airport_change": True}
    )

    ranked = rank_options([changed_airport], baseline, _request())

    assert ranked[0].baseline_savings_cny == Decimal(100)
    assert ranked[0].score == Decimal(20)


def test_ranker_penalizes_hidden_city(option_factory):
    baseline = option_factory.official(price="700", duration=120)
    hidden_city = option_factory.hidden_city().model_copy(
        update={"total_duration_minutes": 120}
    )

    ranked = rank_options([hidden_city], baseline, _request())

    assert ranked[0].baseline_savings_cny == Decimal(280)
    assert ranked[0].score == Decimal(-20)


def test_ranker_uses_true_baseline_even_for_a_more_expensive_option(option_factory):
    baseline = option_factory.official(price="700", duration=120)
    expensive = option_factory.official(price="750", duration=120)

    ranked = rank_options([expensive], baseline, _request())

    assert ranked[0].baseline_savings_cny == Decimal(-50)
    assert ranked[0].score == Decimal(-50)


def test_ranker_has_deterministic_option_id_tie_break(option_factory):
    baseline = option_factory.official(price="700", duration=120)
    alpha = option_factory.official(price="600", duration=120).model_copy(
        update={"option_id": "alpha"}
    )
    bravo = alpha.model_copy(update={"option_id": "bravo"})

    forward = rank_options([bravo, alpha], baseline, _request())
    reverse = rank_options([alpha, bravo], baseline, _request())

    assert [option.option_id for option in forward] == ["alpha", "bravo"]
    assert [option.option_id for option in reverse] == ["alpha", "bravo"]
