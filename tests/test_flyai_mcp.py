import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import SecretStr

from flight_deals_mcp.domain.models import FlightSearchQuery
from flight_deals_mcp.providers.flyai_mcp import FlyAIMcpProvider
from flight_deals_mcp.settings import Settings

FIXTURE_PATH = Path("tests/fixtures/flyai_search_success.json")
QUERY = FlightSearchQuery(
    origin_city="北京",
    destination_city="杭州",
    departure_date=date(2026, 8, 12),
)


def load_success_payload() -> dict:
    """读取完整 FlyAI 成功响应。"""
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def make_settings(*, timeout: int = 60) -> Settings:
    """构造不依赖环境变量的正式端点设置。"""
    return Settings(
        flyai_mcp_url="https://flyai.open.fliggy.com/mcp",
        flyai_api_key=SecretStr("formal-test-key"),
        search_timeout_seconds=timeout,
    )


def test_settings_use_official_flyai_endpoint(monkeypatch):
    monkeypatch.setenv("FLYAI_API_KEY", "formal-test-key")
    monkeypatch.delenv("FLYAI_MCP_URL", raising=False)

    settings = Settings.from_env()

    assert settings.flyai_mcp_url == "https://flyai.open.fliggy.com/mcp"
    assert settings.flyai_api_key.get_secret_value() == "formal-test-key"
    assert settings.provider_concurrency == 4
    assert settings.search_timeout_seconds == 60


@pytest.mark.asyncio
async def test_mcp_search_maps_arguments_and_normalizes_full_response(monkeypatch):
    provider = FlyAIMcpProvider(make_settings())
    calls = []

    async def fake_call(name, arguments):
        calls.append((name, arguments))
        return load_success_payload()

    monkeypatch.setattr(provider, "_call", fake_call)

    options = await provider.search(QUERY)

    assert calls == [
        (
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
    ]
    assert options[0].segments[0].flight_number == "JD5908"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("query", "expected"),
    [
        (QUERY.model_copy(update={"direct_only": True}), {"journeyType": 1}),
        (
            QUERY.model_copy(update={"destination_city": "广州", "transfer_city": "杭州"}),
            {"journeyType": 2, "transferCity": "杭州"},
        ),
    ],
)
async def test_mcp_maps_route_constraints(monkeypatch, query, expected):
    provider = FlyAIMcpProvider(make_settings())
    calls = []

    async def fake_call(name, arguments):
        calls.append((name, arguments))
        return {"status": 0, "message": "success", "data": {"itemList": []}}

    monkeypatch.setattr(provider, "_call", fake_call)

    await provider.search(query)

    assert {key: calls[0][1][key] for key in expected} == expected


@pytest.mark.asyncio
async def test_mcp_call_uses_only_standard_bearer_authorization(monkeypatch):
    provider = FlyAIMcpProvider(make_settings())
    connection = {}

    class FakeHttpContext:
        async def __aenter__(self):
            return "read-stream", "write-stream", None

        async def __aexit__(self, exc_type, exc, traceback):
            return False

    def fake_http_client(url, *, http_client):
        connection["url"] = url
        connection["authorization"] = http_client.headers["Authorization"]
        connection["private_headers"] = {
            name: value
            for name, value in http_client.headers.items()
            if name.lower().startswith("x-")
        }
        return FakeHttpContext()

    class FakeSession:
        def __init__(self, read_stream, write_stream):
            connection["streams"] = (read_stream, write_stream)

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return False

        async def initialize(self):
            connection["initialized"] = True

        async def call_tool(self, name, arguments):
            connection["tool"] = (name, arguments)
            return SimpleNamespace(
                isError=False,
                content=[SimpleNamespace(text=json.dumps(load_success_payload()))],
            )

    monkeypatch.setattr(
        "flight_deals_mcp.providers.flyai_mcp.streamable_http_client",
        fake_http_client,
    )
    monkeypatch.setattr(
        "flight_deals_mcp.providers.flyai_mcp.ClientSession",
        FakeSession,
    )

    payload = await provider._call("search_flight", {"origin": "北京"})

    assert payload == load_success_payload()
    assert connection == {
        "url": "https://flyai.open.fliggy.com/mcp",
        "authorization": "Bearer formal-test-key",
        "private_headers": {},
        "streams": ("read-stream", "write-stream"),
        "initialized": True,
        "tool": ("search_flight", {"origin": "北京"}),
    }


@pytest.mark.asyncio
async def test_mcp_rejects_invalid_json_text(monkeypatch):
    provider = FlyAIMcpProvider(make_settings())

    class FakeHttpContext:
        async def __aenter__(self):
            return "read-stream", "write-stream", None

        async def __aexit__(self, exc_type, exc, traceback):
            return False

    class FakeSession:
        def __init__(self, *args):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return False

        async def initialize(self):
            pass

        async def call_tool(self, name, arguments):
            return SimpleNamespace(
                isError=False,
                content=[SimpleNamespace(text="not-json")],
            )

    monkeypatch.setattr(
        "flight_deals_mcp.providers.flyai_mcp.streamable_http_client",
        lambda *args, **kwargs: FakeHttpContext(),
    )
    monkeypatch.setattr(
        "flight_deals_mcp.providers.flyai_mcp.ClientSession",
        FakeSession,
    )

    with pytest.raises(RuntimeError, match="invalid JSON"):
        await provider._call("search_flight", {})


@pytest.mark.asyncio
async def test_mcp_search_rejects_business_failure(monkeypatch):
    provider = FlyAIMcpProvider(make_settings())

    async def fake_call(name, arguments):
        return {"status": 503, "message": "unavailable", "data": {"itemList": []}}

    monkeypatch.setattr(provider, "_call", fake_call)

    with pytest.raises(ValueError, match="FlyAI returned failure: unavailable"):
        await provider.search(QUERY)


@pytest.mark.asyncio
async def test_mcp_timeout_has_provider_context(monkeypatch):
    provider = FlyAIMcpProvider(make_settings(timeout=1))

    class TimingOutHttpContext:
        async def __aenter__(self):
            raise TimeoutError

        async def __aexit__(self, exc_type, exc, traceback):
            return False

    monkeypatch.setattr(
        "flight_deals_mcp.providers.flyai_mcp.streamable_http_client",
        lambda *args, **kwargs: TimingOutHttpContext(),
    )

    with pytest.raises(RuntimeError, match="timed out after 1 seconds"):
        await provider._call("search_flight", {})
