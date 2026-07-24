import asyncio
import json
from copy import deepcopy
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from flight_deals_mcp.domain.models import FlightSearchQuery, StrategyType
from flight_deals_mcp.providers.base import verify_via_search
from flight_deals_mcp.providers.flyai_cli import FlyAICliProvider
from flight_deals_mcp.providers.normalizer import normalize_flyai

FIXTURE_PATH = Path("tests/fixtures/flyai_search_success.json")
QUERY = FlightSearchQuery(
    origin_city="北京",
    destination_city="杭州",
    departure_date=date(2026, 8, 12),
)


def load_success_payload() -> dict:
    """读取完整 FlyAI 成功响应。"""
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


@pytest.fixture
def option_factory():
    """通过真实 normalizer 构造供复验测试使用的单航段报价。"""

    def factory(
        origin: str,
        destination: str,
        departure_time: str,
        arrival_time: str,
        price: str,
    ):
        payload = deepcopy(load_success_payload())
        item = payload["data"]["itemList"][0]
        segment = item["journeys"][0]["segments"][0]
        item["ticketPrice"] = price
        segment.update(
            {
                "depCityName": origin,
                "arrCityName": destination,
                "depDateTime": f"2026-08-12 {departure_time}:00",
                "arrDateTime": f"2026-08-12 {arrival_time}:00",
                "marketingTransportNo": f"{origin}-{destination}",
            }
        )
        return normalize_flyai(
            payload,
            FlightSearchQuery(
                origin_city=origin,
                destination_city=destination,
                departure_date=date(2026, 8, 12),
            ),
            observed_at=datetime(2026, 8, 1, 12, 0, tzinfo=UTC),
        )[0]

    return factory


@pytest.mark.asyncio
async def test_cli_builds_official_search_command_and_normalizes_full_response(
    monkeypatch,
):
    provider = FlyAICliProvider(executable="flyai.cmd")
    calls = []

    async def fake_run(*args):
        calls.append(args)
        return 0, json.dumps(load_success_payload()).encode(), b""

    monkeypatch.setattr(provider, "_run", fake_run)

    result = await provider.search(QUERY)

    assert calls == [
        (
            "search-flight",
            "--origin",
            "北京",
            "--destination",
            "杭州",
            "--dep-date",
            "2026-08-12",
            "--seat-class-name",
            "经济舱",
            "--sort-type",
            "3",
        )
    ]
    assert result[0].segments[0].flight_number == "JD5908"
    assert result[0].total_price_cny == Decimal("350.00")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("query", "expected_tail"),
    [
        (QUERY.model_copy(update={"direct_only": True}), ("--journey-type", "1")),
        (
            QUERY.model_copy(update={"destination_city": "广州", "transfer_city": "杭州"}),
            ("--journey-type", "2", "--transfer-city", "杭州"),
        ),
    ],
)
async def test_cli_maps_route_constraints(monkeypatch, query, expected_tail):
    provider = FlyAICliProvider(executable="flyai.cmd")
    calls = []

    async def fake_run(*args):
        calls.append(args)
        return 0, b'{"status":0,"message":"success","data":{"itemList":[]}}', b""

    monkeypatch.setattr(provider, "_run", fake_run)

    await provider.search(query)

    assert calls[0][-len(expected_tail) :] == expected_tail


@pytest.mark.asyncio
async def test_cli_accepts_valid_json_even_when_windows_process_exits_nonzero(
    monkeypatch,
):
    provider = FlyAICliProvider(executable="flyai.cmd")
    stdout = b'{"status":0,"message":"success","data":{"itemList":[]}}\n'

    async def fake_run(*args):
        return 1, stdout, b"Assertion failed during Node shutdown"

    monkeypatch.setattr(provider, "_run", fake_run)
    result = await provider.search(QUERY)

    assert result == []


@pytest.mark.asyncio
async def test_cli_accepts_pretty_printed_json_stdout(monkeypatch):
    provider = FlyAICliProvider(executable="flyai.cmd")
    stdout = json.dumps(load_success_payload(), ensure_ascii=False, indent=2).encode()

    async def fake_run(*args):
        return 1, stdout, b"Assertion failed during Node shutdown"

    monkeypatch.setattr(provider, "_run", fake_run)

    result = await provider.search(QUERY)

    assert result[0].segments[0].flight_number == "JD5908"


@pytest.mark.asyncio
async def test_cli_rejects_non_json_failure(monkeypatch):
    provider = FlyAICliProvider(executable="flyai.cmd")

    async def fake_run(*args):
        return 1, b"", b"authentication failed"

    monkeypatch.setattr(provider, "_run", fake_run)

    with pytest.raises(RuntimeError, match="authentication failed"):
        await provider.search(QUERY)


@pytest.mark.asyncio
async def test_cli_rejects_business_failure_and_preserves_process_diagnostics(
    monkeypatch,
):
    provider = FlyAICliProvider(executable="flyai.cmd")

    async def fake_run(*args):
        return (
            2,
            b'{"status":401,"message":"invalid credential","data":{"itemList":[]}}',
            b"token rejected",
        )

    monkeypatch.setattr(provider, "_run", fake_run)

    with pytest.raises(
        RuntimeError,
        match=r"returned 2: invalid credential.*token rejected",
    ):
        await provider.search(QUERY)


@pytest.mark.asyncio
async def test_cli_terminates_process_after_timeout(monkeypatch):
    provider = FlyAICliProvider(executable="flyai.cmd")

    class FakeProcess:
        returncode = None

        def __init__(self):
            self.killed = False
            self.communicate_calls = 0

        async def communicate(self):
            self.communicate_calls += 1
            if self.communicate_calls == 1:
                await asyncio.sleep(1)
            return b"", b""

        def kill(self):
            self.killed = True

    process = FakeProcess()

    async def fake_subprocess(*args, **kwargs):
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_subprocess)
    monkeypatch.setattr(provider, "_timeout_seconds", 0.001)

    with pytest.raises(RuntimeError, match="timed out"):
        await provider._run("search-flight")

    assert process.killed is True
    assert process.communicate_calls == 2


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
            "total_price_cny": Decimal(500),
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
    assert verified.total_price_cny == Decimal(500)
