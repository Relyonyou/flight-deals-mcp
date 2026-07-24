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


def test_ranker_keeps_exact_fractional_time_and_price_calculation(option_factory):
    baseline = option_factory.official(price="700.25", duration=120)
    candidate = option_factory.official(price="600.15", duration=151)

    ranked = rank_options([candidate], baseline, _request())

    saving = Decimal("100.10")
    time_penalty = Decimal(31) * Decimal(20) / Decimal(60)
    assert ranked[0].baseline_savings_cny == saving
    assert ranked[0].score == saving - time_penalty


def test_ranker_does_not_modify_inputs(option_factory):
    baseline = option_factory.official(price="700", duration=120)
    candidate = option_factory.self_transfer(price="500", duration=300)
    baseline_before = baseline.model_dump()
    candidate_before = candidate.model_dump()

    rank_options([candidate], baseline, _request())

    assert baseline.model_dump() == baseline_before
    assert candidate.model_dump() == candidate_before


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


def test_ranker_uses_full_fingerprint_when_option_ids_collide(option_factory):
    baseline = option_factory.official(price="700", duration=120)
    alpha = option_factory.official(price="600", duration=120)
    alpha_segment = alpha.segments[0].model_copy(
        update={"flight_number": "AA100"}
    )
    alpha = alpha.model_copy(
        update={"option_id": "collision", "segments": [alpha_segment]}
    )
    bravo_segment = alpha_segment.model_copy(
        update={"flight_number": "ZZ100"}
    )
    bravo = alpha.model_copy(update={"segments": [bravo_segment]})

    forward = rank_options([bravo, alpha], baseline, _request())
    reverse = rank_options([alpha, bravo], baseline, _request())

    assert [
        option.segments[0].flight_number for option in forward
    ] == ["AA100", "ZZ100"]
    assert [
        option.segments[0].flight_number for option in reverse
    ] == ["AA100", "ZZ100"]
