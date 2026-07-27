"""真实 official_cli 烟雾：搜索、核验与购买短链可达性。

优先走应用服务层，避免内存 MCP 传输在部分 Windows 环境下解析失败；
并降低并发、在核验前短暂等待，减少上游风控误伤。
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import date
from pathlib import Path

import httpx

from flight_deals_mcp.domain.models import RiskPreference, SearchRequest
from flight_deals_mcp.providers.flyai_cli import FlyAICliProvider
from flight_deals_mcp.route_engine.candidate_generator import CandidateGenerator
from flight_deals_mcp.services.search_service import SearchService
from flight_deals_mcp.services.verification_service import VerificationService
from flight_deals_mcp.storage.cache import SearchCache


async def check_link(url: str) -> dict:
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=20) as client:
            response = await client.get(url)
        return {
            "url": url,
            "final_url": str(response.url),
            "status_code": response.status_code,
            "https": str(response.url).startswith("https://"),
        }
    except Exception as exc:  # noqa: BLE001
        return {"url": url, "error": str(exc)}


async def smoke(origin: str, destination: str, departure: str, label: str) -> dict:
    cache_path = Path(".local/smoke-flight-deals.db")
    if cache_path.exists():
        cache_path.unlink()
    for suffix in ("-wal", "-shm", "-journal"):
        side = Path(str(cache_path) + suffix)
        if side.exists():
            side.unlink()

    cache = SearchCache(cache_path)
    await cache.initialize()
    provider = FlyAICliProvider()
    if not await provider.health_check():
        raise RuntimeError("flyai CLI health_check failed")

    # 烟雾降低并发，避免短时间打满上游触发风控。
    search = SearchService(
        provider,
        CandidateGenerator(),
        cache,
        concurrency=2,
        timeout_seconds=60,
    )
    verify = VerificationService(provider, cache)

    request = SearchRequest(
        origin_city=origin,
        destination_city=destination,
        departure_date=date.fromisoformat(departure),
        date_flex_days=0,
        checked_baggage=False,
        max_duration_hours=12,
        risk_preference=RiskPreference.BALANCED,
    )

    started = time.perf_counter()
    result = await search.find(request)
    pick = result.options[0] if result.options else result.baseline
    verify_payload = None
    link_check = None
    if pick is not None:
        await asyncio.sleep(2)
        try:
            verified = await verify.verify(result.search_id, pick.option_id)
            verify_payload = verified.model_dump(mode="json")
            links = [str(link) for link in verified.purchase_links] or [
                str(link) for link in pick.purchase_links
            ]
        except Exception as exc:  # noqa: BLE001
            verify_payload = {"error": repr(exc)}
            links = [str(link) for link in pick.purchase_links]
        if links:
            link_check = await check_link(links[0])

    baseline = result.baseline
    return {
        "label": label,
        "elapsed_seconds": round(time.perf_counter() - started, 1),
        "search_id": result.search_id,
        "coverage": result.coverage.model_dump(),
        "warnings": result.warnings,
        "baseline_price": None if baseline is None else float(baseline.total_price_cny),
        "baseline_flight": (
            None
            if baseline is None or not baseline.segments
            else baseline.segments[0].flight_number
        ),
        "options_count": len(result.options),
        "picked_option_id": None if pick is None else pick.option_id,
        "picked_strategy": None if pick is None else pick.strategy_type.value,
        "picked_price": None if pick is None else float(pick.total_price_cny),
        "verify": None
        if verify_payload is None
        else {
            "available": verify_payload.get("available"),
            "current_price_cny": verify_payload.get("current_price_cny"),
            "still_worth_considering": verify_payload.get("still_worth_considering"),
            "recommendation": verify_payload.get("recommendation"),
            "error": verify_payload.get("error"),
        },
        "link_check": link_check,
    }


async def main() -> None:
    routes = [
        ("北京", "杭州", "2026-08-12", "北京→杭州"),
        ("上海", "成都", "2026-08-12", "上海→成都"),
    ]
    results: list[dict] = []
    for index, (origin, destination, departure, label) in enumerate(routes):
        if index:
            await asyncio.sleep(3)
        print(f"=== smoke {label} ===", flush=True)
        try:
            result = await smoke(origin, destination, departure, label)
            results.append(result)
            print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
        except Exception as exc:  # noqa: BLE001
            err = {"label": label, "error": repr(exc)}
            results.append(err)
            print(json.dumps(err, ensure_ascii=False, indent=2), flush=True)

    out = Path(".local/smoke-2026-07-27.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"WROTE {out}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
