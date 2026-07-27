import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from flight_deals_mcp.domain.models import (
    FlightOption,
    FlightSearchResult,
    RiskLevel,
    SearchCoverage,
    SearchRequest,
    VerificationResult,
)
from flight_deals_mcp.services.verification_service import VerificationService
from flight_deals_mcp.storage.cache import SearchCache


class VerificationProvider:
    def __init__(self, current: FlightOption | None) -> None:
        self.current = current
        self.calls: list[FlightOption] = []

    async def search(self, query):
        return [] if self.current is None else [self.current]

    async def verify(self, option: FlightOption) -> FlightOption | None:
        self.calls.append(option)
        return self.current

    async def health_check(self) -> bool:
        return True


class FailingVerificationProvider(VerificationProvider):
    def __init__(self, error: BaseException) -> None:
        super().__init__(None)
        self.error = error

    async def verify(self, option: FlightOption) -> FlightOption | None:
        self.calls.append(option)
        raise self.error


async def make_snapshot(
    tmp_path,
    option: FlightOption,
    *,
    created_at: datetime | None = None,
) -> tuple[SearchCache, FlightSearchResult]:
    cache = SearchCache(tmp_path / "cache.db", ttl_seconds=1)
    request = SearchRequest(
        origin_city="北京",
        destination_city="杭州",
        departure_date="2026-08-12",
    )
    result = FlightSearchResult(
        search_id="search-1",
        coverage=SearchCoverage(completed=["baseline"]),
        baseline=option,
        options=[option],
        searched_at=datetime.now(UTC),
    )
    await cache.put_raw(
        result.search_id,
        request.model_dump_json(),
        result.model_dump_json(),
        created_at=created_at,
    )
    return cache, result


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("current_price", "expected_change", "recommendation_fragment"),
    [
        ("780", Decimal(80), "上涨"),
        ("620", Decimal(-80), "下降"),
        ("700", Decimal(0), "不变"),
    ],
)
async def test_verify_reports_exact_decimal_price_change(
    option_factory,
    tmp_path,
    current_price: str,
    expected_change: Decimal,
    recommendation_fragment: str,
):
    original = option_factory.official(price="700", duration=120)
    current = original.model_copy(
        update={
            "total_price_cny": Decimal(current_price),
            "purchase_links": ["https://latest.example/buy"],
        }
    )
    cache, snapshot = await make_snapshot(tmp_path, original)
    provider = VerificationProvider(current)

    result = await VerificationService(provider, cache).verify(
        snapshot.search_id, original.option_id
    )

    assert result.available is True
    assert result.old_price_cny == Decimal(700)
    assert result.current_price_cny == Decimal(current_price)
    assert result.price_change_cny == expected_change
    assert recommendation_fragment in result.recommendation
    assert [str(link) for link in result.purchase_links] == ["https://latest.example/buy"]
    assert result.verified_at.tzinfo is not None
    assert result.verified_at.utcoffset() == timedelta(0)
    assert provider.calls == [original]


@pytest.mark.asyncio
async def test_verify_reports_unavailable_without_purchase_link(option_factory, tmp_path):
    original = option_factory.official(price="700", duration=120)
    cache, snapshot = await make_snapshot(tmp_path, original)

    result = await VerificationService(VerificationProvider(None), cache).verify(
        snapshot.search_id, original.option_id
    )

    assert result.available is False
    assert result.current_price_cny is None
    assert result.price_change_cny is None
    assert result.purchase_links == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "segment_update",
    [
        {"departure_at": datetime(2026, 8, 12, 9, tzinfo=UTC)},
        {"origin_airport": "PEK"},
        {"cabin": "公务舱"},
    ],
)
async def test_verify_detects_material_segment_changes(option_factory, tmp_path, segment_update):
    original = option_factory.official(price="700", duration=120)
    changed_segment = original.segments[0].model_copy(update=segment_update)
    current = original.model_copy(update={"segments": [changed_segment]})
    cache, snapshot = await make_snapshot(tmp_path, original)

    result = await VerificationService(VerificationProvider(current), cache).verify(
        snapshot.search_id, original.option_id
    )

    assert result.segments_changed is True
    assert "重新比较" in result.recommendation


