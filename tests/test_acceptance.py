"""MVP 关键产品规则的跨模块验收测试。"""

from __future__ import annotations

import json
import re
import tomllib
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from mcp.shared.memory import create_connected_server_and_client_session
from pydantic import ValidationError

from flight_deals_mcp.domain.models import (
    FlightOption,
    FlightSearchResult,
    RiskLevel,
    RiskPreference,
    SearchCoverage,
    SearchRequest,
)
from flight_deals_mcp.domain.risk import HIDDEN_CITY_RISK_REASONS, apply_risk
from flight_deals_mcp.route_engine.candidate_generator import CandidateGenerator
from flight_deals_mcp.server import create_server
from flight_deals_mcp.services.verification_service import VerificationService
from flight_deals_mcp.settings import Settings
from flight_deals_mcp.storage.cache import SearchCache

PROJECT_ROOT = Path(__file__).parents[1]


def make_request(**changes: object) -> SearchRequest:
    """构造不会随日历过期的国内单程搜索请求。"""
    values: dict[str, object] = {
        "origin_city": "北京",
        "destination_city": "杭州",
        "departure_date": datetime.now(UTC).date() + timedelta(days=30),
    }
    values.update(changes)
    return SearchRequest(**values)


@pytest.mark.asyncio
async def test_mcp_surface_contains_exactly_search_and_prepurchase_verification():
    server = create_server(object(), object())  # type: ignore[arg-type]

    async with create_connected_server_and_client_session(server) as session:
        response = await session.list_tools()

    tools = {tool.name: tool for tool in response.tools}
    assert set(tools) == {"find_flight_options", "verify_flight_option"}
    assert set(tools["verify_flight_option"].inputSchema["properties"]) == {
        "search_id",
        "option_id",
    }
    assert "购买前" in tools["verify_flight_option"].description


@pytest.mark.asyncio
async def test_search_tool_exposes_supported_scope_without_passenger_count():
    server = create_server(object(), object())  # type: ignore[arg-type]

    async with create_connected_server_and_client_session(server) as session:
        response = await session.list_tools()

    search_tool = next(tool for tool in response.tools if tool.name == "find_flight_options")
    assert set(search_tool.inputSchema["properties"]) == {
        "origin_city",
        "destination_city",
        "departure_date",
        "date_flex_days",
        "checked_baggage",
        "max_duration_hours",
        "risk_preference",
    }
    assert not {
        "trip_type",
        "adult_count",
        "cabin",
        "passenger_name",
        "id_card",
        "phone",
        "payment",
    } & set(search_tool.inputSchema["properties"])


def _fenced_blocks(markdown: str, language: str) -> list[str]:
    """提取指定语言的 Markdown 围栏代码块。"""
    return re.findall(rf"```{language}\s*\n(.*?)\n```", markdown, flags=re.DOTALL)


def test_readme_has_valid_portable_codex_toml_with_safe_timeouts():
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    blocks = _fenced_blocks(readme, "toml")

    assert len(blocks) == 1
    config = tomllib.loads(blocks[0])
    server = config["mcp_servers"]["flight-deals"]
    assert server["command"] == "<path-to-uv>"
    assert server["cwd"] == "<project-dir>"
    assert server["args"] == [
        "--directory",
        "<project-dir>",
        "run",
        "flight-deals-mcp",
    ]
    assert server["startup_timeout_sec"] > 60
    assert server["tool_timeout_sec"] > 60
    assert server["env"] == {"FLIGHT_PROVIDER_MODE": "official_cli"}


def test_readme_generic_client_json_is_valid_and_not_described_as_codex_config():
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    blocks = _fenced_blocks(readme, "json")

    assert blocks
    for block in blocks:
        assert "mcpServers" in json.loads(block)
    assert "Codex 不使用上述 JSON" in readme


def test_docs_mark_manual_acceptance_pending_and_provider_paths_accurately():
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    matrix = (
        PROJECT_ROOT / "docs" / "acceptance" / "manual-route-matrix.md"
    ).read_text(encoding="utf-8")

    assert "flyai config set FLYAI_API_KEY" in readme
    assert "`direct_mcp` 是实验性、未实测" in readme
    assert "不提供乘客人数参数" in readme
    assert "未通过生产验收" in readme
    assert "人工验收仍待执行" in matrix


def test_search_request_schema_contains_no_identity_booking_or_payment_fields():
    fields = set(SearchRequest.model_fields)

    assert fields == {
        "origin_city",
        "destination_city",
        "departure_date",
        "date_flex_days",
        "checked_baggage",
        "max_duration_hours",
        "risk_preference",
    }


def test_checked_baggage_never_generates_hidden_city():
    request = make_request(
        checked_baggage=True,
        risk_preference=RiskPreference.EXPLORATORY,
    )

    assert CandidateGenerator().hidden_city_queries(request) == []


