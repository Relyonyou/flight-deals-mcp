import asyncio
import importlib
import json
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from flight_deals_mcp.domain.models import (
    FlightSearchResult,
    SearchCoverage,
    SearchRequest,
    VerificationResult,
)
from flight_deals_mcp.server import create_server


class StubSearchService:
    def __init__(self) -> None:
        self.requests: list[SearchRequest] = []

    async def find(self, request: SearchRequest) -> FlightSearchResult:
        self.requests.append(request)
        return FlightSearchResult(
            search_id="search-1",
            coverage=SearchCoverage(completed=["baseline"]),
            baseline=None,
            options=[],
            warnings=[],
            searched_at=datetime(2026, 8, 1, tzinfo=UTC),
        )


class StubVerificationService:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def verify(self, search_id: str, option_id: str) -> VerificationResult:
        self.calls.append((search_id, option_id))
        return VerificationResult(
            search_id=search_id,
            option_id=option_id,
            available=True,
            old_price_cny=Decimal(700),
            current_price_cny=Decimal(680),
            price_change_cny=Decimal(-20),
            segments_changed=False,
            purchase_links=["https://example.com/latest"],
            verified_at=datetime(2026, 8, 1, tzinfo=UTC),
            recommendation="价格已下降，可以重新比较后购买。",
        )


@pytest.mark.asyncio
async def test_server_exposes_exactly_two_documented_tools():
    server = create_server(StubSearchService(), StubVerificationService())

    async with create_connected_server_and_client_session(server) as session:
        response = await session.list_tools()

    tools = {tool.name: tool for tool in response.tools}
    assert set(tools) == {"find_flight_options", "verify_flight_option"}
    assert "搜索" in tools["find_flight_options"].description
    assert "购买前" in tools["verify_flight_option"].description
    assert set(tools["find_flight_options"].inputSchema["properties"]) == {
        "origin_city",
        "destination_city",
        "departure_date",
        "date_flex_days",
        "checked_baggage",
        "max_duration_hours",
        "risk_preference",
    }


@pytest.mark.asyncio
async def test_find_tool_passes_fixed_mvp_request_and_returns_structured_json():
    search = StubSearchService()
    server = create_server(search, StubVerificationService())

    async with create_connected_server_and_client_session(server) as session:
        result = await session.call_tool(
            "find_flight_options",
            {
                "origin_city": "北京",
                "destination_city": "杭州",
                "departure_date": "2026-08-12",
                "date_flex_days": 1,
                "checked_baggage": False,
                "max_duration_hours": 10,
                "risk_preference": "balanced",
            },
        )

    assert result.isError is False
    assert result.structuredContent["search_id"] == "search-1"
    json.dumps(result.structuredContent)
    assert search.requests == [
        SearchRequest(
            origin_city="北京",
            destination_city="杭州",
            departure_date="2026-08-12",
            date_flex_days=1,
            checked_baggage=False,
            max_duration_hours=10,
            risk_preference="balanced",
        )
    ]
    # 单程、1 名成人和经济舱是 MVP 的固定条件，不开放为工具参数。
    assert not {"trip_type", "adult_count", "cabin"} & set(
        type(search.requests[0]).model_fields
    )


@pytest.mark.asyncio
async def test_verify_tool_returns_json_serializable_structured_result():
    verification = StubVerificationService()
    server = create_server(StubSearchService(), verification)

    async with create_connected_server_and_client_session(server) as session:
        result = await session.call_tool(
            "verify_flight_option",
            {"search_id": "search-1", "option_id": "option-1"},
        )

    assert result.isError is False
    assert result.structuredContent["current_price_cny"] == "680"
    json.dumps(result.structuredContent)
    assert verification.calls == [("search-1", "option-1")]


def test_main_runs_only_stdio_without_writing_application_output(monkeypatch, capsys):
    from flight_deals_mcp import server as server_module

    transports: list[str] = []

    class FakeServer:
        def run(self, *, transport: str) -> None:
            transports.append(transport)

    async def fake_build_default_server():
        return FakeServer()

    monkeypatch.setattr(server_module, "_build_default_server", fake_build_default_server)

    server_module.main()

    assert transports == ["stdio"]
    assert capsys.readouterr().out == ""


def test_import_does_not_build_runtime_dependencies(monkeypatch):
    from flight_deals_mcp import server as server_module

    monkeypatch.delenv("FLYAI_API_KEY", raising=False)
    monkeypatch.setattr(
        server_module.Settings,
        "from_env",
        lambda: (_ for _ in ()).throw(AssertionError("不得在导入时构造运行依赖")),
    )

    reloaded = importlib.reload(server_module)

    assert callable(reloaded.create_server)
    assert asyncio.iscoroutinefunction(reloaded._build_default_server)
