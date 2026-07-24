from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from flight_deals_mcp.domain.models import FlightOption, FlightSearchQuery
from flight_deals_mcp.providers.base import verify_via_search
from flight_deals_mcp.providers.normalizer import normalize_flyai
from flight_deals_mcp.settings import Settings


class FlyAIMcpProvider:
    """使用标准 MCP 与正式 Bearer Key 直连，不模拟 CLI 私有签名。"""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def _call(self, name: str, arguments: dict[str, Any]) -> dict:
        """通过标准 Streamable HTTP 调用一个 FlyAI MCP 工具。"""
        headers = {
            "Authorization": (
                f"Bearer {self.settings.flyai_api_key.get_secret_value()}"
            )
        }
        try:
            async with asyncio.timeout(self.settings.search_timeout_seconds):
                async with httpx.AsyncClient(headers=headers) as http_client:
                    async with streamable_http_client(
                        self.settings.flyai_mcp_url,
                        http_client=http_client,
                    ) as (read_stream, write_stream, _):
                        async with ClientSession(read_stream, write_stream) as session:
                            await session.initialize()
                            result = await session.call_tool(name, arguments)
                            if result.isError or not result.content:
                                raise RuntimeError("FlyAI MCP tool call failed")
                            text = getattr(result.content[0], "text", None)
                            if not text:
                                raise RuntimeError("FlyAI MCP returned no JSON text")
                            try:
                                payload = json.loads(text)
                            except json.JSONDecodeError as exc:
                                raise RuntimeError(
                                    "FlyAI MCP returned invalid JSON text"
                                ) from exc
                            return payload
        except TimeoutError as exc:
            raise RuntimeError(
                "FlyAI MCP timed out after "
                f"{self.settings.search_timeout_seconds} seconds"
            ) from exc

    async def search(self, query: FlightSearchQuery) -> list[FlightOption]:
        """调用官方 search_flight 工具并标准化实时报价。"""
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

    async def verify(self, option: FlightOption) -> FlightOption | None:
        """通过重新搜索核验报价。"""
        return await verify_via_search(self.search, option)

    async def health_check(self) -> bool:
        """通过最小航班查询验证标准 MCP 连接。"""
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
        # 健康检查必须把协议、网络和上游载荷的任意故障统一折叠为不可用。
        except Exception:  # noqa: BLE001
            return False
        return True
