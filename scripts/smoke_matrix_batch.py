"""按矩阵批次跑基准搜索 + 核验，控制间隔以降低风控。

默认跑全部 24 行；可用环境变量 SMOKE_MATRIX_IDS=1,2,3 限定子集。
"""

from __future__ import annotations

import asyncio
import json
import os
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

ALL_ROUTES = [
    (1, "北京", "杭州", "2026-08-12", "北京→杭州"),
    (2, "北京", "杭州", "2026-08-19", "北京→杭州"),
    (3, "上海", "成都", "2026-08-12", "上海→成都"),
    (4, "上海", "成都", "2026-08-19", "上海→成都"),
    (5, "广州", "西安", "2026-08-12", "广州→西安"),
    (6, "广州", "西安", "2026-08-19", "广州→西安"),
    (7, "深圳", "武汉", "2026-08-12", "深圳→武汉"),
    (8, "深圳", "武汉", "2026-08-19", "深圳→武汉"),
    (9, "成都", "南京", "2026-08-12", "成都→南京"),
    (10, "成都", "南京", "2026-08-19", "成都→南京"),
    (11, "重庆", "上海", "2026-08-12", "重庆→上海"),
    (12, "重庆", "上海", "2026-08-19", "重庆→上海"),
    (13, "武汉", "广州", "2026-08-12", "武汉→广州"),
    (14, "武汉", "广州", "2026-08-19", "武汉→广州"),
    (15, "杭州", "北京", "2026-08-12", "杭州→北京"),
    (16, "杭州", "北京", "2026-08-19", "杭州→北京"),
    (17, "南京", "昆明", "2026-08-12", "南京→昆明"),
    (18, "南京", "昆明", "2026-08-19", "南京→昆明"),
    (19, "西安", "深圳", "2026-08-12", "西安→深圳"),
    (20, "西安", "深圳", "2026-08-19", "西安→深圳"),
    (21, "长沙", "北京", "2026-08-12", "长沙→北京"),
    (22, "长沙", "北京", "2026-08-19", "长沙→北京"),
    (23, "青岛", "厦门", "2026-08-12", "青岛→厦门"),
    (24, "青岛", "厦门", "2026-08-19", "青岛→厦门"),
]
OUT = Path(".local/smoke-matrix-batch.json")
PAUSE_BETWEEN_ROUTES_SECONDS = 8


def _selected_routes() -> list[tuple[int, str, str, str, str]]:
    raw = os.getenv("SMOKE_MATRIX_IDS", "").strip()
    if not raw:
        return ALL_ROUTES
    wanted = {int(part.strip()) for part in raw.split(",") if part.strip()}
    return [route for route in ALL_ROUTES if route[0] in wanted]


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
    matrix_id: int,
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
            "matrix_id": matrix_id,
            "label": label,
            "date": day,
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
        search_id=f"matrix-{matrix_id}-{day}",
        coverage=SearchCoverage(completed=["baseline"]),
        baseline=baseline,
        options=[baseline],
        searched_at=datetime.now(UTC),
    )
    db = Path(f".local/smoke-matrix-{matrix_id}.db")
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
        "matrix_id": matrix_id,
        "label": label,
        "date": day,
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
    routes = _selected_routes()
    provider = FlyAICliProvider()
    if not await provider.health_check():
        payload = {"ok": False, "error": "flyai health_check failed"}
        OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(payload, ensure_ascii=False), flush=True)
        return 1

    rows: list[dict] = []
    stopped_by_risk = False
    for index, route in enumerate(routes):
        if index:
            await asyncio.sleep(PAUSE_BETWEEN_ROUTES_SECONDS)
        matrix_id, origin, destination, day, label = route
        print(f"=== matrix #{matrix_id} {label} {day} ===", flush=True)
        try:
            row = await _one_route(provider, matrix_id, origin, destination, day, label)
        except Exception as exc:  # noqa: BLE001
            row = {
                "matrix_id": matrix_id,
                "label": label,
                "date": day,
                "ok": False,
                "error": repr(exc),
                "risk_control": _is_risk_control(exc),
            }
            rows.append(row)
            print(json.dumps(row, ensure_ascii=False, indent=2), flush=True)
            if _is_risk_control(exc):
                stopped_by_risk = True
                break
            continue
        rows.append(row)
        print(json.dumps(row, ensure_ascii=False, indent=2), flush=True)

    ok = bool(rows) and all(row.get("ok") for row in rows) and not stopped_by_risk
    payload = {
        "ok": ok,
        "stopped_by_risk": stopped_by_risk,
        "rows": rows,
        "finished_at": datetime.now(UTC).isoformat(),
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "ok": ok,
                "completed": len(rows),
                "success": sum(1 for row in rows if row.get("ok")),
                "stopped_by_risk": stopped_by_risk,
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    if stopped_by_risk:
        return 2
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
