import asyncio
import json
import sys
from copy import deepcopy
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from flight_deals_mcp.domain.models import (
    FlightSearchQuery,
    RiskLevel,
    StrategyType,
)
from flight_deals_mcp.providers import flyai_cli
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
        *,
        flight_number: str | None = None,
        origin_airport: str = "PKX",
        destination_airport: str = "HGH",
        cabin: str = "经济舱",
        observed_hour: int = 12,
    ):
        payload = deepcopy(load_success_payload())
        item = payload["data"]["itemList"][0]
        segment = item["journeys"][0]["segments"][0]
        departure_at = datetime.fromisoformat(
            f"2026-08-12T{departure_time}:00"
        )
        arrival_at = datetime.fromisoformat(f"2026-08-12T{arrival_time}:00")
        item["ticketPrice"] = price
        item["totalDuration"] = str(
            int((arrival_at - departure_at).total_seconds() / 60)
        )
        segment.update(
            {
                "depCityName": origin,
                "arrCityName": destination,
                "depStationCode": origin_airport,
                "arrStationCode": destination_airport,
                "depDateTime": f"2026-08-12 {departure_time}:00",
                "arrDateTime": f"2026-08-12 {arrival_time}:00",
                "marketingTransportNo": (
                    flight_number or f"{origin}-{destination}"
                ),
                "seatClassName": cabin,
            }
        )
        return normalize_flyai(
            payload,
            FlightSearchQuery(
                origin_city=origin,
                destination_city=destination,
                departure_date=date(2026, 8, 12),
            ),
            observed_at=datetime(2026, 8, 1, observed_hour, 0, tzinfo=UTC),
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
async def test_cli_extracts_pretty_json_between_diagnostics(monkeypatch):
    provider = FlyAICliProvider(executable="flyai.cmd")
    payload = json.dumps(load_success_payload(), ensure_ascii=False, indent=2)
    stdout = f"starting official CLI\n{payload}\nNode shutdown diagnostic".encode()

    async def fake_run(*args):
        return 1, stdout, b"Assertion failed during Node shutdown"

    monkeypatch.setattr(provider, "_run", fake_run)

    result = await provider.search(QUERY)

    assert result[0].segments[0].flight_number == "JD5908"


@pytest.mark.asyncio
async def test_cli_accepts_duplicate_equal_business_payloads(monkeypatch):
    provider = FlyAICliProvider(executable="flyai.cmd")
    payload = json.dumps(load_success_payload(), ensure_ascii=False)
    stdout = f"{payload}\nretry diagnostic\n{payload}".encode()

    async def fake_run(*args):
        return 0, stdout, b""

    monkeypatch.setattr(provider, "_run", fake_run)

    result = await provider.search(QUERY)

    assert result[0].segments[0].flight_number == "JD5908"


@pytest.mark.asyncio
async def test_cli_rejects_conflicting_business_payloads(monkeypatch):
    provider = FlyAICliProvider(executable="flyai.cmd")
    success = json.dumps(load_success_payload(), ensure_ascii=False)
    failure = json.dumps(
        {"status": 429, "message": "rate limited", "data": {"itemList": []}}
    )

    async def fake_run(*args):
        return 1, f"{success}\n{failure}\nshutdown".encode(), b"node assertion"

    monkeypatch.setattr(provider, "_run", fake_run)

    with pytest.raises(RuntimeError, match="conflicting JSON payloads"):
        await provider.search(QUERY)


@pytest.mark.asyncio
async def test_cli_reports_single_embedded_business_failure(monkeypatch):
    provider = FlyAICliProvider(executable="flyai.cmd")
    failure = json.dumps(
        {"status": 429, "message": "rate limited", "data": {"itemList": []}}
    )

    async def fake_run(*args):
        return 2, f"diagnostic\n{failure}\nshutdown".encode(), b"token rejected"

    monkeypatch.setattr(provider, "_run", fake_run)

    with pytest.raises(RuntimeError, match=r"returned 2: rate limited.*token rejected"):
        await provider.search(QUERY)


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
@pytest.mark.parametrize("suffix", [".cmd", ".bat"])
async def test_cli_uses_trusted_cmd_for_windows_batch_shims(monkeypatch, suffix):
    provider = FlyAICliProvider(executable=f"D:\\tools\\flyai{suffix}")
    calls = []

    class FakeProcess:
        returncode = 0

        async def communicate(self):
            return b"", b""

    async def fake_subprocess(*args, **kwargs):
        calls.append((args, kwargs))
        return FakeProcess()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_subprocess)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(
        flyai_cli,
        "_windows_system_directory",
        lambda: Path("C:\\Trusted\\System32"),
    )
    monkeypatch.setenv("SystemRoot", "C:\\attacker\\Windows")
    monkeypatch.setenv("COMSPEC", "C:\\attacker\\cmd.exe")

    await provider._run(
        "search-flight",
        "--origin",
        "北京 & whoami > injected.txt",
    )

    assert calls[0][0] == (
        "C:\\Trusted\\System32\\cmd.exe",
        "/d",
        "/s",
        "/v:off",
        "/c",
        (
            "%_FLIGHT_DEALS_MCP_FLYAI_ARG_0% "
            "%_FLIGHT_DEALS_MCP_FLYAI_ARG_1% "
            "%_FLIGHT_DEALS_MCP_FLYAI_ARG_2% "
            "%_FLIGHT_DEALS_MCP_FLYAI_ARG_3%"
        ),
    )
    assert calls[0][1]["env"]["_FLIGHT_DEALS_MCP_FLYAI_ARG_0"] == (
        f'"D:\\tools\\flyai{suffix}"'
    )
    assert calls[0][1]["env"]["_FLIGHT_DEALS_MCP_FLYAI_ARG_3"] == (
        '"北京 & whoami > injected.txt"'
    )
    assert "whoami" not in calls[0][0][-1]
    assert "shell" not in calls[0][1]


