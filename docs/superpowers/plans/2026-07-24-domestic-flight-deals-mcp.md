# Domestic Flight Deals MCP Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a local Python MCP server that searches China domestic flights, expands low-cost route strategies, ranks cost/time/risk, and verifies a selected option before the user opens a booking link.

**Architecture:** A FastMCP `stdio` server exposes two tools backed by application services. Domain and route modules are provider-independent; a `FlightProvider` protocol hides either direct Python access to FlyAI's Streamable HTTP MCP endpoint or an official `flyai` CLI fallback. SQLite stores short-lived search snapshots so verification can re-query rather than trust stale prices.

**Tech Stack:** Python 3.12, uv, MCP Python SDK v1 (`mcp>=1.27,<2`), FastMCP, Pydantic v2, httpx, aiosqlite, pytest, pytest-asyncio, ruff.

## Global Constraints

- Project root: `flight-deals-mcp/`.
- China mainland domestic flights only.
- MVP supports one-way travel, exactly 1 adult, and economy class.
- MCP transport is local `stdio`; do not open a public HTTP listener.
- Expose exactly two user-facing tools: `find_flight_options` and `verify_flight_option`.
- Do not store passenger name, identity document, phone number, or payment information.
- Do not bypass captcha, login, rate limits, signing requirements, or access controls.
- Prefer Python direct access only when the official endpoint and authentication work without copying embedded CLI secrets; otherwise use the official CLI adapter.
- Pin the MCP SDK to `mcp>=1.27,<2` for the MVP.
- Limit provider concurrency to 4 and complete an expanded search within a 60-second overall budget.
- Cache ordinary searches for 5 minutes; verification must bypass the ordinary cache.
- Hidden-city candidates require one-way travel, no checked baggage, and `exploratory` risk preference.
- Complex business branches require Chinese comments explaining why the branch exists; public classes, functions, and MCP tools require Chinese docstrings.
- Never fabricate a price, inventory status, route, or market-coverage conclusion.

---

## File Map

Create the following focused files:

```text
flight-deals-mcp/
├── pyproject.toml
├── README.md
├── docs/
│   └── data-access-decision.md
├── scripts/
│   └── probe_flyai.py
├── src/
│   └── flight_deals_mcp/
│       ├── __init__.py
│       ├── server.py
│       ├── settings.py
│       ├── domain/
│       │   ├── __init__.py
│       │   ├── models.py
│       │   ├── ranking.py
│       │   └── risk.py
│       ├── providers/
│       │   ├── __init__.py
│       │   ├── base.py
│       │   ├── flyai_cli.py
│       │   ├── flyai_mcp.py
│       │   └── normalizer.py
│       ├── route_engine/
│       │   ├── __init__.py
│       │   ├── candidate_generator.py
│       │   └── connection_validator.py
│       ├── services/
│       │   ├── __init__.py
│       │   ├── search_service.py
│       │   └── verification_service.py
│       ├── storage/
│       │   ├── __init__.py
│       │   └── cache.py
│       └── data/
│           ├── __init__.py
│           ├── airports.json
│           └── onward_destinations.json
└── tests/
    ├── conftest.py
    ├── fixtures/
    │   └── flyai_search_success.json
    ├── test_cache.py
    ├── test_acceptance.py
    ├── test_candidate_generator.py
    ├── test_connection_validator.py
    ├── test_flyai_cli.py
    ├── test_flyai_mcp.py
    ├── test_mcp_tools.py
    ├── test_normalizer.py
    ├── test_ranking.py
    ├── test_risk.py
    ├── test_search_service.py
    └── test_verification_service.py
```

The root package only wires dependencies. Domain files never import MCP, SQLite, subprocess, or HTTP modules.

---

### Task 1: Bootstrap the Python project and prove the data-access path

**Files:**
- Create: `flight-deals-mcp/pyproject.toml`
- Create: `flight-deals-mcp/src/flight_deals_mcp/__init__.py`
- Create: `flight-deals-mcp/src/flight_deals_mcp/settings.py`
- Create: `flight-deals-mcp/scripts/probe_flyai.py`
- Create: `flight-deals-mcp/tests/test_flyai_mcp.py`
- Create: `flight-deals-mcp/docs/data-access-decision.md`

**Interfaces:**
- Produces: `Settings.from_env() -> Settings`
- Produces: `probe_direct_mcp(settings: Settings) -> dict[str, Any]`
- Establishes either `direct_mcp` or `official_cli` as the selected provider path.

- [ ] **Step 1: Create project metadata and a failing settings test**

Create `pyproject.toml`:

```toml
[project]
name = "flight-deals-mcp"
version = "0.1.0"
description = "面向 AI 的中国大陆国内低价航班路线发现 MCP"
requires-python = ">=3.12,<3.13"
dependencies = [
  "aiosqlite>=0.21,<1",
  "httpx>=0.28,<1",
  "mcp[cli]>=1.27,<2",
  "pydantic>=2.11,<3",
]

[project.scripts]
flight-deals-mcp = "flight_deals_mcp.server:main"

[dependency-groups]
dev = [
  "pytest>=8.4,<9",
  "pytest-asyncio>=1.1,<2",
  "ruff>=0.12,<1",
]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/flight_deals_mcp"]

[tool.pytest.ini_options]
asyncio_mode = "auto"
testpaths = ["tests"]

[tool.ruff]
line-length = 100
target-version = "py312"
```

Create `tests/test_flyai_mcp.py`:

```python
from flight_deals_mcp.settings import Settings


def test_settings_use_official_flyai_endpoint(monkeypatch):
    monkeypatch.setenv("FLYAI_API_KEY", "formal-test-key")
    monkeypatch.delenv("FLYAI_MCP_URL", raising=False)

    settings = Settings.from_env()

    assert settings.flyai_mcp_url == "https://flyai.open.fliggy.com/mcp"
    assert settings.flyai_api_key.get_secret_value() == "formal-test-key"
    assert settings.provider_concurrency == 4
    assert settings.search_timeout_seconds == 60
```

- [ ] **Step 2: Run the test and confirm it fails**

Run:

```powershell
cd flight-deals-mcp
uv sync
uv run pytest tests/test_flyai_mcp.py::test_settings_use_official_flyai_endpoint -v
```

Expected: FAIL with `ModuleNotFoundError: No module named 'flight_deals_mcp.settings'`.

- [ ] **Step 3: Implement immutable settings**

Create `src/flight_deals_mcp/__init__.py`:

```python
"""中国大陆国内低价航班路线发现 MCP。"""
```

Create `src/flight_deals_mcp/settings.py`:

```python
from __future__ import annotations

import os
from dataclasses import dataclass

from pydantic import SecretStr


@dataclass(frozen=True, slots=True)
class Settings:
    """集中保存运行配置，避免业务模块直接读取环境变量。"""

    flyai_mcp_url: str
    flyai_api_key: SecretStr
    provider_concurrency: int = 4
    search_timeout_seconds: int = 60
    cache_ttl_seconds: int = 300

    @classmethod
    def from_env(cls) -> "Settings":
        """从环境变量构造配置；正式调用必须显式提供 API Key。"""
        api_key = os.getenv("FLYAI_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("FLYAI_API_KEY is required")
        return cls(
            flyai_mcp_url=os.getenv(
                "FLYAI_MCP_URL", "https://flyai.open.fliggy.com/mcp"
            ).strip(),
            flyai_api_key=SecretStr(api_key),
        )
```

- [ ] **Step 4: Add a direct Python MCP probe**

Create `scripts/probe_flyai.py`:

```python
from __future__ import annotations

import asyncio
import json
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from flight_deals_mcp.settings import Settings


async def probe_direct_mcp(settings: Settings) -> dict[str, Any]:
    """用标准 MCP 客户端调用飞猪；不复制 CLI 内部签名或设备头。"""
    headers = {
        "Authorization": f"Bearer {settings.flyai_api_key.get_secret_value()}",
    }
    async with streamable_http_client(
        settings.flyai_mcp_url,
        headers=headers,
    ) as (read_stream, write_stream, _):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            tools = await session.list_tools()
            names = {tool.name for tool in tools.tools}
            if "search_flight" not in names:
                raise RuntimeError(f"search_flight not exposed; tools={sorted(names)}")
            result = await session.call_tool(
                "search_flight",
                {
                    "origin": "北京",
                    "destination": "杭州",
                    "depDate": "2026-08-12",
                    "seatClassName": "经济舱",
                    "sortType": 3,
                    "limit": 10,
                },
            )
            return {
                "tools": sorted(names),
                "is_error": result.isError,
                "content": [
                    block.model_dump(mode="json") for block in result.content
                ],
            }


async def _main() -> None:
    result = await probe_direct_mcp(Settings.from_env())
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(_main())
```

- [ ] **Step 5: Run unit checks, then run the live gate**

Run:

```powershell
uv run pytest tests/test_flyai_mcp.py -v
uv run ruff check .
$env:FLYAI_API_KEY = "<the formal key copied from the FlyAI console>"
uv run python scripts/probe_flyai.py
```

Expected unit output: PASS.

Expected live success: one JSON line with `"is_error": false`, a `tools` list containing `search_flight`, and flight content for 北京→杭州.

If the live call fails because the service requires undocumented signing/context headers, do not copy values embedded in the npm bundle. Run the supported fallback:

```powershell
npm install -g @fly-ai/flyai-cli@1.0.16
flyai config set FLYAI_API_KEY $env:FLYAI_API_KEY
flyai search-flight --origin 北京 --destination 杭州 --dep-date 2026-08-12 --seat-class-name 经济舱 --sort-type 3
```

