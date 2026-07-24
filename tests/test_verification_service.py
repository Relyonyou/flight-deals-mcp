import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from flight_deals_mcp.domain.models import (
    FlightOption,
    FlightSearchResult,
    SearchCoverage,
    SearchRequest,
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
@pytest.mark.parametrize("error", [RuntimeError("provider failed"), asyncio.CancelledError()])
async def test_verify_propagates_provider_failures(option_factory, tmp_path, error):
    original = option_factory.official(price="700", duration=120)
    cache, snapshot = await make_snapshot(tmp_path, original)
    provider = FailingVerificationProvider(error)

    with pytest.raises(type(error)):
        await VerificationService(provider, cache).verify(snapshot.search_id, original.option_id)

    assert provider.calls == [original]