@pytest.mark.asyncio
async def test_cli_runs_windows_executables_directly(monkeypatch):
    provider = FlyAICliProvider(executable="D:\\tools\\flyai.exe")
    calls = []

    class FakeProcess:
        returncode = 0

        async def communicate(self):
            return b"", b""

    async def fake_subprocess(*args, **kwargs):
        calls.append((args, kwargs))
        return FakeProcess()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_subprocess)
    monkeypatch.setattr(sys, "platform", "win32")

    await provider._run("search-flight", "--origin", "北京")

    assert calls[0][0] == (
        "D:\\tools\\flyai.exe",
        "search-flight",
        "--origin",
        "北京",
    )
    assert "shell" not in calls[0][1]


@pytest.mark.asyncio
async def test_cli_runs_batch_named_executable_directly_on_posix(monkeypatch):
    provider = FlyAICliProvider(executable="/opt/flyai.cmd")
    calls = []

    class FakeProcess:
        returncode = 0

        async def communicate(self):
            return b"", b""

    async def fake_subprocess(*args, **kwargs):
        calls.append((args, kwargs))
        return FakeProcess()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_subprocess)
    monkeypatch.setattr(sys, "platform", "linux")

    await provider._run("search-flight", "--origin", "北京")

    assert calls[0][0] == (
        "/opt/flyai.cmd",
        "search-flight",
        "--origin",
        "北京",
    )
    assert "shell" not in calls[0][1]


@pytest.mark.asyncio
async def test_cli_reports_windows_system_directory_lookup_failure(monkeypatch):
    provider = FlyAICliProvider(executable="D:\\tools\\flyai.cmd")
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(
        flyai_cli,
        "_windows_system_directory",
        lambda: (_ for _ in ()).throw(OSError("GetSystemDirectoryW failed")),
    )

    with pytest.raises(OSError, match="GetSystemDirectoryW failed"):
        await provider._run("search-flight")


@pytest.mark.asyncio
@pytest.mark.parametrize("unsafe_value", ['北京" & whoami', "%COMSPEC%", "北京\r\nwhoami"])
async def test_cli_rejects_unquotable_windows_batch_arguments(
    monkeypatch,
    unsafe_value,
):
    provider = FlyAICliProvider(executable="D:\\tools\\flyai.cmd")
    monkeypatch.setattr(sys, "platform", "win32")

    with pytest.raises(ValueError, match="cannot be safely quoted"):
        await provider._run("search-flight", "--origin", unsafe_value)


