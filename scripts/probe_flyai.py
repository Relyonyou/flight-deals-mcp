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
    ) as (read_stream, write_stream, _), ClientSession(
        read_stream, write_stream
    ) as session:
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
            "content": [block.model_dump(mode="json") for block in result.content],
        }


async def _main() -> None:
    result = await probe_direct_mcp(Settings.from_env())
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(_main())
