import json
import logging
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import httpx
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


def make_settings(
    *,
    timeout: int = 60,
    url: str = "https://flyai.open.fliggy.com/mcp",
) -> Settings:
    """构造不依赖环境变量的正式端点设置。"""
    return Settings(
        flyai_mcp_url=url,
        flyai_api_key=SecretStr("formal-test-key"),
        provider_mode="direct_mcp",
        search_timeout_seconds=timeout,
    )


def install_fake_mcp_result(monkeypatch, result) -> None:
    """仅替换 MCP 网络边界，并让真实 provider 解析指定 SDK 结果。"""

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
            return result

    monkeypatch.setattr(
        "flight_deals_mcp.providers.flyai_mcp.streamable_http_client",
        lambda *args, **kwargs: FakeHttpContext(),
    )
    monkeypatch.setattr(
        "flight_deals_mcp.providers.flyai_mcp.ClientSession",
        FakeSession,
    )


def test_settings_use_official_flyai_endpoint(monkeypatch):
    monkeypatch.setenv("FLYAI_API_KEY", "formal-test-key")
    monkeypatch.delenv("FLYAI_MCP_URL", raising=False)

    settings = Settings.from_env()

    assert settings.flyai_mcp_url == "https://flyai.open.fliggy.com/mcp"
    assert settings.flyai_api_key.get_secret_value() == "formal-test-key"
    assert settings.provider_concurrency == 4
    assert settings.search_timeout_seconds == 60


def test_settings_allow_official_cli_experience_mode_without_api_key(monkeypatch):
    monkeypatch.delenv("FLYAI_API_KEY", raising=False)
    monkeypatch.delenv("FLIGHT_PROVIDER_MODE", raising=False)

    settings = Settings.from_env()

    assert settings.provider_mode == "official_cli"
    assert settings.flyai_api_key is None


def test_settings_accept_direct_mcp_mode_with_formal_key(monkeypatch):
    monkeypatch.setenv("FLYAI_API_KEY", "formal-test-key")
    monkeypatch.setenv("FLIGHT_PROVIDER_MODE", "direct_mcp")

    settings = Settings.from_env()

    assert settings.provider_mode == "direct_mcp"
    assert settings.flyai_api_key.get_secret_value() == "formal-test-key"


def test_settings_reject_direct_mcp_mode_without_formal_key(monkeypatch):
    monkeypatch.delenv("FLYAI_API_KEY", raising=False)
    monkeypatch.setenv("FLIGHT_PROVIDER_MODE", "direct_mcp")

    with pytest.raises(RuntimeError, match="FLYAI_API_KEY is required"):
        Settings.from_env()


def test_settings_reject_unknown_provider_mode(monkeypatch):
    monkeypatch.setenv("FLIGHT_PROVIDER_MODE", "scraper")

    with pytest.raises(
        RuntimeError,
        match="FLIGHT_PROVIDER_MODE must be direct_mcp or official_cli",
    ):
        Settings.from_env()


def test_mcp_provider_rejects_non_direct_mcp_mode():
    with pytest.raises(ValueError, match="direct_mcp"):
        FlyAIMcpProvider(
            Settings(
                flyai_mcp_url="https://flyai.open.fliggy.com/mcp",
                flyai_api_key=SecretStr("formal-test-key"),
                provider_mode="official_cli",
            )
        )


def test_mcp_provider_rejects_empty_api_key():
    with pytest.raises(ValueError, match="FLYAI_API_KEY"):
        FlyAIMcpProvider(
            Settings(
                flyai_mcp_url="https://flyai.open.fliggy.com/mcp",
                flyai_api_key=SecretStr("   "),
                provider_mode="direct_mcp",
            )
        )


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
    provider = FlyAIMcpProvider(make_settings(timeout=37))
    connection = {}

    class FakeHttpContext:
        async def __aenter__(self):
            return "read-stream", "write-stream", None

        async def __aexit__(self, exc_type, exc, traceback):
            return False

    def fake_http_client(url, *, http_client):
        connection["url"] = url
        connection["authorization"] = http_client.headers["Authorization"]
        connection["timeout"] = http_client.timeout
        connection["client"] = http_client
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
                structuredContent=None,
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
    assert connection["url"] == "https://flyai.open.fliggy.com/mcp"
    assert connection["authorization"] == "Bearer formal-test-key"
    assert connection["private_headers"] == {}
    assert connection["timeout"] == httpx.Timeout(37)
    assert connection["client"].is_closed is True
    assert connection["streams"] == ("read-stream", "write-stream")
    assert connection["initialized"] is True
    assert connection["tool"] == ("search_flight", {"origin": "北京"})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url",
    [
        "http://flyai.open.fliggy.com/mcp",
        "https://evil.example/mcp",
        "https://flyai.open.fliggy.com/other",
        "https://flyai.open.fliggy.com:443/mcp",
        "https://flyai.open.fliggy.com/mcp?key=value",
        "https://flyai.open.fliggy.com/mcp//",
    ],
)
async def test_mcp_rejects_non_official_endpoint_before_creating_auth_client(
    monkeypatch,
    url,
):
    with pytest.raises(ValueError, match="official FlyAI MCP endpoint"):
        FlyAIMcpProvider(make_settings(url=url))


