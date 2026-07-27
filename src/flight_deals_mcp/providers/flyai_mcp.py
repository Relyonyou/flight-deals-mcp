from __future__ import annotations

import asyncio
import json
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import McpError

from flight_deals_mcp.domain.models import FlightOption, FlightSearchQuery
from flight_deals_mcp.providers.base import verify_via_search
from flight_deals_mcp.providers.normalizer import normalize_flyai
from flight_deals_mcp.settings import Settings

OFFICIAL_FLYAI_MCP_URL = "https://flyai.open.fliggy.com/mcp"
CHINA_TIMEZONE = timezone(timedelta(hours=8), name="Asia/Shanghai")
logger = logging.getLogger(__name__)


class FlyAIProviderError(RuntimeError):
    """表示可安全折叠为 provider 不可用的协议或上游错误。"""


_TRANSIENT_ERRORS = (
    TimeoutError,
    ConnectionError,
    OSError,
    httpx.TransportError,
    httpx.ConnectError,
    httpx.ReadTimeout,
)


async def _retry_once(awaitable_factory):
    """对瞬时错误最多重试一次，业务/配置错误不重试。"""
    try:
        return await awaitable_factory()
    except FlyAIProviderError:
        raise
    except _TRANSIENT_ERRORS:
        return await awaitable_factory()


def _current_china_date() -> date:
    """返回固定 UTC+08:00 下的当前中国本地日期。"""
    return datetime.now(CHINA_TIMEZONE).date()


def _official_endpoint(url: str) -> str:
    """只接受正式 FlyAI HTTPS endpoint，并规范化单个尾斜杠。"""
    if url == OFFICIAL_FLYAI_MCP_URL or url == f"{OFFICIAL_FLYAI_MCP_URL}/":
        return OFFICIAL_FLYAI_MCP_URL
    raise ValueError(
        f"FlyAI MCP requires official FlyAI MCP endpoint: {OFFICIAL_FLYAI_MCP_URL}"
    )


def _extract_payload(result: Any) -> dict:
    """从 MCP 结构化结果和全部文本块中提取唯一业务载荷。"""
    if result.isError:
        raise FlyAIProviderError("FlyAI MCP tool call failed")

    candidates: list[dict] = []
    structured = getattr(result, "structuredContent", None)
    if isinstance(structured, dict) and "status" in structured:
        candidates.append(structured)

    for block in result.content:
        text = getattr(block, "text", None)
        if not isinstance(text, str):
            continue
        try:
            decoded = json.loads(text)
        except json.JSONDecodeError:
            continue
        if isinstance(decoded, dict) and "status" in decoded:
            candidates.append(decoded)

    if not candidates:
        raise FlyAIProviderError("FlyAI MCP returned no JSON payload")
    payload = candidates[0]
    if any(candidate != payload for candidate in candidates[1:]):
        raise FlyAIProviderError("FlyAI MCP returned conflicting JSON payloads")
    return payload


class FlyAIMcpProvider:
    """使用标准 MCP 与正式 Bearer Key 直连，不模拟 CLI 私有签名。"""

    def __init__(self, settings: Settings) -> None:
        if settings.provider_mode != "direct_mcp":
            raise ValueError(
                "FlyAIMcpProvider requires provider_mode='direct_mcp'"
            )
        if (
            settings.flyai_api_key is None
            or not settings.flyai_api_key.get_secret_value().strip()
        ):
            raise ValueError("FlyAIMcpProvider requires a non-empty FLYAI_API_KEY")
        _official_endpoint(settings.flyai_mcp_url)
        self.settings = settings

    async def _call(self, name: str, arguments: dict[str, Any]) -> dict:
        """通过标准 Streamable HTTP 调用一个 FlyAI MCP 工具。"""
        endpoint = _official_endpoint(self.settings.flyai_mcp_url)
        headers = {
            "Authorization": (
                f"Bearer {self.settings.flyai_api_key.get_secret_value()}"
            )
        }
        try:
            async with asyncio.timeout(self.settings.search_timeout_seconds):
                async with httpx.AsyncClient(
                    headers=headers,
                    timeout=self.settings.search_timeout_seconds,
                ) as http_client:
                    async with streamable_http_client(
                        endpoint,
                        http_client=http_client,
                    ) as (read_stream, write_stream, _):
                        async with ClientSession(read_stream, write_stream) as session:
                            await session.initialize()
                            result = await session.call_tool(name, arguments)
                            return _extract_payload(result)
        except TimeoutError as exc:
            raise FlyAIProviderError(
                "FlyAI MCP timed out after "
                f"{self.settings.search_timeout_seconds} seconds"
            ) from exc

    async def search(self, query: FlightSearchQuery) -> list[FlightOption]:
        """调用官方 search_flight 工具并标准化实时报价。"""

        async def _execute() -> list[FlightOption]:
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
            return normalize_flyai(
                await self._call("search_flight", arguments),
                query,
            )

        return await _retry_once(_execute)

    async def verify(self, option: FlightOption) -> FlightOption | None:
        """通过重新搜索核验报价。"""
        return await verify_via_search(self.search, option)

    async def health_check(self) -> bool:
        """通过最小航班查询验证标准 MCP 连接。"""
        try:
            payload = await self._call(
                "search_flight",
                {
                    "origin": "北京",
                    "destination": "杭州",
                    "depDate": (
                        _current_china_date() + timedelta(days=7)
                    ).isoformat(),
                    "limit": 1,
                },
            )
        except (FlyAIProviderError, McpError, httpx.HTTPError, OSError) as exc:
            logger.warning("FlyAI MCP health check failed: %s", exc)
            return False
        if payload.get("status") != 0:
            logger.warning(
                "FlyAI MCP health check returned failure: %s",
                payload.get("message"),
            )
            return False
        return True