@pytest.mark.asyncio
async def test_verify_detects_segment_count_change(option_factory, tmp_path):
    original = option_factory.official(price="700", duration=120)
    current = original.model_copy(update={"segments": [*original.segments, original.segments[0]]})
    cache, snapshot = await make_snapshot(tmp_path, original)

    result = await VerificationService(VerificationProvider(current), cache).verify(
        snapshot.search_id, original.option_id
    )

    assert result.segments_changed is True
    assert "重新比较" in result.recommendation


@pytest.mark.asyncio
async def test_verify_uses_expired_snapshot_only_for_identity_and_requeries(
    option_factory, tmp_path
):
    original = option_factory.official(price="700", duration=120)
    current = original.model_copy(update={"total_price_cny": Decimal(755)})
    cache, snapshot = await make_snapshot(
        tmp_path, original, created_at=datetime.now(UTC) - timedelta(seconds=2)
    )
    provider = VerificationProvider(current)

    result = await VerificationService(provider, cache).verify(
        snapshot.search_id, original.option_id
    )

    assert result.available is True
    assert result.current_price_cny == Decimal(755)
    assert provider.calls == [original]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("search_id", "option_id", "message"),
    [
        ("", "option-1", "search_id is required"),
        ("search-1", "", "option_id is required"),
        ("missing", "option-1", "search_id not found"),
    ],
)
async def test_verify_rejects_missing_or_unknown_ids(
    option_factory, tmp_path, search_id, option_id, message
):
    original = option_factory.official(price="700", duration=120)
    cache, _ = await make_snapshot(tmp_path, original)

    with pytest.raises((KeyError, ValueError), match=message):
        await VerificationService(VerificationProvider(original), cache).verify(
            search_id, option_id
        )


@pytest.mark.asyncio
async def test_verify_rejects_unknown_option_id(option_factory, tmp_path):
    original = option_factory.official(price="700", duration=120)
    cache, snapshot = await make_snapshot(tmp_path, original)

    with pytest.raises(KeyError, match="option_id not found"):
        await VerificationService(VerificationProvider(original), cache).verify(
            snapshot.search_id, "missing-option"
        )


@pytest.mark.asyncio
async def test_verify_rejects_corrupt_snapshot(tmp_path):
    cache = SearchCache(tmp_path / "cache.db")
    await cache.put_raw("search-1", "{}", "not-json")

    with pytest.raises(ValueError, match="invalid cached search snapshot"):
        await VerificationService(VerificationProvider(None), cache).verify("search-1", "option-1")


@pytest.mark.asyncio
async def test_verify_rejects_corrupt_request_snapshot(option_factory, tmp_path):
    original = option_factory.official(price="700", duration=120)
    cache, snapshot = await make_snapshot(tmp_path, original)
    await cache.put_raw(snapshot.search_id, "not-json", snapshot.model_dump_json())

    with pytest.raises(ValueError, match="invalid cached search snapshot"):
        await VerificationService(VerificationProvider(original), cache).verify(
            snapshot.search_id, original.option_id
        )


@pytest.mark.asyncio
async def test_verify_rejects_snapshot_with_mismatched_search_id(option_factory, tmp_path):
    original = option_factory.official(price="700", duration=120)
    cache, snapshot = await make_snapshot(tmp_path, original)
    mismatched = snapshot.model_copy(update={"search_id": "other-search"})
    request = SearchRequest(
        origin_city="北京",
        destination_city="杭州",
        departure_date="2026-08-12",
    )
    await cache.put_raw(snapshot.search_id, request.model_dump_json(), mismatched.model_dump_json())

    with pytest.raises(ValueError, match="invalid cached search snapshot"):
        await VerificationService(VerificationProvider(original), cache).verify(
            snapshot.search_id, original.option_id
        )