@pytest.mark.asyncio
async def test_cli_terminates_process_after_timeout_on_non_windows(monkeypatch):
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
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(provider, "_timeout_seconds", 0.001)

    with pytest.raises(RuntimeError, match="timed out"):
        await provider._run("search-flight")

    assert process.killed is True
    assert process.communicate_calls == 2


@pytest.mark.asyncio
async def test_cli_timeout_terminates_windows_process_tree_and_bounds_cleanup(
    monkeypatch,
):
    provider = FlyAICliProvider(executable="flyai.cmd")
    calls = []

    class SearchProcess:
        pid = 4321
        returncode = None

        def __init__(self):
            self.communicate_calls = 0

        async def communicate(self):
            self.communicate_calls += 1
            await asyncio.sleep(1)
            return b"", b""

        def kill(self):
            raise AssertionError("Windows must terminate the process tree")

    class TaskkillProcess:
        returncode = 0

        async def communicate(self):
            return b"SUCCESS", b""

    search_process = SearchProcess()
    taskkill_process = TaskkillProcess()

    async def fake_subprocess(*args, **kwargs):
        calls.append(args)
        return search_process if len(calls) == 1 else taskkill_process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_subprocess)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(
        flyai_cli,
        "_windows_system_directory",
        lambda: Path("C:\\Trusted\\System32"),
    )
    monkeypatch.setattr(provider, "_timeout_seconds", 0.001)
    monkeypatch.setattr(provider, "_cleanup_timeout_seconds", 0.001)

    with pytest.raises(RuntimeError, match="timed out"):
        await provider._run("search-flight")

    assert calls[1] == (
        "C:\\Trusted\\System32\\taskkill.exe",
        "/PID",
        "4321",
        "/T",
        "/F",
    )
    assert search_process.communicate_calls == 2


@pytest.mark.asyncio
async def test_cli_taskkill_failure_logs_stderr_and_falls_back_to_parent_kill(
    monkeypatch,
    caplog,
):
    provider = FlyAICliProvider(executable="flyai.cmd")

    class SearchProcess:
        pid = 4321

        def __init__(self):
            self.killed = False

        def kill(self):
            self.killed = True

    class FailedTaskkillProcess:
        returncode = 1

        async def communicate(self):
            return b"", b"Access is denied"

    process = SearchProcess()

    async def fake_subprocess(*args, **kwargs):
        return FailedTaskkillProcess()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_subprocess)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(
        flyai_cli,
        "_windows_system_directory",
        lambda: Path("C:\\Trusted\\System32"),
    )

    with caplog.at_level("WARNING"):
        await provider._terminate_process_tree(process)

    assert process.killed is True
    assert "Access is denied" in caplog.text


@pytest.mark.asyncio
async def test_cli_taskkill_spawn_failure_falls_back_to_parent_kill(
    monkeypatch,
    caplog,
):
    provider = FlyAICliProvider(executable="flyai.cmd")
    calls = 0

    class SearchProcess:
        pid = 4321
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

    process = SearchProcess()

    async def fake_subprocess(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            return process
        raise FileNotFoundError("taskkill missing")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_subprocess)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(
        flyai_cli,
        "_windows_system_directory",
        lambda: Path("C:\\Trusted\\System32"),
    )
    monkeypatch.setattr(provider, "_timeout_seconds", 0.001)

    with (
        caplog.at_level("WARNING"),
        pytest.raises(RuntimeError, match="flyai CLI timed out"),
    ):
        await provider._run("search-flight")

    assert process.killed is True
    assert process.communicate_calls == 2
    assert "taskkill missing" in caplog.text


@pytest.mark.asyncio
async def test_cli_hung_taskkill_with_no_returncode_falls_back_to_parent_kill(
    monkeypatch,
):
    provider = FlyAICliProvider(executable="flyai.cmd")

    class SearchProcess:
        pid = 4321

        def __init__(self):
            self.killed = False

        def kill(self):
            self.killed = True

    class HungTaskkillProcess:
        returncode = None

        def __init__(self):
            self.communicate_calls = 0
            self.killed = False

        async def communicate(self):
            self.communicate_calls += 1
            if self.communicate_calls == 1:
                await asyncio.sleep(1)
            return b"", b""

        def kill(self):
            self.killed = True

    process = SearchProcess()
    taskkill = HungTaskkillProcess()

    async def fake_subprocess(*args, **kwargs):
        return taskkill

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_subprocess)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(
        flyai_cli,
        "_windows_system_directory",
        lambda: Path("C:\\Trusted\\System32"),
    )
    monkeypatch.setattr(provider, "_cleanup_timeout_seconds", 0.001)

    await provider._terminate_process_tree(process)

    assert taskkill.killed is True
    assert taskkill.communicate_calls == 2
    assert process.killed is True