Expected fallback output: a JSON object with `status: 0`, `message: "success"`, and `data.itemList`.

- [ ] **Step 6: Record the selected path with exact evidence**

If direct Python succeeds, create `docs/data-access-decision.md`:

```markdown
# Data Access Decision

- Selected provider: `direct_mcp`
- Endpoint: `https://flyai.open.fliggy.com/mcp`
- Tool: `search_flight`
- Authentication: formal API Key supplied as Bearer token
- Probe route: 北京→杭州, 2026-08-12, economy
- Result: standard Python MCP client returned structured flight content
- Constraint: no CLI-embedded secret or undocumented signing implementation is copied
```

If direct Python fails and the CLI succeeds, create:

```markdown
# Data Access Decision

- Selected provider: `official_cli`
- Package: `@fly-ai/flyai-cli@1.0.16`
- Tool: `search-flight`
- Authentication: formal API Key configured through the official CLI
- Probe route: 北京→杭州, 2026-08-12, economy
- Result: CLI returned `status: 0` and structured `data.itemList`
- Direct-MCP reason: standard Python MCP authentication was rejected or required undocumented headers
- Constraint: Python owns all business logic; Node.js is only the official data adapter runtime
```

- [ ] **Step 7: Commit the gate**

```powershell
git add flight-deals-mcp
git commit -m "chore: establish FlyAI data access gate"
```

Stop here if neither the direct call nor the official CLI can return a real flight result.

---

### Task 2: Define domain models and normalize FlyAI results

**Files:**
- Create: `flight-deals-mcp/src/flight_deals_mcp/domain/__init__.py`
- Create: `flight-deals-mcp/src/flight_deals_mcp/domain/models.py`
- Create: `flight-deals-mcp/src/flight_deals_mcp/providers/normalizer.py`
- Create: `flight-deals-mcp/tests/fixtures/flyai_search_success.json`
- Create: `flight-deals-mcp/tests/test_normalizer.py`

**Interfaces:**
- Produces: `FlightSearchQuery`, `FlightSegment`, `FlightOption`, `SearchRequest`
- Produces: `normalize_flyai(payload: dict, query: FlightSearchQuery) -> list[FlightOption]`
- Later tasks consume the exact fields defined here.

- [ ] **Step 1: Add a representative fixture and failing normalization test**

Create `tests/fixtures/flyai_search_success.json`:

```json
{
  "status": 0,
  "message": "success",
  "data": {
    "itemList": [
      {
        "ticketPrice": "350.00",
        "totalDuration": "120",
        "jumpUrl": "https://a.feizhu.com/example",
        "journeys": [
          {
            "journeyType": "直达",
            "totalDuration": "120",
            "transferDuration": "",
            "segments": [
              {
                "depCityCode": "BJS",
                "depCityName": "北京",
                "depStationCode": "PKX",
                "depStationName": "大兴国际机场",
                "depDateTime": "2026-08-12 07:25:00",
                "arrCityCode": "HGH",
                "arrCityName": "杭州",
                "arrStationCode": "HGH",
                "arrStationName": "萧山国际机场",
                "arrDateTime": "2026-08-12 09:25:00",
                "marketingTransportName": "首都航空",
                "marketingTransportNo": "JD5908",
                "seatClassName": "经济舱",
                "duration": "120"
              }
            ]
          }
        ]
      }
    ]
  }
}
```

Create `tests/test_normalizer.py`:

```python
import json
from datetime import date
from decimal import Decimal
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
    assert options[0].purchase_links == ["https://a.feizhu.com/example"]
```

- [ ] **Step 2: Run the test and confirm the missing model failure**

Run:

```powershell
uv run pytest tests/test_normalizer.py -v
```

Expected: FAIL importing `flight_deals_mcp.domain.models`.

- [ ] **Step 3: Implement the models**

Create `src/flight_deals_mcp/domain/__init__.py`:

```python
"""不依赖传输层和数据源的领域模型。"""
```

Create `src/flight_deals_mcp/domain/models.py` with:

```python
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, Field, HttpUrl, field_validator


class StrategyType(StrEnum):
    OFFICIAL = "official"
    DATE_FLEX = "date_flex"
    SAME_CITY_AIRPORT = "same_city_airport"
    SELF_TRANSFER = "self_transfer"
    HIDDEN_CITY = "hidden_city"


class RiskPreference(StrEnum):
    CONSERVATIVE = "conservative"
    BALANCED = "balanced"
    EXPLORATORY = "exploratory"