@pytest.mark.parametrize(
    "risk_preference",
    [RiskPreference.CONSERVATIVE, RiskPreference.BALANCED],
)
def test_non_exploratory_modes_never_generate_hidden_city(risk_preference):
    request = make_request(risk_preference=risk_preference)

    assert CandidateGenerator().hidden_city_queries(request) == []


def test_exploratory_mode_labels_hidden_city_high_risk(option_factory):
    request = make_request(risk_preference=RiskPreference.EXPLORATORY)

    option = apply_risk(option_factory.hidden_city(), request)

    assert option is not None
    assert option.risk_level is RiskLevel.HIGH
    assert option.checked_baggage_compatible is False
    assert set(HIDDEN_CITY_RISK_REASONS).issubset(option.risk_reasons)


def test_option_without_https_purchase_link_is_rejected(option_factory):
    option = option_factory.official(price="700", duration=120)

    with pytest.raises(ValidationError, match="purchase links must use https"):
        type(option).model_validate(
            {
                **option.model_dump(),
                "purchase_links": ["http://example.com/unsafe"],
            }
        )


def test_default_official_cli_experience_mode_does_not_require_api_key(monkeypatch):
    monkeypatch.delenv("FLIGHT_PROVIDER_MODE", raising=False)
    monkeypatch.delenv("FLYAI_API_KEY", raising=False)

    settings = Settings.from_env()

    assert settings.provider_mode == "official_cli"
    assert settings.flyai_api_key is None


def test_direct_mcp_requires_formal_api_key(monkeypatch):
    monkeypatch.setenv("FLIGHT_PROVIDER_MODE", "direct_mcp")
    monkeypatch.delenv("FLYAI_API_KEY", raising=False)

    with pytest.raises(RuntimeError, match="FLYAI_API_KEY is required"):
        Settings.from_env()


class FreshVerificationProvider:
    """记录核验调用，证明服务没有把缓存报价当成当前报价。"""

    def __init__(self, current: FlightOption) -> None:
        self.current = current
        self.calls: list[FlightOption] = []

    async def search(self, query):
        raise AssertionError("verification must use the provider verification interface")

    async def verify(self, option: FlightOption) -> FlightOption:
        self.calls.append(option)
        return self.current

    async def health_check(self) -> bool:
        return True


@pytest.mark.asyncio
async def test_prepurchase_verification_performs_fresh_provider_call(
    option_factory,
    tmp_path,
):
    original = option_factory.official(price="700", duration=120)
    current = original.model_copy(update={"total_price_cny": Decimal(680)})
    request = make_request(departure_date=date(2026, 8, 12))
    snapshot = FlightSearchResult(
        search_id="search-acceptance",
        coverage=SearchCoverage(completed=["baseline"]),
        baseline=original,
        options=[original],
        searched_at=datetime.now(UTC),
    )
    cache = SearchCache(tmp_path / "acceptance.db")
    await cache.put_raw(
        snapshot.search_id,
        request.model_dump_json(),
        snapshot.model_dump_json(),
    )
    provider = FreshVerificationProvider(current)

    result = await VerificationService(provider, cache).verify(
        snapshot.search_id,
        original.option_id,
    )

    assert provider.calls == [original]
    assert result.available is True
    assert result.old_price_cny == Decimal(700)
    assert result.current_price_cny == Decimal(680)
    assert result.price_change_cny == Decimal(-20)