@pytest.mark.skipif(sys.platform != "win32", reason="requires real cmd.exe")
@pytest.mark.asyncio
async def test_cli_windows_batch_shim_preserves_unicode_and_metacharacters(
    tmp_path,
):
    capture_script = tmp_path / "capture_args.py"
    capture_path = tmp_path / "captured.json"
    shim_path = tmp_path / "flyai.cmd"
    sentinel_path = tmp_path / "injected.txt"
    capture_script.write_text(
        (
            "import json, sys\n"
            "from pathlib import Path\n"
            "Path(sys.argv[1]).write_text("
            "json.dumps(sys.argv[2:], ensure_ascii=False), encoding='utf-8')\n"
        ),
        encoding="utf-8",
    )
    shim_path.write_text(
        (
            "@ECHO OFF\n"
            f'"{sys.executable}" "{capture_script}" "{capture_path}" %*\n'
        ),
        encoding="utf-8",
    )
    value = (
        f"北京&echo injected>{sentinel_path}"
        f"|type<{sentinel_path}^!()"
    )
    assert "%" not in value
    assert '"' not in value
    provider = FlyAICliProvider(executable=str(shim_path))

    returncode, _, stderr = await provider._run(value)

    assert returncode == 0, stderr.decode("utf-8", errors="replace")
    assert json.loads(capture_path.read_text(encoding="utf-8")) == [value]
    assert sentinel_path.exists() is False


@pytest.mark.asyncio
async def test_cli_health_check_resolves_command_name(monkeypatch):
    provider = FlyAICliProvider(executable="flyai.cmd")
    monkeypatch.setattr(
        "flight_deals_mcp.providers.flyai_cli.shutil.which",
        lambda executable: "C:\\tools\\flyai.cmd" if executable == "flyai.cmd" else None,
    )

    assert await provider.health_check() is True


@pytest.mark.asyncio
async def test_cli_health_check_rejects_missing_explicit_path(tmp_path):
    provider = FlyAICliProvider(executable=str(tmp_path / "missing" / "flyai.cmd"))

    assert await provider.health_check() is False


@pytest.mark.asyncio
async def test_self_transfer_verification_requeries_each_ticket(option_factory):
    first = option_factory(
        "北京",
        "武汉",
        "08:00",
        "10:00",
        "300",
        origin_airport="PKX",
        destination_airport="WUH",
    )
    second = option_factory(
        "武汉",
        "杭州",
        "13:00",
        "14:30",
        "200",
        origin_airport="WUH",
        destination_airport="HGH",
    )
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


@pytest.mark.asyncio
async def test_self_transfer_rejects_ticket_boundary_mismatch(option_factory):
    original = option_factory("北京", "武汉", "08:00", "10:00", "300").model_copy(
        update={
            "strategy_type": StrategyType.SELF_TRANSFER,
            "ticket_count": 2,
        }
    )

    async def search(query):
        raise AssertionError("invalid ticket boundaries must fail before search")

    with pytest.raises(ValueError, match="one direct segment per ticket"):
        await verify_via_search(search, original)


@pytest.mark.asyncio
async def test_self_transfer_requires_unique_full_segment_identity(option_factory):
    original = option_factory(
        "北京",
        "武汉",
        "08:00",
        "10:00",
        "300",
        origin_airport="PKX",
        destination_airport="WUH",
        flight_number="JD1001",
    ).model_copy(
        update={
            "strategy_type": StrategyType.SELF_TRANSFER,
            "ticket_count": 1,
        }
    )
    wrong_airport = option_factory(
        "北京",
        "武汉",
        "09:00",
        "11:00",
        "310",
        origin_airport="PEK",
        destination_airport="WUH",
        flight_number="JD1001",
    )

    async def wrong_search(query):
        return [wrong_airport]

    async def ambiguous_search(query):
        return [original, original.model_copy()]

    assert await verify_via_search(wrong_search, original) is None
    assert await verify_via_search(ambiguous_search, original) is None


