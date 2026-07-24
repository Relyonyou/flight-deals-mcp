"""将航班搜索与购买前核验服务暴露为本地 stdio MCP 工具。"""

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
from flight_deals_mcp.providers.flyai_mcp import FlyAIMcpProvider
from flight_deals_mcp.route_engine.candidate_generator import CandidateGenerator
from flight_deals_mcp.services.search_service import SearchService
from flight_deals_mcp.services.verification_service import VerificationService
from flight_deals_mcp.settings import Settings
from flight_deals_mcp.storage.cache import SearchCache


def create_server(
    search_service: SearchService,
    verification_service: VerificationService,
) -> FastMCP:
    """创建只含搜索与核验工具的 MCP Server，依赖均由调用方注入。"""
    server = FastMCP(
        "国内低价航班路线发现",
        instructions=(
            "先调用 find_flight_options 比较候选方案；用户准备购买前，"
            "必须调用 verify_flight_option 重新核验价格、库存与航段。"
            "隐藏城市方案属于高风险信息，必须完整保留风险提示。"
        ),
        # stdio 的 stdout 专用于 MCP 协议；应用诊断只允许进入 stderr。
        log_level="ERROR",
    )

    @server.tool()
    async def find_flight_options(
        origin_city: str,
        destination_city: str,
        departure_date: str,
        date_flex_days: int = 0,
        checked_baggage: bool = False,
        max_duration_hours: int = 12,
        risk_preference: RiskPreference = RiskPreference.CONSERVATIVE,
    ) -> FlightSearchResult:
        """搜索国内单程、1 名成人、经济舱方案，并返回可比较的结构化结果。

        输入出发城市、目的城市和日期，可选择日期浮动、托运行李、最长耗时与
        风险偏好。结果包含基准报价、扩展候选、覆盖范围、风险提示和查询时间。
        """
        # MVP 固定为单程、1 名成人和经济舱，因此这些条件不暴露为可变参数。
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

    @server.tool()
    async def verify_flight_option(
        search_id: str,
        option_id: str,
    ) -> VerificationResult:
        """购买前重新核验指定方案，并返回最新价格、可售状态、航段与购买链接。

        输入首次搜索标识和候选方案标识。该工具会调用实时数据源，不会把缓存旧价
        当作核验结果；未知标识或无效快照由服务层明确报错。
        """
        return await verification_service.verify(search_id, option_id)

    return server


async def _build_default_server() -> FastMCP:
    """根据显式 provider 模式构造生产服务，并初始化本地短时缓存。"""
    settings = Settings.from_env()
    cache = SearchCache(
        Path(".local/flight-deals.db"),
        ttl_seconds=settings.cache_ttl_seconds,
    )
    await cache.initialize()

    # 体验模式通过官方 CLI 使用其本地认证；标准 MCP 直连则必须使用正式 Key。
    provider = (
        FlyAIMcpProvider(settings)
        if settings.provider_mode == "direct_mcp"
        else FlyAICliProvider()
    )
    search_service = SearchService(
        provider,
        CandidateGenerator(),
        cache,
        concurrency=settings.provider_concurrency,
        timeout_seconds=settings.search_timeout_seconds,
    )
    verification_service = VerificationService(provider, cache)
    return create_server(search_service, verification_service)


def main() -> None:
    """启动本地 stdio MCP；stdout 仅由 MCP 协议传输占用。"""
    server = asyncio.run(_build_default_server())
    server.run(transport="stdio")
