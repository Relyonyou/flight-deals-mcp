"""Selected-option live verification, independent from cached search freshness."""

from __future__ import annotations

from datetime import UTC, datetime

from flight_deals_mcp.domain.models import (
    FlightOption,
    FlightSearchResult,
    SearchRequest,
    VerificationResult,
)
from flight_deals_mcp.providers.base import FlightProvider
from flight_deals_mcp.storage.cache import SearchCache


class VerificationService:
    """Re-query a saved option and expose only current availability and links."""

    def __init__(self, provider: FlightProvider, cache: SearchCache) -> None:
        self.provider = provider
        self.cache = cache

    async def verify(self, search_id: str, option_id: str) -> VerificationResult:
        if not search_id:
            raise ValueError("search_id is required")
        if not option_id:
            raise ValueError("option_id is required")

        snapshot = await self.cache.get_raw(search_id, allow_expired=True)
        if snapshot is None:
            raise KeyError("search_id not found")

        request_json, result_json = snapshot
        try:
            SearchRequest.model_validate_json(request_json)
            original_result = FlightSearchResult.model_validate_json(result_json)
            if original_result.search_id != search_id:
                raise ValueError("snapshot search_id mismatch")
            original = _find_original_option(original_result, option_id)
        except ValueError as exc:
            raise ValueError("invalid cached search snapshot") from exc

        if original is None:
            raise KeyError("option_id not found")

        current = await self.provider.verify(original)
        verified_at = datetime.now(UTC)
        if current is None:
            return VerificationResult(
                search_id=search_id,
                option_id=option_id,
                available=False,
                old_price_cny=original.total_price_cny,
                current_price_cny=None,
                price_change_cny=None,
                segments_changed=False,
                purchase_links=[],
                verified_at=verified_at,
                recommendation="当前方案已不可售，请重新搜索并比较。",
            )

        price_change = current.total_price_cny - original.total_price_cny
        segments_changed = _segments_changed(original, current)
        return VerificationResult(
            search_id=search_id,
            option_id=option_id,
            available=True,
            old_price_cny=original.total_price_cny,
            current_price_cny=current.total_price_cny,
            price_change_cny=price_change,
            segments_changed=segments_changed,
            purchase_links=current.purchase_links,
            verified_at=verified_at,
            recommendation=_recommendation(price_change, segments_changed),
        )


def _segments_changed(original: FlightOption, current: FlightOption) -> bool:
    """Compare the full ordered segment sequence rather than flight numbers alone."""
    return original.segments != current.segments


def _find_original_option(snapshot: FlightSearchResult, option_id: str) -> FlightOption | None:
    """Find a unique semantic option across both baseline and options."""
    candidates = [
        option
        for option in [*snapshot.options, snapshot.baseline]
        if option is not None and option.option_id == option_id
    ]
    if not candidates:
        return None
    original = candidates[0]
    if any(
        _snapshot_option_identity(candidate) != _snapshot_option_identity(original)
        for candidate in candidates[1:]
    ):
        raise ValueError("conflicting option_id in snapshot")
    return original


def _snapshot_option_identity(option: FlightOption) -> dict[str, object]:
    """Normalize only derived ranking fields for duplicate snapshot comparison."""
    identity = option.model_dump(mode="json")
    identity.pop("baseline_savings_cny")
    identity.pop("score")
    return identity


def _recommendation(price_change, segments_changed: bool) -> str:
    if segments_changed:
        return "航段信息已变化，请重新比较后再购买。"
    if price_change > 0:
        return f"价格已上涨 {price_change} 元；请确认后购买。"
    if price_change < 0:
        return f"价格已下降 {abs(price_change)} 元；可重新比较后购买。"
    return "价格不变，航段未变；可使用最新购买链接。"