@pytest.mark.asyncio
async def test_self_transfer_recomputes_fields_from_updated_segments(option_factory):
    first = option_factory(
        "北京",
        "武汉",
        "08:00",
        "10:00",
        "300",
        origin_airport="PKX",
        destination_airport="WUH-A",
        flight_number="JD1001",
    )
    second = option_factory(
        "武汉",
        "杭州",
        "13:00",
        "14:30",
        "200",
        origin_airport="WUH-B",
        destination_airport="HGH",
        flight_number="JD1002",
    )
    original = first.model_copy(
        update={
            "strategy_type": StrategyType.SELF_TRANSFER,
            "true_destination": "杭州",
            "ticketed_destination": "杭州",
            "segments": [*first.segments, *second.segments],
            "ticket_count": 2,
            "total_price_cny": Decimal(500),
            "total_duration_minutes": 390,
            "requires_airport_change": False,
        }
    )
    current_first = option_factory(
        "北京",
        "武汉",
        "09:00",
        "11:00",
        "310",
        origin_airport="PKX",
        destination_airport="WUH-A",
        flight_number="JD1001",
        observed_hour=13,
    )
    current_second = option_factory(
        "武汉",
        "杭州",
        "15:00",
        "16:00",
        "210",
        origin_airport="WUH-B",
        destination_airport="HGH",
        flight_number="JD1002",
        observed_hour=14,
    )

    async def search(query):
        return [current_first] if query.destination_city == "武汉" else [current_second]

    verified = await verify_via_search(search, original)

    assert verified is not None
    assert verified.total_price_cny == Decimal(520)
    assert verified.total_duration_minutes == 420
    assert verified.requires_airport_change is True
    assert verified.segments == [
        *current_first.segments,
        *current_second.segments,
    ]
    assert verified.observed_at == current_second.observed_at


@pytest.mark.asyncio
async def test_self_transfer_refresh_rebuilds_risk_and_clears_derived_scores(
    option_factory,
):
    first = option_factory(
        "北京",
        "武汉",
        "08:00",
        "10:00",
        "300",
        origin_airport="PKX",
        destination_airport="WUH-A",
        flight_number="JD1001",
    )
    second = option_factory(
        "武汉",
        "杭州",
        "15:00",
        "17:00",
        "200",
        origin_airport="WUH-B",
        destination_airport="HGH",
        flight_number="JD1002",
    )
    original = first.model_copy(
        update={
            "strategy_type": StrategyType.SELF_TRANSFER,
            "true_destination": "杭州",
            "ticketed_destination": "杭州",
            "segments": [*first.segments, *second.segments],
            "ticket_count": 2,
            "baseline_savings_cny": Decimal(88),
            "score": Decimal("9.5"),
            "risk_level": RiskLevel.LOW,
            "risk_reasons": ["过期风险"],
            "requires_airport_change": False,
        }
    )

    async def search(query):
        return [first] if query.destination_city == "武汉" else [second]

    verified = await verify_via_search(search, original)

    assert verified is not None
    assert verified.baseline_savings_cny is None
    assert verified.score is None
    assert verified.risk_level is RiskLevel.MEDIUM
    assert verified.risk_reasons == [
        "两张独立机票没有联程保护",
        "托运行李可能需要重新办理",
        "前序延误导致误机时，后序承运人通常不负责",
        "行程需要更换机场",
    ]
    assert verified.requires_airport_change is True


