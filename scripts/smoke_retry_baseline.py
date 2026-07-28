"""冷却后自动重试：仅基准搜索 + 核验，成功退出 0，风控退出 2，其它失败退出 1。"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from datetime import UTC, date, datetime
from pathlib import Path

import httpx

from flight_deals_mcp.domain.models import (
    FlightSearchQuery,
    FlightSearchResult,
    RiskPreference,
    SearchCoverage,
    SearchRequest,
)
from flight_deals_mcp.domain.risk import apply_risk
from flight_deals_mcp.providers.flyai_cli import FlyAICliProvider
from flight_deals_mcp.services.verification_service import VerificationService
from flight_deals_mcp.storage.cache import SearchCache

ROUTES = [
    ("北京", "杭州", "2026-08-12", "北京→杭州"),
    ("上海", "成都", "2026-08-12", "上海→成都"),
]
OUT = Path(".local/smoke-retry-latest.json")


def _is_risk_control(exc: BaseException) -> bool:
    text = str(exc)
    return "403" in text or "Abnormal access" in text or "risk control" in text.lower()


async def _check_link(url: str) -> dict:
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=20) as client:
            response = await client.get(url)
        return {
            "status_code": response.status_code,
            "https": str(response.url).startswith("https://"),
            "final_url": str(response.url),
        }
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)}


async def _one_route(
    provider: FlyAICliProvider,
    origin: str,
    destination: str,
    day: str,
    label: str,
) -> dict:
    started = time.perf_counter()
    query = FlightSearchQuery(
        origin_city=origin,
        destination_city=destination,
        departure_date=date.fromisoformat(day),
    )
    options = await provider.search(query)
    request = SearchRequest(
        origin_city=origin,
        destination_city=destination,
        departure_date=date.fromisoformat(day),
        date_flex_days=0,
        checked_baggage=False,
        max_duration_hours=12,
        risk_preference=RiskPreference.BALANCED,
    )
    safe: list = []
    for option in options:
        filtered = apply_risk(option, request)
        if filtered is not None:
            safe.append(filtered)
    if not safe:
        return {
            "label": label,
            "ok": False,
            "error": "no safe options after risk filter",
            "elapsed_seconds": round(time.perf_counter() - started, 1),
        }

    baseline = min(
        safe,
        key=lambda option: (
            option.total_price_cny,
            option.total_duration_minutes,
            option.option_id,
        ),
    )
    result = FlightSearchResult(
        search_id=f"retry-{origin}-{destination}-{day}",
        coverage=SearchCoverage(completed=["baseline"]),
        baseline=baseline,
        options=[baseline],
        searched_at=datetime.now(UTC),
    )
    db = Path(".local/smoke-retry.db")
    if db.exists():
        db.unlink()
    cache = SearchCache(db)
    await cache.initialize()
    await cache.put_raw(
        result.search_id,
        request.model_dump_json(),
        result.model_dump_json(),
    )
    await asyncio.sleep(2)
    verified = await VerificationService(provider, cache).verify(
        result.search_id,
        baseline.option_id,
    )
    links = [str(link) for link in verified.purchase_links] or [
        str(link) for link in baseline.purchase_links
    ]
    link_check = await _check_link(links[0]) if links else None
    return {
        "label": label,
        "ok": bool(verified.available),
        "elapsed_seconds": round(time.perf_counter() - started, 1),
        "baseline_price": float(baseline.total_price_cny),
        "baseline_flight": baseline.segments[0].flight_number,
        "verify": {
            "available": verified.available,
            "current_price_cny": (
                None
                if verified.current_price_cny is None
                else float(verified.current_price_cny)
            ),
            "still_worth_considering": verified.still_worth_considering,
            "recommendation": verified.recommendation,
        },
        "link_check": link_check,
    }


async def main() -> int:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    provider = FlyAICliProvider()
    if not await provider.health_check():
        payload = {"ok": False, "error": "flyai health_check failed"}
        OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(payload, ensure_ascii=False), flush=True)
        return 1

    rows: list[dict] = []
    try:
        for index, (origin, destination, day, label) in enumerate(ROUTES):
            if index:
                await asyncio.sleep(5)
            print(f"=== retry {label} ===", flush=True)
            row = await _one_route(provider, origin, destination, day, label)
            rows.append(row)
            print(json.dumps(row, ensure_ascii=False, indent=2), flush=True)
            if not row.get("ok"):
                break
    except Exception as exc:  # noqa: BLE001
        payload = {
            "ok": False,
            "error": repr(exc),
            "risk_control": _is_risk_control(exc),
            "rows": rows,
            "finished_at": datetime.now(UTC).isoformat(),
        }
        OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(payload, ensure_ascii=False), flush=True)
        return 2 if _is_risk_control(exc) else 1

    ok = bool(rows) and all(row.get("ok") for row in rows)
    payload = {
        "ok": ok,
        "rows": rows,
        "finished_at": datetime.now(UTC).isoformat(),
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": ok, "routes": len(rows)}, ensure_ascii=False), flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