@pytest.mark.asyncio
async def test_verify_finds_baseline_option_when_options_are_empty(option_factory, tmp_path):
    original = option_factory.official(price="700", duration=120)
    cache = SearchCache(tmp_path / "cache.db")
    request = SearchRequest(
        origin_city="北京",
        destination_city="杭州",
        departure_date="2026-08-12",
    )
    snapshot = FlightSearchResult(
        search_id="search-1",
        coverage=SearchCoverage(completed=["baseline"]),
        baseline=original,
        options=[],
        searched_at=datetime.now(UTC),
    )
    await cache.put_raw(
        snapshot.search_id,
        request.model_dump_json(),
        snapshot.model_dump_json(),
    )
    provider = VerificationProvider(original)

    result = await VerificationService(provider, cache).verify(
        snapshot.search_id, original.option_id
    )

    assert result.available is True
    assert provider.calls == [original]


@pytest.mark.asyncio
async def test_verify_rejects_conflicting_duplicate_option_id(option_factory, tmp_path):
    original = option_factory.official(price="700", duration=120)
    conflicting = original.model_copy(update={"total_price_cny": Decimal(701)})
    cache = SearchCache(tmp_path / "cache.db")
    request = SearchRequest(
        origin_city="北京",
        destination_city="杭州",
        departure_date="2026-08-12",
    )
    snapshot = FlightSearchResult(
        search_id="search-1",
        coverage=SearchCoverage(completed=["baseline"]),
        baseline=original,
        options=[conflicting],
        searched_at=datetime.now(UTC),
    )
    await cache.put_raw(
        snapshot.search_id,
        request.model_dump_json(),
        snapshot.model_dump_json(),
    )
    provider = VerificationProvider(original)

    with pytest.raises(ValueError, match="invalid cached search snapshot"):
        await VerificationService(provider, cache).verify(snapshot.search_id, original.option_id)

    assert provider.calls == []


@pytest.mark.asyncio
async def test_verify_accepts_duplicate_option_id_with_only_ranking_fields_changed(
    option_factory, tmp_path
):
    original = option_factory.official(price="700", duration=120)
    ranked_copy = original.model_copy(
        update={"baseline_savings_cny": Decimal(0), "score": Decimal(0)}
    )
    cache = SearchCache(tmp_path / "cache.db")
    request = SearchRequest(
        origin_city="北京",
        destination_city="杭州",
        departure_date="2026-08-12",
    )
    snapshot = FlightSearchResult(
        search_id="search-1",
        coverage=SearchCoverage(completed=["baseline"]),
        baseline=original,
        options=[ranked_copy],
        searched_at=datetime.now(UTC),
    )
    await cache.put_raw(
        snapshot.search_id,
        request.model_dump_json(),
        snapshot.model_dump_json(),
    )
    provider = VerificationProvider(original)

    result = await VerificationService(provider, cache).verify(
        snapshot.search_id, original.option_id
    )

    assert result.available is True
    assert len(provider.calls) == 1


@pytest.mark.asyncio
async def test_verify_rejects_duplicate_option_id_with_conflicting_segments(
    option_factory, tmp_path
):
    original = option_factory.official(price="700", duration=120)
    conflicting_segment = original.segments[0].model_copy(update={"origin_airport": "PEK"})
    conflicting = original.model_copy(update={"segments": [conflicting_segment]})
    cache = SearchCache(tmp_path / "cache.db")
    request = SearchRequest(
        origin_city="北京",
        destination_city="杭州",
        departure_date="2026-08-12",
    )
    snapshot = FlightSearchResult(
        search_id="search-1",
        coverage=SearchCoverage(completed=["baseline"]),
        baseline=original,
        options=[conflicting],
        searched_at=datetime.now(UTC),
    )
    await cache.put_raw(
        snapshot.search_id,
        request.model_dump_json(),
        snapshot.model_dump_json(),
    )
    provider = VerificationProvider(original)

    with pytest.raises(ValueError, match="invalid cached search snapshot"):
        await VerificationService(provider, cache).verify(snapshot.search_id, original.option_id)

    assert provider.calls == []


@pytest.mark.asyncio
async def test_verify_rejects_negative_current_price_from_provider(option_factory, tmp_path):
    original = option_factory.official(price="700", duration=120)
    current = original.model_copy(update={"total_price_cny": Decimal(-1)})
    cache, snapshot = await make_snapshot(tmp_path, original)

    with pytest.raises(ValueError, match="amount must be finite and non-negative"):
        await VerificationService(VerificationProvider(current), cache).verify(
            snapshot.search_id, original.option_id
        )


