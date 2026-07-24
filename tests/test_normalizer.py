import json
from datetime import date
from pathlib import Path

from flight_deals_mcp.domain.models import FlightSearchQuery, StrategyType
from flight_deals_mcp.providers.normalizer import normalize_flyai


def test_normalize_flyai_direct_offer():
    payload = json.loads(
        Path("tests/fixtures/flyai_search_success.json").read_text(encoding="utf-8")
    )
    query = FlightSearchQuery(
        origin_city="北京",
        destination_city="杭州",
        departure_date=date(2026, 8, 12),
    )

    options = normalize_flyai(payload, query)

    assert len(options) == 1
    assert options[0].strategy_type is StrategyType.OFFICIAL
    assert options[0].total_price_cny == 350
    assert options[0].segments[0].flight_number == "JD5908"
    assert options[0].segments[0].departure_at.tzinfo is not None
    assert options[0].model_dump(mode="json")["purchase_links"] == [
        "https://a.feizhu.com/example"
    ]