@pytest.mark.asyncio
async def test_mcp_allows_single_trailing_slash_on_official_endpoint(monkeypatch):
    provider = FlyAIMcpProvider(
        make_settings(url="https://flyai.open.fliggy.com/mcp/")
    )
    result = SimpleNamespace(
        isError=False,
        structuredContent=load_success_payload(),
        content=[],
    )
    install_fake_mcp_result(monkeypatch, result)

    payload = await provider._call("search_flight", {})

    assert payload == load_success_payload()


@pytest.mark.asyncio
async def test_mcp_accepts_structured_content(monkeypatch):
    provider = FlyAIMcpProvider(make_settings())
    result = SimpleNamespace(
        isError=False,
        structuredContent=load_success_payload(),
        content=[],
    )
    install_fake_mcp_result(monkeypatch, result)

    payload = await provider._call("search_flight", {})

    assert payload == load_success_payload()


@pytest.mark.asyncio
async def test_mcp_scans_later_text_content(monkeypatch):
    provider = FlyAIMcpProvider(make_settings())
    result = SimpleNamespace(
        isError=False,
        structuredContent=None,
        content=[
            SimpleNamespace(),
            SimpleNamespace(text=json.dumps(load_success_payload())),
        ],
    )
    install_fake_mcp_result(monkeypatch, result)

    payload = await provider._call("search_flight", {})

    assert payload == load_success_payload()


@pytest.mark.asyncio
async def test_mcp_accepts_duplicate_equal_payloads(monkeypatch):
    provider = FlyAIMcpProvider(make_settings())
    result = SimpleNamespace(
        isError=False,
        structuredContent=load_success_payload(),
        content=[
            SimpleNamespace(text=json.dumps(load_success_payload())),
        ],
    )
    install_fake_mcp_result(monkeypatch, result)

    payload = await provider._call("search_flight", {})

    assert payload == load_success_payload()


@pytest.mark.asyncio
async def test_mcp_rejects_conflicting_payloads(monkeypatch):
    provider = FlyAIMcpProvider(make_settings())
    failure = {"status": 429, "message": "rate limited", "data": {"itemList": []}}
    result = SimpleNamespace(
        isError=False,
        structuredContent=load_success_payload(),
        content=[SimpleNamespace(text=json.dumps(failure))],
    )
    install_fake_mcp_result(monkeypatch, result)

    with pytest.raises(RuntimeError, match="conflicting JSON payloads"):
        await provider._call("search_flight", {})


@pytest.mark.asyncio
async def test_mcp_rejects_invalid_json_text(monkeypatch):
    provider = FlyAIMcpProvider(make_settings())
    install_fake_mcp_result(
        monkeypatch,
        SimpleNamespace(
            isError=False,
            structuredContent=None,
            content=[SimpleNamespace(text="not-json"), SimpleNamespace()],
        ),
    )

    with pytest.raises(RuntimeError, match="no JSON payload"):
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


@pytest.mark.asyncio
async def test_mcp_health_check_requires_business_success(monkeypatch, caplog):
    provider = FlyAIMcpProvider(make_settings())

    async def fake_call(name, arguments):
        return {"status": 401, "message": "signature failed", "data": {}}

    monkeypatch.setattr(provider, "_call", fake_call)

    with caplog.at_level(logging.WARNING):
        healthy = await provider.health_check()

    assert healthy is False
    assert "signature failed" in caplog.text


@pytest.mark.asyncio
async def test_mcp_health_check_uses_dynamic_future_china_date_and_empty_success(
    monkeypatch,
):
    provider = FlyAIMcpProvider(make_settings())
    calls = []

    async def fake_call(name, arguments):
        calls.append((name, arguments))
        return {"status": 0, "message": "success", "data": {"itemList": []}}

    monkeypatch.setattr(provider, "_call", fake_call)
    monkeypatch.setattr(
        "flight_deals_mcp.providers.flyai_mcp._current_china_date",
        lambda: date(2031, 1, 2),
        raising=False,
    )

    healthy = await provider.health_check()

    assert healthy is True
    assert calls[0][1]["depDate"] == "2031-01-09"


@pytest.mark.asyncio
async def test_mcp_health_check_logs_expected_transport_failure(monkeypatch, caplog):
    provider = FlyAIMcpProvider(make_settings())

    async def fake_call(name, arguments):
        raise httpx.ConnectError("network unavailable")

    monkeypatch.setattr(provider, "_call", fake_call)

    with caplog.at_level(logging.WARNING):
        healthy = await provider.health_check()

    assert healthy is False
    assert "network unavailable" in caplog.text


@pytest.mark.asyncio
async def test_mcp_health_check_does_not_hide_endpoint_security_error(monkeypatch):
    with pytest.raises(ValueError, match="official FlyAI MCP endpoint"):
        FlyAIMcpProvider(make_settings(url="https://evil.example/mcp"))