def test_open_source_governance_files_are_present_and_safe():
    license_text = (PROJECT_ROOT / "LICENSE").read_text(encoding="utf-8")
    contributing = (PROJECT_ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    security = (PROJECT_ROOT / "SECURITY.md").read_text(encoding="utf-8")
    conduct = (PROJECT_ROOT / "CODE_OF_CONDUCT.md").read_text(encoding="utf-8")

    assert "MIT License" in license_text
    assert "Copyright (c) 2026 flight-deals-mcp contributors" in license_text
    assert "uv run pytest -q" in contributing
    assert "uv run ruff check ." in contributing
    assert "GitHub Security Advisory" in security
    assert "不要在公开 Issue" in security
    assert "Contributor Covenant" in conduct
    assert "2.1" in conduct


def test_readme_is_portable_and_links_open_source_policies():
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")

    assert "A local MCP server for discovering" in readme
    assert r"D:\董鹏超\flight-deals-mcp" not in readme
    assert "C:\\Users\\Administrator" not in readme
    assert "[MIT License](LICENSE)" in readme
    assert "[贡献指南](CONTRIBUTING.md)" in readme
    assert "[安全政策](SECURITY.md)" in readme


def test_pyproject_exposes_public_package_metadata():
    configuration = tomllib.loads(
        (PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    )
    project = configuration["project"]
    sdist_exclude = configuration["tool"]["hatch"]["build"]["targets"]["sdist"]["exclude"]

    assert project["readme"] == "README.md"
    assert project["license"] == {"file": "LICENSE"}
    assert "mcp" in project["keywords"]
    assert "Programming Language :: Python :: 3.12" in project["classifiers"]
    assert "License :: OSI Approved :: MIT License" in project["classifiers"]
    assert "urls" not in project
    assert {
        "/HANDOFF.md",
        "/.superpowers",
        "/docs/superpowers",
        "/docs/reviews",
    } <= set(sdist_exclude)


def test_github_templates_exist_and_warn_against_sensitive_data():
    bug = (
        PROJECT_ROOT / ".github" / "ISSUE_TEMPLATE" / "bug_report.yml"
    ).read_text(encoding="utf-8")
    feature = (
        PROJECT_ROOT / ".github" / "ISSUE_TEMPLATE" / "feature_request.yml"
    ).read_text(encoding="utf-8")
    config = (
        PROJECT_ROOT / ".github" / "ISSUE_TEMPLATE" / "config.yml"
    ).read_text(encoding="utf-8")
    pull_request = (
        PROJECT_ROOT / ".github" / "PULL_REQUEST_TEMPLATE.md"
    ).read_text(encoding="utf-8")
    bug_data = yaml.safe_load(bug)
    feature_data = yaml.safe_load(feature)
    config_data = yaml.safe_load(config)

    assert "不要提交 API Key" in bug
    assert "provider" in bug
    assert "风险影响" in feature
    assert "blank_issues_enabled: false" in config
    assert "SECURITY.md" in config
    assert [(item.get("id"), item["type"]) for item in bug_data["body"]] == [
        (None, "markdown"),
        ("summary", "textarea"),
        ("reproduction", "textarea"),
        ("expected", "textarea"),
        ("os", "input"),
        ("python", "input"),
        ("uv", "input"),
        ("node", "input"),
        ("flyai_cli", "input"),
        ("mcp_client", "input"),
        ("provider_mode", "dropdown"),
        ("redacted_logs", "textarea"),
        ("sensitive_data", "checkboxes"),
    ]
    bug_fields = {item["id"]: item for item in bug_data["body"] if "id" in item}
    assert {
        field_id
        for field_id, field in bug_fields.items()
        if field.get("validations", {}).get("required") is True
    } == {
        "summary",
        "reproduction",
        "expected",
        "os",
        "python",
        "uv",
        "node",
        "flyai_cli",
        "mcp_client",
        "provider_mode",
    }
    assert all(
        option["required"] is True
        for option in bug_fields["sensitive_data"]["attributes"]["options"]
    )
    assert [(item.get("id"), item["type"]) for item in feature_data["body"]] == [
        (None, "markdown"),
        ("use_case", "textarea"),
        ("proposal", "textarea"),
        ("alternatives", "textarea"),
        ("compatibility", "textarea"),
        ("risk", "textarea"),
    ]
    assert all(
        item["validations"]["required"] is True
        for item in feature_data["body"]
        if "id" in item
    )
    assert config_data["blank_issues_enabled"] is False
    assert config_data["contact_links"][0]["url"] == "../../security/advisories/new"
    assert "uv run pytest -q" in pull_request
    assert "uv run ruff check ." in pull_request


def test_ci_runs_cross_platform_checks_without_secrets():
    workflow = (PROJECT_ROOT / ".github" / "workflows" / "ci.yml").read_text(
        encoding="utf-8"
    )
    workflow_data = yaml.safe_load(workflow)
    quality = workflow_data["jobs"]["quality"]
    steps = quality["steps"]

    assert set(workflow_data["jobs"]) == {"quality"}
    assert quality["runs-on"] == "${{ matrix.os }}"
    assert quality["strategy"] == {
        "fail-fast": False,
        "matrix": {"os": ["ubuntu-latest", "windows-latest"]},
    }
    assert [step["uses"] for step in steps if "uses" in step] == [
        "actions/checkout@v6",
        "actions/setup-python@v6",
        "astral-sh/setup-uv@08807647e7069bb48b6ef5acd8ec9567f424441b",
    ]
    assert steps[1]["with"]["python-version"] == "3.12"
    assert [step["run"] for step in steps if "run" in step] == [
        "uv sync --locked --dev",
        "uv run ruff check .",
        "uv run pytest -q",
        "uv build",
    ]
    assert "ubuntu-latest" in workflow
    assert "windows-latest" in workflow
    assert "actions/checkout@v6" in workflow
    assert "actions/setup-python@v6" in workflow
    assert (
        "astral-sh/setup-uv@08807647e7069bb48b6ef5acd8ec9567f424441b"
        in workflow
    )
    assert 'python-version: "3.12"' in workflow
    assert "uv sync --locked --dev" in workflow
    assert "uv run ruff check ." in workflow
    assert "uv run pytest -q" in workflow
    assert "uv build" in workflow
    assert "secrets." not in workflow
    assert "FLYAI_API_KEY" not in workflow