@pytest.mark.asyncio
async def test_verify_rejects_negative_old_price_in_snapshot(option_factory, tmp_path):
    invalid_old = option_factory.official(price="700", duration=120).model_copy(
        update={"total_price_cny": Decimal(-1)}
    )
    cache, snapshot = await make_snapshot(tmp_path, invalid_old)

    with pytest.raises(ValueError, match="invalid cached search snapshot"):
        await VerificationService(VerificationProvider(invalid_old), cache).verify(
            snapshot.search_id, invalid_old.option_id
        )


@pytest.mark.parametrize("price", ["NaN", "Infinity", "-Infinity", "-1"])
def test_flight_option_rejects_nonfinite_or_negative_price(option_factory, price):
    original = option_factory.official(price="700", duration=120)
    payload = original.model_dump()
    payload["total_price_cny"] = price

    with pytest.raises(ValueError, match="amount must be finite and non-negative"):
        FlightOption.model_validate(payload)


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("old_price_cny", "-1", "amount must be finite and non-negative"),
        ("old_price_cny", "NaN", "amount must be finite and non-negative"),
        ("current_price_cny", "Infinity", "amount must be finite and non-negative"),
        ("current_price_cny", "-1", "amount must be finite and non-negative"),
        ("price_change_cny", "NaN", "amount must be finite"),
        ("price_change_cny", "Infinity", "amount must be finite"),
    ],
)
def test_verification_result_rejects_invalid_monetary_values(field, value, message):
    payload = {
        "search_id": "search-1",
        "option_id": "option-1",
        "available": True,
        "old_price_cny": Decimal(700),
        "current_price_cny": Decimal(700),
        "price_change_cny": Decimal(0),
        "segments_changed": False,
        "purchase_links": ["https://example.com/buy"],
        "verified_at": datetime.now(UTC),
        "recommendation": "test",
    }
    payload[field] = value

    with pytest.raises(ValueError, match=message):
        VerificationResult.model_validate(payload)


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [RuntimeError("provider failed"), asyncio.CancelledError()])
async def test_verify_propagates_provider_failures(option_factory, tmp_path, error):
    original = option_factory.official(price="700", duration=120)
    cache, snapshot = await make_snapshot(tmp_path, original)
    provider = FailingVerificationProvider(error)

    with pytest.raises(type(error)):
        await VerificationService(provider, cache).verify(snapshot.search_id, original.option_id)

    assert provider.calls == [original]


@pytest.mark.asyncio
async def test_verify_rejects_semantic_mismatch_between_snapshot_and_option(
    option_factory, tmp_path
):
    original = option_factory.official(price="700", duration=120)
    cache, snapshot = await make_snapshot(tmp_path, original)
    mismatched = SearchRequest(
        origin_city="上海",
        destination_city="杭州",
        departure_date="2026-08-12",
    )
    await cache.put_raw(
        snapshot.search_id,
        mismatched.model_dump_json(),
        snapshot.model_dump_json(),
    )

    with pytest.raises(ValueError, match="invalid cached search snapshot"):
        await VerificationService(VerificationProvider(original), cache).verify(
            snapshot.search_id, original.option_id
        )


@pytest.mark.asyncio
async def test_verify_reports_current_risk_and_still_worth_considering(
    option_factory, tmp_path
):
    original = option_factory.official(price="700", duration=120)
    current = original.model_copy(update={"total_price_cny": Decimal(750)})
    cache, snapshot = await make_snapshot(tmp_path, original)

    result = await VerificationService(VerificationProvider(current), cache).verify(
        snapshot.search_id, original.option_id
    )

    assert result.current_risk_level is RiskLevel.LOW
    assert result.currency == "CNY"
    assert result.still_worth_considering is True


@pytest.mark.asyncio
async def test_verify_marks_not_worth_considering_when_price_spikes(
    option_factory, tmp_path
):
    original = option_factory.official(price="700", duration=120)
    current = original.model_copy(update={"total_price_cny": Decimal(1200)})
    cache, snapshot = await make_snapshot(tmp_path, original)

    result = await VerificationService(VerificationProvider(current), cache).verify(
        snapshot.search_id, original.option_id
    )

    assert result.available is True
    assert result.still_worth_considering is False
