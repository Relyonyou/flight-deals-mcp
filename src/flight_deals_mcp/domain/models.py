"""航班搜索与报价的 provider-independent 领域模型。"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum

from pydantic import BaseModel, Field, HttpUrl, field_validator


def _require_timezone_aware(value: datetime) -> datetime:
    """拒绝 naive 时间，确保跨数据源的时间可安全比较。"""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("datetime must be timezone-aware")
    return value


def _require_non_negative_finite_amount(value: object) -> Decimal:
    """Parse a monetary amount while rejecting negative and non-finite values."""
    try:
        amount = Decimal(value)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("amount must be finite and non-negative") from exc
    if not amount.is_finite() or amount < 0:
        raise ValueError("amount must be finite and non-negative")
    return amount


def _require_finite_amount(value: object) -> Decimal:
    """Parse a signed price difference while rejecting NaN and infinity."""
    try:
        amount = Decimal(value)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("amount must be finite") from exc
    if not amount.is_finite():
        raise ValueError("amount must be finite")
    return amount


class StrategyType(StrEnum):
    """报价所采用的节省策略类型。"""

    OFFICIAL = "official"
    DATE_FLEX = "date_flex"
    SAME_CITY_AIRPORT = "same_city_airport"
    SELF_TRANSFER = "self_transfer"
    HIDDEN_CITY = "hidden_city"


class RiskPreference(StrEnum):
    """用户对行程风险的接受偏好。"""

    CONSERVATIVE = "conservative"
    BALANCED = "balanced"
    EXPLORATORY = "exploratory"


class RiskLevel(StrEnum):
    """航班方案本身的风险等级。"""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class FlightSearchQuery(BaseModel):
    """供数据源检索使用的已展开单次航班查询。"""

    origin_city: str
    destination_city: str
    departure_date: date
    transfer_city: str | None = None
    direct_only: bool = False


class SearchRequest(BaseModel):
    """用户提交的航班搜索请求。"""

    origin_city: str = Field(min_length=1)
    destination_city: str = Field(min_length=1)
    departure_date: date
    date_flex_days: int = Field(default=0, ge=0, le=1)
    checked_baggage: bool = False
    max_duration_hours: int = Field(default=12, ge=1, le=36)
    risk_preference: RiskPreference = RiskPreference.CONSERVATIVE


class FlightSegment(BaseModel):
    """一段由单一承运航班完成的行程。"""

    origin_city: str
    origin_airport: str
    destination_city: str
    destination_airport: str
    departure_at: datetime
    arrival_at: datetime
    airline: str
    flight_number: str
    cabin: str

    @field_validator("departure_at", "arrival_at")
    @classmethod
    def require_aware_times(cls, value: datetime) -> datetime:
        """确保航段起降时间含有时区信息。"""
        return _require_timezone_aware(value)


class FlightOption(BaseModel):
    """可供用户比较和购买的标准化航班方案。"""

    option_id: str
    strategy_type: StrategyType
    true_destination: str
    ticketed_destination: str
    segments: list[FlightSegment]
    ticket_count: int = 1
    total_price_cny: Decimal
    baseline_savings_cny: Decimal | None = None
    total_duration_minutes: int
    requires_airport_change: bool = False
    checked_baggage_compatible: bool = True
    risk_level: RiskLevel = RiskLevel.LOW
    risk_reasons: list[str] = Field(default_factory=list)
    purchase_links: list[HttpUrl]
    source: str = "flyai"
    observed_at: datetime
    score: Decimal | None = None

    @field_validator("total_price_cny", mode="before")
    @classmethod
    def require_non_negative_finite_price(cls, value: object) -> Decimal:
        """拒绝负数、NaN 和无穷大的机票总价。"""
        return _require_non_negative_finite_amount(value)

    @field_validator("observed_at")
    @classmethod
    def require_aware_observed_at(cls, value: datetime) -> datetime:
        """确保报价观测时间含有时区信息。"""
        return _require_timezone_aware(value)

    @field_validator("purchase_links")
    @classmethod
    def require_https_links(cls, links: list[HttpUrl]) -> list[HttpUrl]:
        """确保购买入口只使用 HTTPS，避免向 AI 输出不安全链接。"""
        if any(link.scheme != "https" for link in links):
            raise ValueError("purchase links must use https")
        return links


class SearchCoverage(BaseModel):
    """记录搜索中已完成、失败和主动跳过的策略范围。"""

    completed: list[str] = Field(default_factory=list)
    failed: list[str] = Field(default_factory=list)
    skipped: list[str] = Field(default_factory=list)


class FlightSearchResult(BaseModel):
    """封装一次搜索的基准报价、候选方案与实际覆盖范围。"""

    search_id: str
    coverage: SearchCoverage
    baseline: FlightOption | None
    options: list[FlightOption]
    warnings: list[str] = Field(default_factory=list)
    searched_at: datetime


class VerificationResult(BaseModel):
    """一次实时核验的可售状态、价格和航段差异。"""

    search_id: str
    option_id: str
    available: bool
    old_price_cny: Decimal
    current_price_cny: Decimal | None
    price_change_cny: Decimal | None
    segments_changed: bool
    purchase_links: list[HttpUrl]
    verified_at: datetime
    recommendation: str
    current_risk_level: RiskLevel | None = None
    current_risk_reasons: list[str] = Field(default_factory=list)
    currency: str = "CNY"
    still_worth_considering: bool | None = None

    @field_validator("old_price_cny", mode="before")
    @classmethod
    def require_non_negative_finite_old_price(cls, value: object) -> Decimal:
        """验证快照中的原价仍是可用金额。"""
        return _require_non_negative_finite_amount(value)

    @field_validator("current_price_cny", mode="before")
    @classmethod
    def require_non_negative_finite_current_price(cls, value: object) -> Decimal | None:
        """验证实时价格仍是可用金额。"""
        if value is None:
            return None
        return _require_non_negative_finite_amount(value)

    @field_validator("price_change_cny", mode="before")
    @classmethod
    def require_finite_price_change(cls, value: object) -> Decimal | None:
        """价格差可以为负数，但不能是 NaN 或无穷大。"""
        if value is None:
            return None
        return _require_finite_amount(value)

    @field_validator("verified_at")
    @classmethod
    def require_aware_verified_at(cls, value: datetime) -> datetime:
        """保证核验时间可安全地用于跨时区展示与排序。"""
        return _require_timezone_aware(value)
