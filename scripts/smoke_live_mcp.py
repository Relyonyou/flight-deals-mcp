"""真实 official_cli MCP 烟雾：搜索、核验与购买短链可达性。"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import httpx
from mcp.shared.memory import create_connected_server_and_client_session

from flight_deals_mcp.providers.flyai_cli import FlyAICliProvider
from flight_deals_mcp.route_engine.candidate_generator import CandidateGenerator
from flight_deals_mcp.server import create_server
from flight_deals_mcp.services.search_service import SearchService
from flight_deals_mcp.services.verification_service import VerificationService
from flight_deals_mcp.storage.cache import SearchCache


def _tool_payload(result) -> dict:
    if result.structuredContent is not None:
        return result.structuredContent
    if result.content:
        text = getattr(result.content[0], "text", None)
        if isinstance(text, str):
            return json.loads(text)
    raise RuntimeError("MCP tool returned no structured payload")


async def smoke(origin: str, destination: str, departure: str, label: str) -> dict:
    cache = SearchCache(Path(".local/smoke-flight-deals.db"))
    await cache.initialize()
    provider = FlyAICliProvider()
    if not await provider.health_check():
        raise RuntimeError("flyai CLI health_check failed")
    search = SearchService(
        provider,
        CandidateGenerator(),
        cache,
        concurrency=4,
        timeout_seconds=60,
    )
    verify = VerificationService(provider, cache)
    server = create_server(search, verify)

    started = time.perf_counter()
    async with create_connected_server_and_client_session(server) as session:
        tools = await session.list_tools()
        tool_names = sorted(tool.name for tool in tools.tools)
        search_result = await session.call_tool(
            "find_flight_options",
            {
                "origin_city": origin,
                "destination_city": destination,
                "departure_date": departure,
                "date_flex_days": 0,
                "checked_baggage": False,
                "max_duration_hours": 12,
                "risk_preference": "balanced",
            },
        )
        payload = _tool_payload(search_result)
        options = payload.get("options") or []
        baseline = payload.get("baseline")
        pick = options[0] if options else baseline
        verify_payload = None
        link_check = None
        if pick is not None:
            verify_payload = _tool_payload(
                await session.call_tool(
                    "verify_flight_option",
                    {
                        "search_id": payload["search_id"],
                        "option_id": pick["option_id"],
                    },
                )
            )
            links = verify_payload.get("purchase_links") or pick.get("purchase_links") or []
            if links:
                url = links[0]
                try:
                    async with httpx.AsyncClient(follow_redirects=True, timeout=20) as client:
                        response = await client.get(url)
                    link_check = {
                        "url": url,
                        "final_url": str(response.url),
                        "status_code": response.status_code,
                        "https": str(response.url).startswith("https://"),
                    }
                except Exception as exc:  # noqa: BLE001 - 烟雾记录链接失败即可
                    link_check = {"url": url, "error": str(exc)}

    return {
        "label": label,
        "tools": tool_names,
        "elapsed_seconds": round(time.perf_counter() - started, 1),
        "search_id": payload.get("search_id"),
        "coverage": payload.get("coverage"),
        "warnings": payload.get("warnings"),
        "baseline_price": None if baseline is None else baseline.get("total_price_cny"),
        "baseline_flight": (
            None
            if baseline is None or not baseline.get("segments")
            else baseline["segments"][0].get("flight_number")
        ),
        "options_count": len(options),
        "picked_option_id": None if pick is None else pick.get("option_id"),
        "picked_strategy": None if pick is None else pick.get("strategy_type"),
        "picked_price": None if pick is None else pick.get("total_price_cny"),
        "verify": None
        if verify_payload is None
        else {
            "available": verify_payload.get("available"),
            "current_price_cny": verify_payload.get("current_price_cny"),
            "still_worth_considering": verify_payload.get("still_worth_considering"),
            "recommendation": verify_payload.get("recommendation"),
        },
        "link_check": link_check,
    }


async def main() -> None:
    routes = [
        ("北京", "杭州", "2026-08-12", "北京→杭州"),
        ("上海", "成都", "2026-08-12", "上海→成都"),
    ]
    results: list[dict] = []
    for origin, destination, departure, label in routes:
        print(f"=== smoke {label} ===", flush=True)
        try:
            result = await smoke(origin, destination, departure, label)
            results.append(result)
            print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
        except Exception as exc:  # noqa: BLE001 - 烟雾汇总失败原因
            err = {"label": label, "error": repr(exc)}
            results.append(err)
            print(json.dumps(err, ensure_ascii=False, indent=2), flush=True)

    out = Path(".local/smoke-2026-07-27.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"WROTE {out}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