@pytest.mark.asyncio
async def test_official_verification_allows_same_day_time_update(option_factory):
    original = option_factory(
        "北京",
        "杭州",
        "08:00",
        "10:00",
        "300",
        flight_number="JD1001",
    )
    current = option_factory(
        "北京",
        "杭州",
        "09:00",
        "11:00",
        "320",
        flight_number="JD1001",
    ).model_copy(
        update={
            "baseline_savings_cny": Decimal(50),
            "score": Decimal("8.8"),
            "risk_level": RiskLevel.LOW,
            "risk_reasons": [],
        }
    )
    original = original.model_copy(
        update={
            "baseline_savings_cny": Decimal(30),
            "score": Decimal("7.7"),
            "risk_level": RiskLevel.HIGH,
            "risk_reasons": ["过期风险"],
        }
    )

    async def search(query):
        return [current]

    verified = await verify_via_search(search, original)

    assert verified is not None
    assert verified.segments[0].departure_at.hour == 9
    assert verified.option_id == original.option_id
    assert verified.total_price_cny == Decimal(320)
    assert verified.baseline_savings_cny is None
    assert verified.score is None
    assert verified.risk_level is RiskLevel.LOW
    assert verified.risk_reasons == []


@pytest.mark.asyncio
async def test_official_verification_rejects_wrong_identity_or_ambiguity(option_factory):
    original = option_factory(
        "北京",
        "杭州",
        "08:00",
        "10:00",
        "300",
        origin_airport="PKX",
        flight_number="JD1001",
    )
    wrong_cabin = option_factory(
        "北京",
        "杭州",
        "09:00",
        "11:00",
        "320",
        origin_airport="PKX",
        cabin="公务舱",
        flight_number="JD1001",
    )

    async def wrong_search(query):
        return [wrong_cabin]

    async def ambiguous_search(query):
        return [original, original.model_copy()]

    assert await verify_via_search(wrong_search, original) is None
    assert await verify_via_search(ambiguous_search, original) is None


@pytest.mark.asyncio
async def test_hidden_city_verification_preserves_strategy_after_unique_match(
    option_factory,
):
    first = option_factory(
        "北京",
        "杭州",
        "08:00",
        "10:00",
        "320",
        flight_number="JD1001",
    )
    second = option_factory(
        "杭州",
        "武汉",
        "13:00",
        "14:30",
        "0",
        flight_number="JD1002",
    )
    current = first.model_copy(
        update={
            "segments": [*first.segments, *second.segments],
            "ticketed_destination": "武汉",
            "total_price_cny": Decimal(330),
        }
    )
    original = current.model_copy(
        update={
            "option_id": "hidden-option",
            "strategy_type": StrategyType.HIDDEN_CITY,
            "true_destination": "杭州",
            "baseline_savings_cny": Decimal(80),
            "score": Decimal("4.2"),
            "risk_level": RiskLevel.HIGH,
            "risk_reasons": ["隐藏城市行程不可托运行李"],
            "checked_baggage_compatible": False,
        }
    )
    calls = []

    async def search(query):
        calls.append(query)
        return [current]

    verified = await verify_via_search(search, original)

    assert verified is not None
    assert verified.strategy_type is StrategyType.HIDDEN_CITY
    assert verified.true_destination == "杭州"
    assert verified.option_id == "hidden-option"
    assert verified.total_price_cny == Decimal(330)
    assert verified.baseline_savings_cny is None
    assert verified.score is None
    assert verified.risk_level is RiskLevel.HIGH
    assert verified.risk_reasons == ["隐藏城市行程不可托运行李"]
    assert verified.checked_baggage_compatible is False
    assert verified.total_duration_minutes == 120
    assert calls[0].transfer_city == "杭州"


@pytest.mark.asyncio
async def test_official_sequence_matches_every_segment_identity(option_factory):
    first = option_factory(
        "北京",
        "武汉",
        "08:00",
        "10:00",
        "300",
        origin_airport="PKX",
        destination_airport="WUH",
        flight_number="JD1001",
    )
    second = option_factory(
        "武汉",
        "杭州",
        "11:00",
        "13:00",
        "200",
        origin_airport="WUH",
        destination_airport="HGH",
        flight_number="JD1002",
    )
    original = first.model_copy(
        update={
            "ticketed_destination": "杭州",
            "true_destination": "杭州",
            "segments": [*first.segments, *second.segments],
            "total_price_cny": Decimal(500),
            "total_duration_minutes": 300,
        }
    )
    wrong_second = second.segments[0].model_copy(update={"destination_airport": "SHA"})
    candidate = original.model_copy(
        update={"segments": [*first.segments, wrong_second]}
    )

    async def search(query):
        return [candidate]

    assert await verify_via_search(search, original) is None
