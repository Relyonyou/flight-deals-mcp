"""Selected-option live verification, independent from cached search freshness."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from flight_deals_mcp.domain.models import (
    FlightOption,
    FlightSearchResult,
    RiskPreference,
    SearchRequest,
    StrategyType,
    VerificationResult,
)
from flight_deals_mcp.domain.risk import apply_risk
from flight_deals_mcp.providers.base import FlightProvider
from flight_deals_mcp.storage.cache import SearchCache

_PRICE_SPIKE_RATIO = Decimal("0.15")
_PRICE_SPIKE_MIN_CNY = Decimal(200)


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
            request = SearchRequest.model_validate_json(request_json)
            original_result = FlightSearchResult.model_validate_json(result_json)
            if original_result.search_id != search_id:
                raise ValueError("snapshot search_id mismatch")
            original = _find_original_option(original_result, option_id)
            if original is not None:
                _validate_snapshot_semantics(request, original)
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
                still_worth_considering=False,
            )

        risk_adjusted = apply_risk(current, request)
        if risk_adjusted is None:
            return VerificationResult(
                search_id=search_id,
                option_id=option_id,
                available=False,
                old_price_cny=original.total_price_cny,
                current_price_cny=current.total_price_cny,
                price_change_cny=current.total_price_cny - original.total_price_cny,
                segments_changed=_segments_changed(original, current),
                purchase_links=[],
                verified_at=verified_at,
                recommendation="当前方案已不再符合搜索约束或风险偏好，请重新搜索。",
                current_risk_level=current.risk_level,
                current_risk_reasons=[*current.risk_reasons],
                still_worth_considering=False,
            )

        price_change = risk_adjusted.total_price_cny - original.total_price_cny
        segments_changed = _segments_changed(original, risk_adjusted)
        still_worth = _still_worth_considering(
            price_change=price_change,
            old_price=original.total_price_cny,
            segments_changed=segments_changed,
        )
        return VerificationResult(
            search_id=search_id,
            option_id=option_id,
            available=True,
            old_price_cny=original.total_price_cny,
            current_price_cny=risk_adjusted.total_price_cny,
            price_change_cny=price_change,
            segments_changed=segments_changed,
            purchase_links=risk_adjusted.purchase_links,
            verified_at=verified_at,
            recommendation=_recommendation(price_change, segments_changed),
            current_risk_level=risk_adjusted.risk_level,
            current_risk_reasons=[*risk_adjusted.risk_reasons],
            still_worth_considering=still_worth,
        )


def _validate_snapshot_semantics(request: SearchRequest, option: FlightOption) -> None:
    """校验缓存请求与所选方案在路线、日期和风险偏好上一致。"""
    if not option.segments:
        raise ValueError("semantic mismatch: option has no segments")
    if option.segments[0].origin_city != request.origin_city:
        raise ValueError("semantic mismatch: origin city")
    if option.true_destination != request.destination_city:
        raise ValueError("semantic mismatch: true destination")
    departure_date = option.segments[0].departure_at.date()
    earliest = request.departure_date - timedelta(days=request.date_flex_days)
    latest = request.departure_date + timedelta(days=request.date_flex_days)
    if not earliest <= departure_date <= latest:
        raise ValueError("semantic mismatch: departure date")
    if option.strategy_type is StrategyType.HIDDEN_CITY:
        if request.checked_baggage:
            raise ValueError("semantic mismatch: hidden city with checked baggage")
        if request.risk_preference is not RiskPreference.EXPLORATORY:
            raise ValueError("semantic mismatch: hidden city without exploratory preference")


def _still_worth_considering(
    *,
    price_change: Decimal,
    old_price: Decimal,
    segments_changed: bool,
) -> bool:
    """判断实时结果是否仍值得继续考虑。"""
    if segments_changed:
        return False
    spike_threshold = max(_PRICE_SPIKE_MIN_CNY, old_price * _PRICE_SPIKE_RATIO)
    return price_change <= spike_threshold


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