class RiskLevel(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class FlightSearchQuery(BaseModel):
    origin_city: str
    destination_city: str
    departure_date: date
    transfer_city: str | None = None
    direct_only: bool = False


class SearchRequest(BaseModel):
    origin_city: str = Field(min_length=1)
    destination_city: str = Field(min_length=1)
    departure_date: date
    date_flex_days: int = Field(default=0, ge=0, le=1)
    checked_baggage: bool = False
    max_duration_hours: int = Field(default=12, ge=1, le=36)
    risk_preference: RiskPreference = RiskPreference.CONSERVATIVE


class FlightSegment(BaseModel):
    origin_city: str
    origin_airport: str
    destination_city: str
    destination_airport: str
    departure_at: datetime
    arrival_at: datetime
    airline: str
    flight_number: str
    cabin: str


class FlightOption(BaseModel):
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

    @field_validator("purchase_links")
    @classmethod
    def require_https_links(cls, links: list[HttpUrl]) -> list[HttpUrl]:
        """购买入口必须使用 HTTPS，避免把不安全链接交给 AI。"""
        if any(link.scheme != "https" for link in links):
            raise ValueError("purchase links must use https")
        return links
```

- [ ] **Step 4: Implement the FlyAI normalizer**

Create `src/flight_deals_mcp/providers/normalizer.py` with:

```python
from __future__ import annotations

import hashlib
from datetime import datetime
from decimal import Decimal

from flight_deals_mcp.domain.models import (
    FlightOption,
    FlightSearchQuery,
    FlightSegment,
    StrategyType,
)

FLYAI_DATETIME_FORMAT = "%Y-%m-%d %H:%M:%S"


def _option_id(segments: list[FlightSegment], price: Decimal) -> str:
    identity = "|".join(
        f"{segment.flight_number}:{segment.departure_at.isoformat()}"
        for segment in segments
    )
    return hashlib.sha256(f"{identity}|{price}".encode()).hexdigest()[:16]


def normalize_flyai(
    payload: dict,
    query: FlightSearchQuery,
    *,
    observed_at: datetime | None = None,
) -> list[FlightOption]:
    """把飞猪响应转换为稳定领域模型；字段不完整的商品不进入候选。"""
    if payload.get("status") != 0:
        raise ValueError(f"FlyAI returned failure: {payload.get('message')}")

    observed_at = observed_at or datetime.now().astimezone()
    options: list[FlightOption] = []
    for item in payload.get("data", {}).get("itemList", []):
        segments = [
            FlightSegment(
                origin_city=raw["depCityName"],
                origin_airport=raw["depStationCode"],
                destination_city=raw["arrCityName"],
                destination_airport=raw["arrStationCode"],
                departure_at=datetime.strptime(
                    raw["depDateTime"], FLYAI_DATETIME_FORMAT
                ),
                arrival_at=datetime.strptime(
                    raw["arrDateTime"], FLYAI_DATETIME_FORMAT
                ),
                airline=raw["marketingTransportName"],
                flight_number=raw["marketingTransportNo"],
                cabin=raw.get("seatClassName", "经济舱"),
            )
            for journey in item["journeys"]
            for raw in journey["segments"]
        ]
        price = Decimal(item["ticketPrice"])
        options.append(
            FlightOption(
                option_id=_option_id(segments, price),
                strategy_type=StrategyType.OFFICIAL,
                true_destination=query.destination_city,
                ticketed_destination=segments[-1].destination_city,
                segments=segments,
                total_price_cny=price,
                total_duration_minutes=int(item["totalDuration"]),
                purchase_links=[item["jumpUrl"]],
                observed_at=observed_at,
            )
        )
    return options
```

- [ ] **Step 5: Run tests and commit**

Run:

```powershell
uv run pytest tests/test_normalizer.py -v
uv run ruff check src tests
git add flight-deals-mcp
git commit -m "feat: add normalized flight domain models"
```

Expected: tests PASS and ruff exits 0.

---

### Task 3: Implement provider interfaces and both FlyAI adapters

**Files:**
- Create: `flight-deals-mcp/src/flight_deals_mcp/providers/__init__.py`
- Create: `flight-deals-mcp/src/flight_deals_mcp/providers/base.py`
- Create: `flight-deals-mcp/src/flight_deals_mcp/providers/flyai_mcp.py`
- Create: `flight-deals-mcp/src/flight_deals_mcp/providers/flyai_cli.py`
- Create: `flight-deals-mcp/tests/test_flyai_cli.py`
- Extend: `flight-deals-mcp/tests/test_flyai_mcp.py`

**Interfaces:**
- Produces: `FlightProvider.search(query) -> list[FlightOption]`
- Produces: `FlightProvider.verify(option) -> FlightOption | None`
- Produces: `FlyAIMcpProvider` and `FlyAICliProvider`

- [ ] **Step 1: Write failing CLI parsing tests**

Create `tests/test_flyai_cli.py`:

```python
from datetime import date
from decimal import Decimal

import pytest

from flight_deals_mcp.domain.models import FlightSearchQuery, StrategyType
from flight_deals_mcp.providers.base import verify_via_search
from flight_deals_mcp.providers.flyai_cli import FlyAICliProvider


@pytest.mark.asyncio
async def test_cli_accepts_valid_json_even_when_windows_process_exits_nonzero(
    monkeypatch,
):
    provider = FlyAICliProvider(executable="flyai.cmd")
    stdout = b'{"status":0,"message":"success","data":{"itemList":[]}}\n'

    async def fake_run(*args):
        return 1, stdout, b"Assertion failed during Node shutdown"

    monkeypatch.setattr(provider, "_run", fake_run)
    result = await provider.search(
        FlightSearchQuery(
            origin_city="北京",
            destination_city="杭州",
            departure_date=date(2026, 8, 12),
        )
    )

    assert result == []


@pytest.mark.asyncio
async def test_cli_rejects_non_json_failure(monkeypatch):
    provider = FlyAICliProvider(executable="flyai.cmd")

    async def fake_run(*args):
        return 1, b"", b"authentication failed"

    monkeypatch.setattr(provider, "_run", fake_run)

    with pytest.raises(RuntimeError, match="authentication failed"):
        await provider.search(
            FlightSearchQuery(
                origin_city="北京",
                destination_city="杭州",
                departure_date=date(2026, 8, 12),
            )
        )


@pytest.mark.asyncio
async def test_self_transfer_verification_requeries_each_ticket(option_factory):
    first = option_factory("北京", "武汉", "08:00", "10:00", "300")
    second = option_factory("武汉", "杭州", "13:00", "14:30", "200")
    original = first.model_copy(
        update={
            "strategy_type": StrategyType.SELF_TRANSFER,
            "true_destination": "杭州",
            "ticketed_destination": "杭州",
            "segments": [*first.segments, *second.segments],
            "ticket_count": 2,
            "total_price_cny": Decimal("500"),
            "purchase_links": [
                "https://example.com/first",
                "https://example.com/second",
            ],
        }
    )
    calls = []

    async def search(query):
        calls.append((query.origin_city, query.destination_city))
        return [first] if query.destination_city == "武汉" else [second]

    verified = await verify_via_search(search, original)

    assert verified is not None
    assert calls == [("北京", "武汉"), ("武汉", "杭州")]
    assert verified.total_price_cny == Decimal("500")
```

- [ ] **Step 2: Define the provider protocol**

Create `src/flight_deals_mcp/providers/__init__.py`:

```python
"""航班数据源适配器。"""
```

Create `src/flight_deals_mcp/providers/base.py`:

```python
from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Protocol

from flight_deals_mcp.domain.models import (
    FlightOption,
    FlightSearchQuery,
    StrategyType,
)


class FlightProvider(Protocol):
    """隔离实时航班数据源，使路线算法不依赖飞猪实现。"""

    async def search(self, query: FlightSearchQuery) -> list[FlightOption]:
        raise NotImplementedError

    async def verify(self, option: FlightOption) -> FlightOption | None:
        raise NotImplementedError

    async def health_check(self) -> bool:
        raise NotImplementedError


SearchCallable = Callable[
    [FlightSearchQuery],
    Awaitable[list[FlightOption]],
]


async def verify_via_search(
    search: SearchCallable,
    option: FlightOption,
) -> FlightOption | None:
    """按原票结构重新搜索；自拼票必须分别核验每一张票。"""
    if option.strategy_type is StrategyType.SELF_TRANSFER:
        current_parts: list[FlightOption] = []
        for original_segment in option.segments:
            matches = await search(
                FlightSearchQuery(
                    origin_city=original_segment.origin_city,
                    destination_city=original_segment.destination_city,
                    departure_date=original_segment.departure_at.date(),
                    direct_only=True,
                )
            )
            current = next(
                (
                    candidate
                    for candidate in matches
                    if len(candidate.segments) == 1
                    and candidate.segments[0].flight_number
                    == original_segment.flight_number
                ),
                None,
            )
            if current is None:
                return None
            current_parts.append(current)
        return option.model_copy(
            update={
                "segments": [
                    segment
                    for part in current_parts
                    for segment in part.segments
                ],
                "total_price_cny": sum(
                    (part.total_price_cny for part in current_parts),
                    start=option.total_price_cny * 0,
                ),
                "purchase_links": [
                    link for part in current_parts for link in part.purchase_links
                ],
                "observed_at": max(part.observed_at for part in current_parts),
            }
        )

    query = FlightSearchQuery(
        origin_city=option.segments[0].origin_city,
        destination_city=option.ticketed_destination,
        departure_date=option.segments[0].departure_at.date(),
        transfer_city=(
            option.true_destination
            if option.strategy_type is StrategyType.HIDDEN_CITY
            else None
        ),
    )
    matches = await search(query)
    numbers = [segment.flight_number for segment in option.segments]
    return next(
        (
            candidate.model_copy(
                update={
                    "option_id": option.option_id,
                    "strategy_type": option.strategy_type,
                    "true_destination": option.true_destination,
                }
            )
            for candidate in matches
            if [segment.flight_number for segment in candidate.segments] == numbers
        ),
        None,
    )
```

- [ ] **Step 3: Implement the CLI adapter**

Create `src/flight_deals_mcp/providers/flyai_cli.py`:

```python
from __future__ import annotations

import asyncio
import json
import shutil

from flight_deals_mcp.domain.models import FlightOption, FlightSearchQuery
from flight_deals_mcp.providers.base import verify_via_search
from flight_deals_mcp.providers.normalizer import normalize_flyai


class FlyAICliProvider:
    """通过官方 CLI 获取数据；业务代码不依赖 Node.js 实现细节。"""

    def __init__(self, executable: str | None = None) -> None:
        self.executable = (
            executable or shutil.which("flyai") or shutil.which("flyai.cmd")
        )
        if not self.executable:
            raise RuntimeError("flyai CLI is not installed")

    async def _run(self, *args: str) -> tuple[int, bytes, bytes]:
        process = await asyncio.create_subprocess_exec(
            self.executable,
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await process.communicate()
        return process.returncode or 0, stdout, stderr

    async def search(self, query: FlightSearchQuery) -> list[FlightOption]:
        """运行官方 search-flight，并只接受结构完整的成功 JSON。"""
        args = [
            "search-flight",
            "--origin",
            query.origin_city,
            "--destination",
            query.destination_city,
            "--dep-date",
            query.departure_date.isoformat(),
            "--seat-class-name",
            "经济舱",
            "--sort-type",
            "3",
        ]
        if query.direct_only:
            args.extend(["--journey-type", "1"])
        if query.transfer_city:
            args.extend(["--journey-type", "2", "--transfer-city", query.transfer_city])

        returncode, stdout, stderr = await self._run(*args)
        try:
            payload = json.loads(stdout.decode("utf-8").strip().splitlines()[-1])
        except (IndexError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            detail = stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"flyai CLI failed: {detail}") from exc

        # Windows 上 CLI 可能在成功输出 JSON 后因 Node 关闭断言返回非零。
        # 只有业务状态明确成功时才忽略该进程退出码。
        if payload.get("status") != 0:
            detail = stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(
                f"flyai CLI returned {returncode}: {payload.get('message')} {detail}"
            )
        return normalize_flyai(payload, query)

    async def verify(self, option: FlightOption) -> FlightOption | None:
        return await verify_via_search(self.search, option)

    async def health_check(self) -> bool:
        return bool(self.executable)
```

- [ ] **Step 4: Implement the direct MCP adapter only with standard auth**

Create `src/flight_deals_mcp/providers/flyai_mcp.py`:

```python
from __future__ import annotations

import json
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from flight_deals_mcp.domain.models import FlightOption, FlightSearchQuery
from flight_deals_mcp.providers.base import verify_via_search
from flight_deals_mcp.providers.normalizer import normalize_flyai
from flight_deals_mcp.settings import Settings


class FlyAIMcpProvider:
    """使用标准 MCP 与正式 Bearer Key 直连；不模拟 CLI 私有签名。"""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def _call(self, name: str, arguments: dict[str, Any]) -> dict:
        headers = {
            "Authorization": (
                f"Bearer {self.settings.flyai_api_key.get_secret_value()}"
            )
        }
        async with streamable_http_client(
            self.settings.flyai_mcp_url,
            headers=headers,
        ) as (read_stream, write_stream, _):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                result = await session.call_tool(name, arguments)
                if result.isError or not result.content:
                    raise RuntimeError("FlyAI MCP tool call failed")
                text = getattr(result.content[0], "text", None)
                if not text:
                    raise RuntimeError("FlyAI MCP returned no JSON text")
                return json.loads(text)

    async def search(self, query: FlightSearchQuery) -> list[FlightOption]:
        arguments: dict[str, Any] = {
            "origin": query.origin_city,
            "destination": query.destination_city,
            "depDate": query.departure_date.isoformat(),
            "seatClassName": "经济舱",
            "sortType": 3,
            "limit": 10,
        }
        if query.direct_only:
            arguments["journeyType"] = 1
        if query.transfer_city:
            arguments.update(journeyType=2, transferCity=query.transfer_city)
        return normalize_flyai(await self._call("search_flight", arguments), query)

    async def verify(self, option: FlightOption) -> FlightOption | None:
        return await verify_via_search(self.search, option)

    async def health_check(self) -> bool:
        try:
            await self._call(
                "search_flight",
                {
                    "origin": "北京",
                    "destination": "杭州",
                    "depDate": "2026-08-12",
                    "limit": 1,
                },
            )
        except Exception:
            return False
        return True
```

- [ ] **Step 5: Run provider tests and commit**

Run:

```powershell
uv run pytest tests/test_flyai_cli.py tests/test_flyai_mcp.py -v
uv run ruff check src tests
git add flight-deals-mcp
git commit -m "feat: add FlyAI provider adapters"
```

Expected: tests PASS. Live network tests remain opt-in.

---

### Task 4: Generate bounded date, transfer, and hidden-city candidates

**Files:**
- Create: `flight-deals-mcp/src/flight_deals_mcp/route_engine/__init__.py`
- Create: `flight-deals-mcp/src/flight_deals_mcp/route_engine/candidate_generator.py`
- Create: `flight-deals-mcp/src/flight_deals_mcp/data/airports.json`
- Create: `flight-deals-mcp/src/flight_deals_mcp/data/onward_destinations.json`
- Create: `flight-deals-mcp/src/flight_deals_mcp/data/__init__.py`
- Create: `flight-deals-mcp/tests/test_candidate_generator.py`

**Interfaces:**
- Produces: `CandidateGenerator.date_queries(request)`
- Produces: `CandidateGenerator.self_transfer_hubs(request)`
- Produces: `CandidateGenerator.hidden_city_queries(request)`

- [ ] **Step 1: Write bounded-generation tests**

Create `tests/test_candidate_generator.py`:

```python
from datetime import date

from flight_deals_mcp.domain.models import RiskPreference, SearchRequest
from flight_deals_mcp.route_engine.candidate_generator import CandidateGenerator


def test_date_flex_generates_previous_requested_and_next_day():
    request = SearchRequest(
        origin_city="北京",
        destination_city="杭州",
        departure_date=date(2026, 8, 12),
        date_flex_days=1,
    )

    dates = [query.departure_date for query in CandidateGenerator().date_queries(request)]

    assert dates == [date(2026, 8, 11), date(2026, 8, 12), date(2026, 8, 13)]


def test_hidden_city_requires_exploratory_and_no_checked_baggage():
    generator = CandidateGenerator()
    conservative = SearchRequest(
        origin_city="北京",
        destination_city="杭州",
        departure_date=date(2026, 8, 12),
    )
    exploratory = conservative.model_copy(
        update={"risk_preference": RiskPreference.EXPLORATORY}
    )

    assert generator.hidden_city_queries(conservative) == []
    assert 0 < len(generator.hidden_city_queries(exploratory)) <= 10
```

- [ ] **Step 2: Add deterministic seed data**

Create `src/flight_deals_mcp/data/__init__.py`:

```python
"""随 Python 包发布的机场与候选目的地静态数据。"""
```

Create `src/flight_deals_mcp/data/airports.json`:

```json
{
  "北京": ["PEK", "PKX"],
  "上海": ["PVG", "SHA"],
  "成都": ["CTU", "TFU"],
  "杭州": ["HGH"],
  "广州": ["CAN"],
  "深圳": ["SZX"],
  "西安": ["XIY"],
  "重庆": ["CKG"],
  "武汉": ["WUH"],
  "南京": ["NKG"],
  "长沙": ["CSX"],
  "昆明": ["KMG"],
  "厦门": ["XMN"],
  "青岛": ["TAO"],
  "郑州": ["CGO"]
}
```

Create `src/flight_deals_mcp/data/onward_destinations.json`:

```json
{
  "北京": ["哈尔滨", "沈阳", "大连", "呼和浩特", "太原"],
  "上海": ["青岛", "大连", "厦门", "福州", "温州"],
  "成都": ["拉萨", "昆明", "西宁", "兰州", "乌鲁木齐"],
  "杭州": ["武汉", "长沙", "广州", "深圳", "厦门", "重庆", "成都", "西安"],
  "广州": ["海口", "三亚", "南宁", "昆明", "贵阳"],
  "深圳": ["海口", "三亚", "南宁", "昆明", "重庆"],
  "西安": ["兰州", "西宁", "银川", "乌鲁木齐", "成都"],
  "重庆": ["成都", "昆明", "贵阳", "拉萨", "西安"],
  "武汉": ["杭州", "南京", "上海", "长沙", "广州"],
  "南京": ["青岛", "大连", "厦门", "福州", "广州"]
}
```

- [ ] **Step 3: Implement the generator**

Create `src/flight_deals_mcp/route_engine/__init__.py`:

```python
"""受约束的路线候选生成与衔接校验。"""
```

Create `src/flight_deals_mcp/route_engine/candidate_generator.py`:

```python
from __future__ import annotations

import json
from datetime import timedelta
from importlib.resources import files

from flight_deals_mcp.domain.models import (
    FlightSearchQuery,
    RiskPreference,
    SearchRequest,
)

DEFAULT_HUBS = ["上海", "广州", "深圳", "成都", "重庆", "武汉", "西安", "南京"]


class CandidateGenerator:
    """按固定预算生成候选，防止路线扩展造成查询数量爆炸。"""

    def __init__(self) -> None:
        data_dir = files("flight_deals_mcp.data")
        self.onward = json.loads(
            data_dir.joinpath("onward_destinations.json").read_text(encoding="utf-8")
        )

    def date_queries(self, request: SearchRequest) -> list[FlightSearchQuery]:
        """按日期顺序生成最多 3 个普通搜索。"""
        offsets = range(-request.date_flex_days, request.date_flex_days + 1)
        return [
            FlightSearchQuery(
                origin_city=request.origin_city,
                destination_city=request.destination_city,
                departure_date=request.departure_date + timedelta(days=offset),
            )
            for offset in offsets
        ]

    def self_transfer_hubs(self, request: SearchRequest) -> list[str]:
        """排除出发地和目的地后，最多返回 8 个枢纽。"""
        return [
            city
            for city in DEFAULT_HUBS
            if city not in {request.origin_city, request.destination_city}
        ][:8]

    def hidden_city_queries(self, request: SearchRequest) -> list[FlightSearchQuery]:
        """只有用户明确接受高风险且无托运行李时才生成隐藏城市查询。"""
        if (
            request.risk_preference is not RiskPreference.EXPLORATORY
            or request.checked_baggage
        ):
            return []
        destinations = self.onward.get(request.destination_city, [])[:10]
        return [
            FlightSearchQuery(
                origin_city=request.origin_city,
                destination_city=ticketed_destination,
                departure_date=request.departure_date,
                transfer_city=request.destination_city,
            )
            for ticketed_destination in destinations
            if ticketed_destination != request.origin_city
        ]
```

- [ ] **Step 4: Run and commit**

```powershell
uv run pytest tests/test_candidate_generator.py -v
uv run ruff check src tests
git add flight-deals-mcp
git commit -m "feat: generate bounded route candidates"
```

Expected: tests PASS.

---

### Task 5: Validate connections, classify risk, and rank options

**Files:**
- Create: `flight-deals-mcp/tests/conftest.py`
- Create: `flight-deals-mcp/src/flight_deals_mcp/route_engine/connection_validator.py`
- Create: `flight-deals-mcp/src/flight_deals_mcp/domain/risk.py`
- Create: `flight-deals-mcp/src/flight_deals_mcp/domain/ranking.py`
- Create: `flight-deals-mcp/tests/test_connection_validator.py`
- Create: `flight-deals-mcp/tests/test_risk.py`
- Create: `flight-deals-mcp/tests/test_ranking.py`

**Interfaces:**
- Produces: `combine_self_transfer(first, second) -> FlightOption | None`
- Produces: `apply_risk(option, request) -> FlightOption | None`
- Produces: `rank_options(options, baseline, request) -> list[FlightOption]`

- [ ] **Step 1: Create a reusable option factory and failing business-rule tests**

Create `tests/conftest.py`:

```python
from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from flight_deals_mcp.domain.models import (
    FlightOption,
    FlightSegment,
    RiskLevel,
    StrategyType,
)


class OptionFactory:
    def __call__(
        self,
        origin: str,
        destination: str,
        departure_time: str,
        arrival_time: str,
        price: str,
    ) -> FlightOption:
        departure = datetime.fromisoformat(f"2026-08-12T{departure_time}:00")
        arrival_day = date(2026, 8, 13) if arrival_time < departure_time else date(2026, 8, 12)
        arrival = datetime.fromisoformat(f"{arrival_day.isoformat()}T{arrival_time}:00")
        segment = FlightSegment(
            origin_city=origin,
            origin_airport={"北京": "PKX", "武汉": "WUH"}.get(origin, origin),
            destination_city=destination,
            destination_airport={"武汉": "WUH", "杭州": "HGH"}.get(
                destination, destination
            ),
            departure_at=departure,
            arrival_at=arrival,
            airline="测试航司",
            flight_number=f"T{departure_time.replace(':', '')}",
            cabin="经济舱",
        )
        return FlightOption(
            option_id=f"{origin}-{destination}-{departure_time}",
            strategy_type=StrategyType.OFFICIAL,
            true_destination=destination,
            ticketed_destination=destination,
            segments=[segment],
            total_price_cny=Decimal(price),
            total_duration_minutes=int(
                (arrival - departure).total_seconds() / 60
            ),
            purchase_links=["https://example.com/buy"],
            observed_at=datetime.now(UTC),
        )

    def official(self, *, price: str, duration: int) -> FlightOption:
        option = self("北京", "杭州", "08:00", "10:00", price)
        return option.model_copy(update={"total_duration_minutes": duration})

    def self_transfer(self, *, price: str, duration: int) -> FlightOption:
        option = self("北京", "杭州", "08:00", "13:00", price)
        return option.model_copy(
            update={
                "strategy_type": StrategyType.SELF_TRANSFER,
                "risk_level": RiskLevel.MEDIUM,
                "total_duration_minutes": duration,
                "ticket_count": 2,
            }
        )

    def hidden_city(self) -> FlightOption:
        first = self("北京", "杭州", "08:00", "10:00", "420")
        second = self("杭州", "武汉", "13:00", "14:30", "0")
        return first.model_copy(
            update={
                "strategy_type": StrategyType.HIDDEN_CITY,
                "true_destination": "杭州",
                "ticketed_destination": "武汉",
                "segments": [*first.segments, *second.segments],
                "risk_level": RiskLevel.HIGH,
            }
        )


@pytest.fixture
def option_factory() -> OptionFactory:
    return OptionFactory()
```

Create `tests/test_connection_validator.py`:

```python
from decimal import Decimal

from flight_deals_mcp.domain.models import RiskLevel
from flight_deals_mcp.route_engine.connection_validator import (
    combine_self_transfer,
)


def test_self_transfer_rejects_connection_under_150_minutes(option_factory):
    first = option_factory("北京", "武汉", "08:00", "10:00", "300")
    second = option_factory("武汉", "杭州", "11:59", "13:30", "200")

    assert combine_self_transfer(first, second) is None


def test_self_transfer_combines_safe_connection(option_factory):
    first = option_factory("北京", "武汉", "08:00", "10:00", "300")
    second = option_factory("武汉", "杭州", "13:00", "14:30", "200")

    combined = combine_self_transfer(first, second)

    assert combined is not None
    assert combined.total_price_cny == Decimal("500")
    assert combined.ticket_count == 2
    assert combined.risk_level is RiskLevel.MEDIUM
```

Create `tests/test_risk.py`:

```python
from datetime import date

from flight_deals_mcp.domain.models import (
    RiskPreference,
    SearchRequest,
)
from flight_deals_mcp.domain.risk import apply_risk


def test_hidden_city_is_removed_when_checked_baggage(option_factory):
    option = option_factory.hidden_city()
    request = SearchRequest(
        origin_city="北京",
        destination_city="杭州",
        departure_date=date(2026, 8, 12),
        checked_baggage=True,
        risk_preference=RiskPreference.EXPLORATORY,
    )

    assert apply_risk(option, request) is None
```

Create `tests/test_ranking.py`:

```python
from datetime import date
from decimal import Decimal

from flight_deals_mcp.domain.models import (
    RiskPreference,
    SearchRequest,
    StrategyType,
)
from flight_deals_mcp.domain.ranking import rank_options


def test_ranker_applies_time_and_self_transfer_penalties(option_factory):
    baseline = option_factory.official(price="700", duration=120)
    cheaper_split = option_factory.self_transfer(price="500", duration=300)
    request = SearchRequest(
        origin_city="北京",
        destination_city="杭州",
        departure_date=date(2026, 8, 12),
        risk_preference=RiskPreference.BALANCED,
    )

    ranked = rank_options([baseline, cheaper_split], baseline, request)

    assert ranked[0].strategy_type is StrategyType.OFFICIAL
    assert ranked[1].score == Decimal("40")  # 200 saving - 60 time - 100 risk
```

- [ ] **Step 2: Implement connection validation**

Create `src/flight_deals_mcp/route_engine/connection_validator.py`:

```python
from __future__ import annotations

import hashlib
from datetime import timedelta

from flight_deals_mcp.domain.models import (
    FlightOption,
    RiskLevel,
    StrategyType,
)

MIN_SELF_TRANSFER = timedelta(minutes=150)
MIN_AIRPORT_CHANGE = timedelta(minutes=240)


def combine_self_transfer(
    first: FlightOption,
    second: FlightOption,
) -> FlightOption | None:
    """组合两张独立票；衔接不足时返回 None，避免生成不可执行方案。"""
    first_arrival = first.segments[-1].arrival_at
    second_departure = second.segments[0].departure_at
    if first.segments[-1].destination_city != second.segments[0].origin_city:
        return None
    airport_change = (
        first.segments[-1].destination_airport
        != second.segments[0].origin_airport
    )
    minimum = MIN_AIRPORT_CHANGE if airport_change else MIN_SELF_TRANSFER
    if second_departure - first_arrival < minimum:
        return None

    segments = [*first.segments, *second.segments]
    identity = "|".join(
        f"{segment.flight_number}:{segment.departure_at.isoformat()}"
        for segment in segments
    )
    return FlightOption(
        option_id=hashlib.sha256(identity.encode()).hexdigest()[:16],
        strategy_type=StrategyType.SELF_TRANSFER,
        true_destination=second.true_destination,
        ticketed_destination=second.ticketed_destination,
        segments=segments,
        ticket_count=2,
        total_price_cny=first.total_price_cny + second.total_price_cny,
        total_duration_minutes=int(
            (segments[-1].arrival_at - segments[0].departure_at).total_seconds() / 60
        ),
        requires_airport_change=airport_change,
        checked_baggage_compatible=True,
        risk_level=RiskLevel.MEDIUM,
        risk_reasons=["两张独立机票没有联程保护", "托运行李可能需要重新办理"],
        purchase_links=[*first.purchase_links, *second.purchase_links],
        observed_at=max(first.observed_at, second.observed_at),
    )
```

- [ ] **Step 3: Implement risk rules**

Create `src/flight_deals_mcp/domain/risk.py`:

```python
from __future__ import annotations

from flight_deals_mcp.domain.models import (
    FlightOption,
    RiskLevel,
    RiskPreference,
    SearchRequest,
    StrategyType,
)


def apply_risk(
    option: FlightOption,
    request: SearchRequest,
) -> FlightOption | None:
    """根据用户约束过滤方案，并补充不能省略的业务风险。"""
    if option.total_duration_minutes > request.max_duration_hours * 60:
        return None

    if option.strategy_type is StrategyType.HIDDEN_CITY:
        # 隐藏城市票只有在单程、无托运行李且用户明确接受高风险时才展示。
        if (
            request.checked_baggage
            or request.risk_preference is not RiskPreference.EXPLORATORY
        ):
            return None
        return option.model_copy(
            update={
                "checked_baggage_compatible": False,
                "risk_level": RiskLevel.HIGH,
                "risk_reasons": [
                    "航变可能绕过真实目的地",
                    "未使用航段可能导致后续票联失效",
                    "航司可能按实际行程重新计价",
                    "托运行李可能运往票面目的地",
                ],
            }
        )
    return option
```

- [ ] **Step 4: Implement deterministic ranking**

Create `src/flight_deals_mcp/domain/ranking.py`:

```python
from __future__ import annotations

from decimal import Decimal

from flight_deals_mcp.domain.models import (
    FlightOption,
    RiskPreference,
    RiskLevel,
    SearchRequest,
    StrategyType,
)

SELF_TRANSFER_PENALTY = {
    RiskPreference.CONSERVATIVE: Decimal("200"),
    RiskPreference.BALANCED: Decimal("100"),
    RiskPreference.EXPLORATORY: Decimal("50"),
}


def rank_options(
    options: list[FlightOption],
    baseline: FlightOption,
    request: SearchRequest,
) -> list[FlightOption]:
    """用可解释分值排序；分值仅用于比较，不代表真实货币损失。"""
    ranked: list[FlightOption] = []
    for option in options:
        saving = baseline.total_price_cny - option.total_price_cny
        extra_hours = max(
            0,
            option.total_duration_minutes - baseline.total_duration_minutes,
        ) / 60
        penalty = Decimal(str(extra_hours)) * Decimal("20")
        if option.requires_airport_change:
            penalty += Decimal("80")
        if option.strategy_type is StrategyType.SELF_TRANSFER:
            penalty += SELF_TRANSFER_PENALTY[request.risk_preference]
        if option.strategy_type is StrategyType.HIDDEN_CITY:
            penalty += Decimal("300")
        ranked.append(
            option.model_copy(
                update={
                    "baseline_savings_cny": saving,
                    "score": saving - penalty,
                }
            )
        )
    return sorted(
        ranked,
        key=lambda option: (
            {
                RiskLevel.LOW: 0,
                RiskLevel.MEDIUM: 1,
                RiskLevel.HIGH: 2,
            }[option.risk_level],
            -(option.score or Decimal("-999999")),
            option.total_price_cny,
        ),
    )
```

- [ ] **Step 5: Run focused tests, fix the exact expected score, and commit**

Run:

```powershell
uv run pytest tests/test_connection_validator.py tests/test_risk.py tests/test_ranking.py -v
uv run ruff check src tests
git add flight-deals-mcp
git commit -m "feat: validate and rank expanded routes"
```

Expected: all tests PASS. The score assertion is `40` because `200 - 60 - 100 = 40`.

---

### Task 6: Add SQLite search snapshots and expiry

**Files:**
- Create: `flight-deals-mcp/src/flight_deals_mcp/storage/__init__.py`
- Create: `flight-deals-mcp/src/flight_deals_mcp/storage/cache.py`
- Create: `flight-deals-mcp/tests/test_cache.py`

**Interfaces:**
- Produces: `SearchCache.initialize()`
- Produces: `SearchCache.put_raw(search_id, request_json, result_json, created_at=None)`
- Produces: `SearchCache.get_raw(search_id, allow_expired=False)`

- [ ] **Step 1: Write expiry tests**

Create `tests/test_cache.py`:

```python
from datetime import UTC, datetime, timedelta

import pytest

from flight_deals_mcp.storage.cache import SearchCache


@pytest.mark.asyncio
async def test_cache_hides_expired_search(tmp_path):
    cache = SearchCache(tmp_path / "cache.db", ttl_seconds=300)
    await cache.initialize()
    old = datetime.now(UTC) - timedelta(seconds=301)
    await cache.put_raw("search-1", "{}", "{}", created_at=old)

    assert await cache.get_raw("search-1") is None
    assert await cache.get_raw("search-1", allow_expired=True) is not None
```

- [ ] **Step 2: Implement the cache**

Create `src/flight_deals_mcp/storage/__init__.py`:

```python
"""短时搜索快照存储。"""
```

Create `src/flight_deals_mcp/storage/cache.py`:

```python
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import aiosqlite


class SearchCache:
    """保存搜索快照；普通读取隐藏过期结果，核验可读取旧快照作对比。"""

    def __init__(self, path: Path, ttl_seconds: int = 300) -> None:
        self.path = path
        self.ttl = timedelta(seconds=ttl_seconds)

    async def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS searches (
                    search_id TEXT PRIMARY KEY,
                    request_json TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            await db.commit()

    async def put_raw(
        self,
        search_id: str,
        request_json: str,
        result_json: str,
        *,
        created_at: datetime | None = None,
    ) -> None:
        created_at = created_at or datetime.now(UTC)
        async with aiosqlite.connect(self.path) as db:
            await db.execute(
                """
                INSERT OR REPLACE INTO searches
                (search_id, request_json, result_json, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (search_id, request_json, result_json, created_at.isoformat()),
            )
            await db.commit()

    async def get_raw(
        self,
        search_id: str,
        *,
        allow_expired: bool = False,
    ) -> tuple[str, str] | None:
        async with aiosqlite.connect(self.path) as db:
            cursor = await db.execute(
                "SELECT request_json, result_json, created_at FROM searches WHERE search_id = ?",
                (search_id,),
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        created_at = datetime.fromisoformat(row[2])
        if not allow_expired and datetime.now(UTC) - created_at > self.ttl:
            return None
        return row[0], row[1]
```

- [ ] **Step 3: Run and commit**

```powershell
uv run pytest tests/test_cache.py -v
uv run ruff check src tests
git add flight-deals-mcp
git commit -m "feat: persist short-lived search snapshots"
```

Expected: tests PASS.

---

### Task 7: Orchestrate baseline, date, self-transfer, and hidden-city searches

**Files:**
- Create: `flight-deals-mcp/src/flight_deals_mcp/services/__init__.py`
- Create: `flight-deals-mcp/src/flight_deals_mcp/services/search_service.py`
- Create: `flight-deals-mcp/tests/test_search_service.py`
- Modify: `flight-deals-mcp/src/flight_deals_mcp/domain/models.py`

**Interfaces:**
- Produces: `SearchCoverage`, `FlightSearchResult`
- Produces: `SearchService.find(request) -> FlightSearchResult`

- [ ] **Step 1: Add result models and a failing orchestration test**

Add to `domain/models.py`:

```python
class SearchCoverage(BaseModel):
    completed: list[str] = Field(default_factory=list)
    failed: list[str] = Field(default_factory=list)
    skipped: list[str] = Field(default_factory=list)


class FlightSearchResult(BaseModel):
    search_id: str
    coverage: SearchCoverage
    baseline: FlightOption | None
    options: list[FlightOption]
    warnings: list[str] = Field(default_factory=list)
    searched_at: datetime
```

Create `tests/test_search_service.py`:

```python
from datetime import date

import pytest

from flight_deals_mcp.domain.models import (
    FlightOption,
    FlightSearchQuery,
    RiskPreference,
    SearchRequest,
)
from flight_deals_mcp.route_engine.candidate_generator import CandidateGenerator
from flight_deals_mcp.services.search_service import SearchService
from flight_deals_mcp.storage.cache import SearchCache


class PartialProvider:
    def __init__(self, baseline: FlightOption) -> None:
        self.baseline = baseline
        self.fail_destinations: set[str] = set()

    async def search(self, query: FlightSearchQuery) -> list[FlightOption]:
        if query.destination_city in self.fail_destinations:
            raise RuntimeError("simulated provider failure")
        if (
            query.origin_city == "北京"
            and query.destination_city == "杭州"
            and query.departure_date == date(2026, 8, 12)
        ):
            return [self.baseline]
        return []

    async def verify(self, option: FlightOption) -> FlightOption | None:
        return option

    async def health_check(self) -> bool:
        return True


@pytest.mark.asyncio
async def test_search_returns_partial_results_when_hidden_city_fails(
    option_factory,
    tmp_path,
):
    provider = PartialProvider(option_factory.official(price="700", duration=120))
    provider.fail_destinations.add("武汉")
    cache = SearchCache(tmp_path / "cache.db")
    await cache.initialize()
    service = SearchService(
        provider,
        CandidateGenerator(),
        cache,
        concurrency=4,
        timeout_seconds=60,
    )
    request = SearchRequest(
        origin_city="北京",
        destination_city="杭州",
        departure_date=date(2026, 8, 12),
        risk_preference=RiskPreference.EXPLORATORY,
    )

    result = await service.find(request)

    assert result.baseline is not None
    assert "baseline" in result.coverage.completed
    assert any(name.startswith("hidden_city:武汉") for name in result.coverage.failed)
    assert result.options
```

- [ ] **Step 2: Implement bounded concurrent orchestration**

Create `src/flight_deals_mcp/services/__init__.py`:

```python
"""搜索与核验应用服务。"""
```

Create `src/flight_deals_mcp/services/search_service.py` with:

```python
from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime

from flight_deals_mcp.domain.models import (
    FlightOption,
    FlightSearchQuery,
    FlightSearchResult,
    SearchCoverage,
    SearchRequest,
    StrategyType,
)
from flight_deals_mcp.domain.ranking import rank_options
from flight_deals_mcp.domain.risk import apply_risk
from flight_deals_mcp.providers.base import FlightProvider
from flight_deals_mcp.route_engine.candidate_generator import CandidateGenerator
from flight_deals_mcp.route_engine.connection_validator import combine_self_transfer
from flight_deals_mcp.storage.cache import SearchCache


class SearchService:
    """编排有限数量的实时查询；单个策略失败不抹掉已经完成的结果。"""

    def __init__(
        self,
        provider: FlightProvider,
        generator: CandidateGenerator,
        cache: SearchCache,
        *,
        concurrency: int = 4,
        timeout_seconds: int = 60,
    ) -> None:
        self.provider = provider
        self.generator = generator
        self.cache = cache
        self.semaphore = asyncio.Semaphore(concurrency)
        self.timeout_seconds = timeout_seconds

    async def _search(self, query: FlightSearchQuery) -> list[FlightOption]:
        async with self.semaphore:
            return await self.provider.search(query)

    async def find(self, request: SearchRequest) -> FlightSearchResult:
        search_id = str(uuid.uuid4())
        coverage = SearchCoverage()
        warnings: list[str] = []
        all_options: list[FlightOption] = []

        try:
            async with asyncio.timeout(self.timeout_seconds):
                date_queries = self.generator.date_queries(request)
                date_results = await asyncio.gather(
                    *(self._search(query) for query in date_queries),
                    return_exceptions=True,
                )
                for query, value in zip(date_queries, date_results, strict=True):
                    name = (
                        "baseline"
                        if query.departure_date == request.departure_date
                        else f"date:{query.departure_date.isoformat()}"
                    )
                    if isinstance(value, Exception):
                        coverage.failed.append(name)
                        continue
                    coverage.completed.append(name)
                    strategy = (
                        StrategyType.OFFICIAL
                        if name == "baseline"
                        else StrategyType.DATE_FLEX
                    )
                    all_options.extend(
                        option.model_copy(update={"strategy_type": strategy})
                        for option in value
                    )

                hidden_queries = self.generator.hidden_city_queries(request)
                hidden_results = await asyncio.gather(
                    *(self._search(query) for query in hidden_queries),
                    return_exceptions=True,
                )
                for query, value in zip(hidden_queries, hidden_results, strict=True):
                    name = f"hidden_city:{query.destination_city}"
                    if isinstance(value, Exception):
                        coverage.failed.append(name)
                        continue
                    coverage.completed.append(name)
                    for option in value:
                        if any(
                            segment.destination_city == request.destination_city
                            for segment in option.segments[:-1]
                        ):
                            all_options.append(
                                option.model_copy(
                                    update={
                                        "strategy_type": StrategyType.HIDDEN_CITY,
                                        "true_destination": request.destination_city,
                                    }
                                )
                            )
        except TimeoutError:
            warnings.append("搜索达到 60 秒预算，返回已完成的部分结果")

        baseline_candidates = [
            option
            for option in all_options
            if option.strategy_type is StrategyType.OFFICIAL
            and option.segments[0].departure_at.date() == request.departure_date
        ]
        baseline = min(
            baseline_candidates,
            key=lambda option: option.total_price_cny,
            default=None,
        )
        if baseline is None:
            warnings.append("当前数据源未返回目标日期的基准航班")
            ranked = []
        else:
            baseline_airports = (
                baseline.segments[0].origin_airport,
                baseline.segments[-1].destination_airport,
            )
            all_options = [
                option.model_copy(
                    update={"strategy_type": StrategyType.SAME_CITY_AIRPORT}
                )
                if (
                    option.strategy_type is StrategyType.OFFICIAL
                    and option.option_id != baseline.option_id
                    and (
                        option.segments[0].origin_airport,
                        option.segments[-1].destination_airport,
                    )
                    != baseline_airports
                )
                else option
                for option in all_options
            ]
            filtered = [
                safe
                for option in all_options
                if (safe := apply_risk(option, request)) is not None
            ]
            ranked = rank_options(filtered, baseline, request)[:10]

        result = FlightSearchResult(
            search_id=search_id,
            coverage=coverage,
            baseline=baseline,
            options=ranked,
            warnings=warnings,
            searched_at=datetime.now(UTC),
        )
        await self.cache.put_raw(
            search_id,
            request.model_dump_json(),
            result.model_dump_json(),
        )
        return result
```

- [ ] **Step 3: Add self-transfer expansion before hidden-city expansion**

In `SearchService.find`, after date results and before hidden-city results, add a helper that:

```python
async def _self_transfer_options(
    self,
    request: SearchRequest,
) -> tuple[list[FlightOption], int]:
    async def for_hub(hub: str) -> list[FlightOption]:
        first_query = FlightSearchQuery(
            origin_city=request.origin_city,
            destination_city=hub,
            departure_date=request.departure_date,
        )
        second_query = FlightSearchQuery(
            origin_city=hub,
            destination_city=request.destination_city,
            departure_date=request.departure_date,
        )
        first, second = await asyncio.gather(
            self._search(first_query),
            self._search(second_query),
        )
        hub_options: list[FlightOption] = []
        for first_option in first[:3]:
            for second_option in second[:3]:
                option = combine_self_transfer(first_option, second_option)
                if option is not None:
                    hub_options.append(option)
        return hub_options

    results = await asyncio.gather(
        *(for_hub(hub) for hub in self.generator.self_transfer_hubs(request)),
        return_exceptions=True,
    )
    options = [
        option
        for result in results
        if not isinstance(result, Exception)
        for option in result
    ]
    failures = sum(isinstance(result, Exception) for result in results)
    return options, failures
```

Call it inside the existing `asyncio.timeout` block with:

```python
self_transfer_options, self_transfer_failures = (
    await self._self_transfer_options(request)
)
all_options.extend(self_transfer_options)
coverage.completed.append("self_transfer")
if self_transfer_failures:
    coverage.failed.append(
        f"self_transfer:{self_transfer_failures}_hub_queries"
    )
```

If the outer 60-second timeout fires before this completes, the existing timeout handler
returns completed results and adds the incomplete-search warning.

- [ ] **Step 4: Run orchestration tests and commit**

```powershell
uv run pytest tests/test_search_service.py -v
uv run ruff check src tests
git add flight-deals-mcp
git commit -m "feat: orchestrate expanded flight searches"
```

Expected: tests PASS, including partial-result behavior.

---

### Task 8: Re-query and verify a selected option

**Files:**
- Create: `flight-deals-mcp/src/flight_deals_mcp/services/verification_service.py`
- Create: `flight-deals-mcp/tests/test_verification_service.py`
- Modify: `flight-deals-mcp/src/flight_deals_mcp/domain/models.py`

**Interfaces:**
- Produces: `VerificationResult`
- Produces: `VerificationService.verify(search_id, option_id)`

- [ ] **Step 1: Define verification output and failing tests**

Add to `domain/models.py`:

```python
class VerificationResult(BaseModel):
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
```

Create `tests/test_verification_service.py`:

```python
from datetime import UTC, datetime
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

    async def search(self, query):
        return [] if self.current is None else [self.current]

    async def verify(self, option):
        return self.current

    async def health_check(self):
        return True


async def make_snapshot(tmp_path, option: FlightOption):
    cache = SearchCache(tmp_path / "cache.db")
    await cache.initialize()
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
    )
    return cache, result


@pytest.mark.asyncio
async def test_verify_reports_price_change(option_factory, tmp_path):
    old_option = option_factory.official(price="700", duration=120)
    current = old_option.model_copy(
        update={"total_price_cny": old_option.total_price_cny + Decimal("80")}
    )
    cache, result_snapshot = await make_snapshot(tmp_path, old_option)
    service = VerificationService(VerificationProvider(current), cache)

    result = await service.verify(
        result_snapshot.search_id,
        old_option.option_id,
    )

    assert result.available is True
    assert result.price_change_cny == Decimal("80")
    assert "价格已上涨" in result.recommendation


@pytest.mark.asyncio
async def test_verify_reports_unavailable(option_factory, tmp_path):
    old_option = option_factory.official(price="700", duration=120)
    cache, result_snapshot = await make_snapshot(tmp_path, old_option)

    result = await VerificationService(
        VerificationProvider(None), cache
    ).verify(result_snapshot.search_id, old_option.option_id)

    assert result.available is False
    assert result.current_price_cny is None
```

- [ ] **Step 2: Implement verification**

Create `src/flight_deals_mcp/services/verification_service.py`:

```python
from __future__ import annotations

from datetime import UTC, datetime

from flight_deals_mcp.domain.models import (
    FlightSearchResult,
    VerificationResult,
)
from flight_deals_mcp.providers.base import FlightProvider
from flight_deals_mcp.storage.cache import SearchCache


class VerificationService:
    """绕过普通缓存重新核价，并把价格或航段变化明确返回给 AI。"""

    def __init__(self, provider: FlightProvider, cache: SearchCache) -> None:
        self.provider = provider
        self.cache = cache

    async def verify(self, search_id: str, option_id: str) -> VerificationResult:
        snapshot = await self.cache.get_raw(search_id, allow_expired=True)
        if snapshot is None:
            raise KeyError("search_id not found")
        _, result_json = snapshot
        original_result = FlightSearchResult.model_validate_json(result_json)
        original = next(
            (option for option in original_result.options if option.option_id == option_id),
            None,
        )
        if original is None:
            raise KeyError("option_id not found")

        current = await self.provider.verify(original)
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
                verified_at=datetime.now(UTC),
                recommendation="当前数据源已无法找到该商品，请重新搜索",
            )

        old_numbers = [segment.flight_number for segment in original.segments]
        new_numbers = [segment.flight_number for segment in current.segments]
        change = current.total_price_cny - original.total_price_cny
        if old_numbers != new_numbers:
            recommendation = "航段已经变化，不应沿用原推荐结论"
        elif change > 0:
            recommendation = f"价格已上涨 {change} 元，请重新比较"
        else:
            recommendation = "航段与价格仍可用，可以打开最新购买链接"
        return VerificationResult(
            search_id=search_id,
            option_id=option_id,
            available=True,
            old_price_cny=original.total_price_cny,
            current_price_cny=current.total_price_cny,
            price_change_cny=change,
            segments_changed=old_numbers != new_numbers,
            purchase_links=current.purchase_links,
            verified_at=datetime.now(UTC),
            recommendation=recommendation,
        )
```

- [ ] **Step 3: Run and commit**

```powershell
uv run pytest tests/test_verification_service.py -v
uv run ruff check src tests
git add flight-deals-mcp
git commit -m "feat: verify selected flight options"
```

Expected: tests PASS.

---

### Task 9: Expose the two FastMCP tools

**Files:**
- Create: `flight-deals-mcp/src/flight_deals_mcp/server.py`
- Create: `flight-deals-mcp/tests/test_mcp_tools.py`

**Interfaces:**
- Produces MCP tool: `find_flight_options`
- Produces MCP tool: `verify_flight_option`
- Produces CLI entry point: `flight-deals-mcp`

- [ ] **Step 1: Write an in-memory MCP test**

Create `tests/test_mcp_tools.py`:

```python
import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from flight_deals_mcp.server import create_server


class StubSearchService:
    async def find(self, request):
        raise AssertionError("tool listing must not execute search")


class StubVerificationService:
    async def verify(self, search_id, option_id):
        raise AssertionError("tool listing must not execute verification")


@pytest.mark.asyncio
async def test_server_exposes_exactly_two_tools():
    server = create_server(StubSearchService(), StubVerificationService())

    async with create_connected_server_and_client_session(server) as session:
        tools = await session.list_tools()

    assert {tool.name for tool in tools.tools} == {
        "find_flight_options",
        "verify_flight_option",
    }
```

- [ ] **Step 2: Implement server construction and Chinese tool docs**

Create `src/flight_deals_mcp/server.py`:

```python
from __future__ import annotations

import asyncio
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from flight_deals_mcp.domain.models import (
    FlightSearchResult,
    RiskPreference,
    SearchRequest,
    VerificationResult,
)
from flight_deals_mcp.providers.flyai_cli import FlyAICliProvider
from flight_deals_mcp.route_engine.candidate_generator import CandidateGenerator
from flight_deals_mcp.services.search_service import SearchService
from flight_deals_mcp.services.verification_service import VerificationService
from flight_deals_mcp.settings import Settings
from flight_deals_mcp.storage.cache import SearchCache


def create_server(
    search_service: SearchService,
    verification_service: VerificationService,
) -> FastMCP:
    """创建只包含搜索与核验工具的本地 MCP Server。"""
    mcp = FastMCP(
        "国内低价航班路线发现器",
        instructions=(
            "先调用 find_flight_options 比较方案；用户准备购买前必须调用 "
            "verify_flight_option。隐藏城市结果属于高风险信息。"
        ),
    )

    @mcp.tool()
    async def find_flight_options(
        origin_city: str,
        destination_city: str,
        departure_date: str,
        date_flex_days: int = 0,
        checked_baggage: bool = False,
        max_duration_hours: int = 12,
        risk_preference: RiskPreference = RiskPreference.CONSERVATIVE,
    ) -> FlightSearchResult:
        """搜索直飞、联程、日期扩展、自拼和符合条件的隐藏城市方案。"""
        request = SearchRequest(
            origin_city=origin_city,
            destination_city=destination_city,
            departure_date=departure_date,
            date_flex_days=date_flex_days,
            checked_baggage=checked_baggage,
            max_duration_hours=max_duration_hours,
            risk_preference=risk_preference,
        )
        return await search_service.find(request)

    @mcp.tool()
    async def verify_flight_option(
        search_id: str,
        option_id: str,
    ) -> VerificationResult:
        """购买前重新核验价格、库存、航段和最新购买链接。"""
        return await verification_service.verify(search_id, option_id)

    return mcp


async def _build_default_server() -> FastMCP:
    settings = Settings.from_env()
    cache = SearchCache(Path(".local/flight-deals.db"), settings.cache_ttl_seconds)
    await cache.initialize()

    # 数据接入决策文档选择 official_cli 时使用 CLI Provider。
    # 若里程碑确认 direct_mcp 可用，只替换这里的 Provider 构造。
    provider = FlyAICliProvider()
    search = SearchService(
        provider,
        CandidateGenerator(),
        cache,
        concurrency=settings.provider_concurrency,
        timeout_seconds=settings.search_timeout_seconds,
    )
    return create_server(search, VerificationService(provider, cache))


def main() -> None:
    """启动 stdio MCP；stdout 只能输出 MCP 协议消息。"""
    server = asyncio.run(_build_default_server())
    server.run(transport="stdio")
```

- [ ] **Step 3: Make provider selection explicit**

Update `Settings` with:

```python
provider_mode: str = "official_cli"
```

At the start of `from_env`, validate:

```python
provider_mode = os.getenv("FLIGHT_PROVIDER_MODE", "official_cli").strip()
if provider_mode not in {"direct_mcp", "official_cli"}:
    raise RuntimeError(
        "FLIGHT_PROVIDER_MODE must be direct_mcp or official_cli"
    )
```

Replace the existing `Settings` construction block in `Settings.from_env` with:

```python
return cls(
    flyai_mcp_url=os.getenv(
        "FLYAI_MCP_URL", "https://flyai.open.fliggy.com/mcp"
    ).strip(),
    flyai_api_key=SecretStr(api_key),
    provider_mode=provider_mode,
)
```

In `_build_default_server`, replace the fixed provider construction with:

```python
from flight_deals_mcp.providers.flyai_mcp import FlyAIMcpProvider

provider = (
    FlyAIMcpProvider(settings)
    if settings.provider_mode == "direct_mcp"
    else FlyAICliProvider()
)
```

Add to `tests/test_flyai_mcp.py`:

```python
import pytest


def test_settings_accept_direct_mcp_mode(monkeypatch):
    monkeypatch.setenv("FLYAI_API_KEY", "formal-test-key")
    monkeypatch.setenv("FLIGHT_PROVIDER_MODE", "direct_mcp")

    assert Settings.from_env().provider_mode == "direct_mcp"


def test_settings_reject_unknown_provider_mode(monkeypatch):
    monkeypatch.setenv("FLYAI_API_KEY", "formal-test-key")
    monkeypatch.setenv("FLIGHT_PROVIDER_MODE", "scraper")

    with pytest.raises(RuntimeError, match="must be direct_mcp or official_cli"):
        Settings.from_env()
```

- [ ] **Step 4: Run MCP tests and the inspector**

Run:

```powershell
uv run pytest tests/test_mcp_tools.py -v
uv run mcp dev src/flight_deals_mcp/server.py
```

Expected:

- Test lists exactly two tools.
- MCP Inspector opens and shows both tools with the documented schemas.
- A mocked or live `find_flight_options` call returns structured JSON without writing logs to stdout.

- [ ] **Step 5: Commit**

```powershell
git add flight-deals-mcp
git commit -m "feat: expose flight search MCP tools"
```

---

### Task 10: Finish acceptance coverage and user documentation

**Files:**
- Create: `flight-deals-mcp/README.md`
- Create: `flight-deals-mcp/tests/test_acceptance.py`
- Modify: all tests needed to reach the acceptance matrix

**Interfaces:**
- Documents installation and MCP client configuration.
- Produces one reproducible full test command.

- [ ] **Step 1: Add acceptance tests for the critical product rules**

Create `tests/test_acceptance.py`:

```python
from datetime import date

import pytest
from pydantic import ValidationError

from flight_deals_mcp.domain.models import (
    RiskLevel,
    RiskPreference,
    SearchRequest,
)
from flight_deals_mcp.domain.risk import apply_risk
from flight_deals_mcp.route_engine.candidate_generator import CandidateGenerator


def make_request(**changes) -> SearchRequest:
    values = {
        "origin_city": "北京",
        "destination_city": "杭州",
        "departure_date": date(2026, 8, 12),
    }
    values.update(changes)
    return SearchRequest(**values)


def test_checked_baggage_never_generates_hidden_city():
    request = make_request(
        checked_baggage=True,
        risk_preference=RiskPreference.EXPLORATORY,
    )

    assert CandidateGenerator().hidden_city_queries(request) == []


def test_balanced_mode_never_generates_hidden_city():
    request = make_request(risk_preference=RiskPreference.BALANCED)

    assert CandidateGenerator().hidden_city_queries(request) == []


def test_exploratory_mode_labels_hidden_city_high_risk(option_factory):
    request = make_request(risk_preference=RiskPreference.EXPLORATORY)

    option = apply_risk(option_factory.hidden_city(), request)

    assert option is not None
    assert option.risk_level is RiskLevel.HIGH
    assert option.checked_baggage_compatible is False
    assert len(option.risk_reasons) == 4


def test_option_without_https_purchase_link_is_rejected(option_factory):
    option = option_factory.official(price="700", duration=120)

    with pytest.raises(ValidationError, match="purchase links must use https"):
        type(option).model_validate(
            {
                **option.model_dump(),
                "purchase_links": ["http://example.com/unsafe"],
            }
        )


def test_search_request_schema_contains_no_identity_or_payment_fields():
    schema_text = str(SearchRequest.model_json_schema()).lower()

    for forbidden in ("name", "id_card", "identity", "phone", "payment"):
        assert forbidden not in schema_text
```

The earlier tests provide the remaining acceptance evidence:

- `test_search_returns_partial_results_when_hidden_city_fails` proves incomplete coverage is explicit.
- `test_verify_reports_price_change` proves verification performs a fresh provider call.
- `test_verify_reports_unavailable` proves stale cache data is not presented as current inventory.

- [ ] **Step 2: Write the README**

Create `README.md` containing:

```markdown
# 国内低价航班路线发现 MCP

## 能力

- 中国大陆境内单程、1 名成人、经济舱
- 直飞与官方联程基准
- 前后 1 天日期扩展
- 自拼中转
- 仅在无托运行李且 exploratory 模式下展示隐藏城市候选
- 购买前重新核价

## 安装

```powershell
uv sync
$env:FLYAI_API_KEY = "从飞猪 AI 开放平台复制的正式 Key"
```

若 `docs/data-access-decision.md` 选择 `official_cli`：

```powershell
npm install -g @fly-ai/flyai-cli@1.0.16
flyai config set FLYAI_API_KEY $env:FLYAI_API_KEY
$env:FLIGHT_PROVIDER_MODE = "official_cli"
```

若选择 `direct_mcp`：

```powershell
$env:FLIGHT_PROVIDER_MODE = "direct_mcp"
$env:FLYAI_MCP_URL = "https://flyai.open.fliggy.com/mcp"
```

## 启动

```powershell
uv run flight-deals-mcp
```

MCP 客户端以 `stdio` 启动上述命令。购买前必须调用
`verify_flight_option`，不得把首次搜索价格视为最终成交价。

## 测试

```powershell
uv run pytest -v
uv run ruff check .
```

## 风险

自拼票没有联程保护。隐藏城市票可能受航变、行李直挂、后续票联失效和
航司重新计价影响；系统只提供搜索与风险信息，不负责下单或售后。
```

- [ ] **Step 3: Run the full verification suite**

Run:

```powershell
uv run pytest -v
uv run ruff check .
uv build
```

Expected:

- All tests PASS.
- Ruff exits 0.
- `dist/flight_deals_mcp-0.1.0-py3-none-any.whl` is created.

- [ ] **Step 4: Run the 20–30 route manual matrix**

Use a dated worksheet or Markdown table with these columns:

```text
route | date | baseline price | expanded strategy | expanded price |
verified price | purchase link works | elapsed seconds | notes
```

Include at least:

```text
北京→杭州
上海→成都
广州→西安
深圳→武汉
成都→南京
重庆→上海
武汉→广州
杭州→北京
南京→昆明
西安→深圳
```

Run each route on two or three dates until the table contains 20–30 rows. A row is valid only when the displayed route, price, and purchase link are manually checked.

- [ ] **Step 5: Commit the finished MVP**

```powershell
git add flight-deals-mcp
git commit -m "docs: add MCP setup and acceptance guide"
```

---

## Final Verification

Before declaring the MVP complete:

```powershell
cd flight-deals-mcp
uv run pytest -v
uv run ruff check .
uv build
git status --short
```

Expected:

- Test suite is green.
- Lint is green.
- Wheel builds.
- `git status --short` shows no project files left uncommitted.
- The selected FlyAI data path is documented with real probe evidence.
- No API Key, CLI signing secret, passenger identity, or payment data appears in Git history.
