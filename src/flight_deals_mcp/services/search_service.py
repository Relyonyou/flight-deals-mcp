"""在统一预算内编排航班候选搜索。"""

from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from flight_deals_mcp.domain.models import (
    FlightOption,
    FlightSearchQuery,
    FlightSearchResult,
    RiskLevel,
    SearchCoverage,
    SearchRequest,
    StrategyType,
)
from flight_deals_mcp.domain.ranking import rank_options
from flight_deals_mcp.domain.risk import apply_risk
from flight_deals_mcp.providers.base import (
    FlightProvider,
    hidden_city_passenger_duration_minutes,
    hidden_city_two_segment_invariant,
)
from flight_deals_mcp.route_engine.candidate_generator import CandidateGenerator
from flight_deals_mcp.route_engine.connection_validator import (
    combine_self_transfer,
)
from flight_deals_mcp.storage.cache import SearchCache

_JobKind = Literal["baseline", "date", "self_transfer", "hidden_city"]
MAX_PROVIDER_CONCURRENCY = 4
_RISK_PRIORITY = {
    RiskLevel.LOW: 0,
    RiskLevel.MEDIUM: 1,
    RiskLevel.HIGH: 2,
}
_STRATEGY_PRIORITY = {
    StrategyType.OFFICIAL: 0,
    StrategyType.SAME_CITY_AIRPORT: 1,
    StrategyType.DATE_FLEX: 2,
    StrategyType.SELF_TRANSFER: 3,
    StrategyType.HIDDEN_CITY: 4,
}


@dataclass(frozen=True, slots=True)
class _SearchJob:
    """绑定一个可独立结算覆盖状态的搜索任务。"""

    label: str
    kind: _JobKind
    task: asyncio.Task[list[FlightOption]]


class SearchService:
    """在总时限和共享并发上限内编排多类实时航班搜索。"""

    def __init__(
        self,
        provider: FlightProvider,
        generator: CandidateGenerator,
        cache: SearchCache,
        *,
        concurrency: int = 4,
        timeout_seconds: float = 60,
    ) -> None:
        """注入数据源、候选生成器和快照缓存，并设置统一资源预算。"""
        if concurrency < 1:
            raise ValueError("concurrency 必须大于零")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds 必须大于零")
        self.provider = provider
        self.generator = generator
        self.cache = cache
        # 上层配置只能收紧并发，不能突破所有策略共享的 Provider 四调用硬上限。
        self.semaphore = asyncio.Semaphore(min(concurrency, MAX_PROVIDER_CONCURRENCY))
        self.timeout_seconds = timeout_seconds

    async def _search(self, query: FlightSearchQuery) -> list[FlightOption]:
        async with self.semaphore:
            return await self.provider.search(query)

    @staticmethod
    def _is_official_single(option: FlightOption) -> bool:
        return (
            option.strategy_type is StrategyType.OFFICIAL
            and option.ticket_count == 1
            and len(option.segments) == 1
        )

    @staticmethod
    def _clear_derived_fields(
        option: FlightOption,
        *,
        strategy_type: StrategyType,
    ) -> FlightOption:
        return option.model_copy(
            update={
                "strategy_type": strategy_type,
                "baseline_savings_cny": None,
                "score": None,
            }
        )

    async def _date_options(
        self,
        query: FlightSearchQuery,
        strategy_type: StrategyType,
    ) -> list[FlightOption]:
        values = await self._search(query)
        return [
            self._clear_derived_fields(option, strategy_type=strategy_type)
            for option in values
            if option.strategy_type is StrategyType.OFFICIAL
        ]

    async def _hidden_city_options(
        self,
        query: FlightSearchQuery,
        request: SearchRequest,
    ) -> list[FlightOption]:
        values = await self._search(query)
        options: list[FlightOption] = []
        for option in values:
            if option.strategy_type is not StrategyType.OFFICIAL:
                continue
            if not hidden_city_two_segment_invariant(
                option,
                origin_city=request.origin_city,
                true_destination=request.destination_city,
                ticketed_destination=query.destination_city,
            ):
                continue
            options.append(
                option.model_copy(
                    update={
                        "strategy_type": StrategyType.HIDDEN_CITY,
                        "true_destination": request.destination_city,
                        "ticketed_destination": query.destination_city,
                        "total_duration_minutes": hidden_city_passenger_duration_minutes(
                            option
                        ),
                        "baseline_savings_cny": None,
                        "score": None,
                    }
                )
            )
        return options

    async def _self_transfer_options(
        self,
        request: SearchRequest,
        hub: str,
    ) -> list[FlightOption]:
        first_query = FlightSearchQuery(
            origin_city=request.origin_city,
            destination_city=hub,
            departure_date=request.departure_date,
            direct_only=True,
        )
        second_queries = [
            FlightSearchQuery(
                origin_city=hub,
                destination_city=request.destination_city,
                departure_date=request.departure_date + timedelta(days=offset),
                direct_only=True,
            )
            for offset in (0, 1)
        ]
        results = await asyncio.gather(
            self._search(first_query),
            *(self._search(second_query) for second_query in second_queries),
            return_exceptions=True,
        )
        errors = [result for result in results if isinstance(result, Exception)]
        if errors:
            raise errors[0]
        first = results[0]
        second_legs = results[1:]
        assert isinstance(first, list)
        second_singles: list[FlightOption] = []
        for leg in second_legs:
            assert isinstance(leg, list)
            second_singles.extend(
                option for option in leg if self._is_official_single(option)
            )
        # 自中转风险模型绑定“两张独立直达票”，先排除联程或派生策略报价。
        first_singles = [option for option in first if self._is_official_single(option)][:3]
        second_singles = second_singles[:3]
        seen_option_ids: set[str] = set()
        combined_options: list[FlightOption] = []
        for first_option in first_singles:
            for second_option in second_singles:
                combined = combine_self_transfer(first_option, second_option)
                if combined is None or combined.option_id in seen_option_ids:
                    continue
                seen_option_ids.add(combined.option_id)
                combined_options.append(combined)
        return combined_options

    @staticmethod
    def _is_baseline_query(
        query: FlightSearchQuery,
        request: SearchRequest,
    ) -> bool:
        return (
            query.origin_city == request.origin_city
            and query.destination_city == request.destination_city
            and query.departure_date == request.departure_date
            and query.transfer_city is None
        )

    @staticmethod
    def _baseline_candidate(
        option: FlightOption,
        request: SearchRequest,
    ) -> bool:
        return (
            option.strategy_type is StrategyType.OFFICIAL
            and bool(option.segments)
            and option.segments[0].origin_city == request.origin_city
            and option.segments[-1].destination_city == request.destination_city
            and option.segments[0].departure_at.date() == request.departure_date
        )

    @staticmethod
    def _semantic_fingerprint(option: FlightOption) -> str:
        """生成不受采集标识、时间、来源和购买链接影响的航班方案指纹。"""
        payload = {
            "true_destination": option.true_destination,
            "ticketed_destination": option.ticketed_destination,
            "ticket_count": option.ticket_count,
            "segments": [
                {
                    "origin_city": segment.origin_city,
                    "origin_airport": segment.origin_airport,
                    "destination_city": segment.destination_city,
                    "destination_airport": segment.destination_airport,
                    "departure_at": segment.departure_at.astimezone(UTC).isoformat(),
                    "arrival_at": segment.arrival_at.astimezone(UTC).isoformat(),
                    "airline": segment.airline,
                    "flight_number": segment.flight_number,
                    "cabin": segment.cabin,
                }
                for segment in option.segments
            ],
            "total_price_cny": format(
                option.total_price_cny.normalize(),
                "f",
            ),
            "total_duration_minutes": option.total_duration_minutes,
            "requires_airport_change": option.requires_airport_change,
        }
        return json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )

    @staticmethod
    def _representative_key(option: FlightOption) -> tuple[int, int, str]:
        """在同一语义方案的不同标签中确定性选择低风险代表。"""
        return (
            _RISK_PRIORITY[option.risk_level],
            _STRATEGY_PRIORITY[option.strategy_type],
            option.option_id,
        )

    @classmethod
    def _deduplicate(cls, options: list[FlightOption]) -> list[FlightOption]:
        """按语义方案稳定去重，保留风险和策略优先级更高的代表。"""
        representatives: dict[str, FlightOption] = {}
        for option in options:
            fingerprint = cls._semantic_fingerprint(option)
            current = representatives.get(fingerprint)
            if current is None or cls._representative_key(option) < cls._representative_key(
                current
            ):
                representatives[fingerprint] = option
        return [representatives[fingerprint] for fingerprint in sorted(representatives)]

    @classmethod
    def _unscored_sort_key(
        cls,
        option: FlightOption,
    ) -> tuple[int, object, int, int, str, str]:
        """为无基准候选提供不计算得分的确定性排序键。"""
        return (
            _RISK_PRIORITY[option.risk_level],
            option.total_price_cny,
            option.total_duration_minutes,
            _STRATEGY_PRIORITY[option.strategy_type],
            cls._semantic_fingerprint(option),
            option.option_id,
        )

    @staticmethod
    def _select_diverse_top_n(
        options: list[FlightOption],
        *,
        limit: int = 10,
        max_per_group: int = 2,
    ) -> list[FlightOption]:
        """先为每个策略/风险组保留有界代表，再按排名填满剩余名额。"""
        selected: list[FlightOption] = []
        selected_ids: set[str] = set()
        group_counts: dict[tuple[StrategyType, RiskLevel], int] = {}

        for option in options:
            if len(selected) >= limit:
                break
            group = (option.strategy_type, option.risk_level)
            if group_counts.get(group, 0) >= max_per_group:
                continue
            selected.append(option)
            selected_ids.add(option.option_id)
            group_counts[group] = group_counts.get(group, 0) + 1

        for option in options:
            if len(selected) >= limit:
                break
            if option.option_id in selected_ids:
                continue
            selected.append(option)
            selected_ids.add(option.option_id)

        return selected

    @staticmethod
    def _normalize_status(
        coverage: SearchCoverage,
        warnings: list[str],
    ) -> tuple[SearchCoverage, list[str]]:
        """稳定去重覆盖标签和警告，并消除自中转聚合状态矛盾。"""
        completed = list(dict.fromkeys(coverage.completed))
        failed = list(dict.fromkeys(coverage.failed))
        skipped = list(dict.fromkeys(coverage.skipped))
        if "self_transfer" in skipped:
            completed = [label for label in completed if label != "self_transfer"]
        return (
            SearchCoverage(
                completed=completed,
                failed=failed,
                skipped=skipped,
            ),
            list(dict.fromkeys(warnings)),
        )

    async def find(self, request: SearchRequest) -> FlightSearchResult:
        """搜索并返回已完成结果；失败或超时只缩小覆盖范围，不抹掉成功项。"""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.timeout_seconds
        jobs: list[_SearchJob] = []
        try:
            return await self._find(request, jobs, deadline)
        finally:
            await self._settle_jobs(jobs)

    @staticmethod
    async def _settle_jobs(jobs: list[_SearchJob]) -> None:
        """取消并等待所有未完成搜索，确保异常和取消不会遗留后台调用。"""
        tasks = [job.task for job in jobs]
        if not tasks:
            return
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _find(
        self,
        request: SearchRequest,
        jobs: list[_SearchJob],
        deadline: float,
    ) -> FlightSearchResult:
        loop = asyncio.get_running_loop()
        request_key = SearchCache.normalize_request_key(request)
        cached_result_json = await self.cache.get_fresh_by_request_key(request_key)
        if cached_result_json is not None:
            return FlightSearchResult.model_validate_json(cached_result_json)

        search_id = str(uuid.uuid4())
        coverage = SearchCoverage()
        warnings: list[str] = []
        budget_exhausted = False

        date_queries = self.generator.date_queries(request)
        for query in date_queries:
            is_baseline = self._is_baseline_query(query, request)
            label = "baseline" if is_baseline else f"date:{query.departure_date.isoformat()}"
            strategy = StrategyType.OFFICIAL if is_baseline else StrategyType.DATE_FLEX
            if loop.time() >= deadline:
                budget_exhausted = True
                coverage.skipped.append(label)
                continue
            jobs.append(
                _SearchJob(
                    label,
                    "baseline" if is_baseline else "date",
                    asyncio.create_task(self._date_options(query, strategy)),
                )
            )

        hubs: list[str] = []
        if loop.time() >= deadline:
            budget_exhausted = True
            coverage.skipped.append("self_transfer")
        else:
            hubs = self.generator.self_transfer_hubs(request)
            for hub in hubs:
                label = f"self_transfer:{hub}"
                if loop.time() >= deadline:
                    budget_exhausted = True
                    coverage.skipped.append(label)
                    coverage.skipped.append("self_transfer")
                    continue
                jobs.append(
                    _SearchJob(
                        label,
                        "self_transfer",
                        asyncio.create_task(self._self_transfer_options(request, hub)),
                    )
                )

        hidden_queries: list[FlightSearchQuery] = []
        if loop.time() >= deadline:
            budget_exhausted = True
            coverage.skipped.append("hidden_city")
        else:
            hidden_queries = self.generator.hidden_city_queries(request)
            for query in hidden_queries:
                label = f"hidden_city:{query.destination_city}"
                if loop.time() >= deadline:
                    budget_exhausted = True
                    coverage.skipped.append(label)
                    coverage.skipped.append("hidden_city")
                    continue
                jobs.append(
                    _SearchJob(
                        label,
                        "hidden_city",
                        asyncio.create_task(self._hidden_city_options(query, request)),
                    )
                )

        if not any(job.kind == "baseline" for job in jobs):
            coverage.skipped.append("baseline")
        if not hubs:
            coverage.skipped.append("self_transfer")
        if not hidden_queries:
            coverage.skipped.append("hidden_city")

        tasks = {job.task for job in jobs}
        if tasks:
            _, pending = await asyncio.wait(
                tasks,
                timeout=max(0, deadline - loop.time()),
            )
        else:
            pending = set()

        # 先按计划顺序收割已完成任务，再取消超时项，确保输出和覆盖标签可复现。
        all_options: list[FlightOption] = []
        baseline_options: list[FlightOption] = []
        failed_hubs = 0
        pending_hubs = 0
        successful_hubs = 0
        for job in jobs:
            if job.task in pending:
                coverage.skipped.append(job.label)
                if job.kind == "self_transfer":
                    pending_hubs += 1
                continue
            if job.task.cancelled():
                coverage.skipped.append(job.label)
                continue
            error = job.task.exception()
            if error is not None:
                coverage.failed.append(job.label)
                if job.kind == "self_transfer":
                    failed_hubs += 1
                continue
            values = job.task.result()
            coverage.completed.append(job.label)
            all_options.extend(values)
            if job.kind == "baseline":
                baseline_options.extend(values)
            elif job.kind == "self_transfer":
                successful_hubs += 1

        if pending:
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            budget_exhausted = True
        if budget_exhausted:
            warnings.append(f"搜索达到 {self.timeout_seconds:g} 秒总预算，返回已完成的部分结果")

        if hubs:
            if pending_hubs:
                coverage.skipped.append("self_transfer")
            elif successful_hubs:
                coverage.completed.append("self_transfer")
            if failed_hubs:
                coverage.failed.append(f"self_transfer:{failed_hubs}_hub_queries")
        if coverage.failed:
            warnings.append("部分搜索失败，覆盖范围已在 coverage.failed 中列明")

        baseline_candidates = [
            safe
            for option in baseline_options
            if self._baseline_candidate(option, request)
            and (safe := apply_risk(option, request)) is not None
        ]
        baseline = min(
            baseline_candidates,
            key=lambda option: (
                option.total_price_cny,
                option.total_duration_minutes,
                option.option_id,
            ),
            default=None,
        )

        if baseline is not None:
            baseline_airports = (
                baseline.segments[0].origin_airport,
                baseline.segments[-1].destination_airport,
            )
            classified: list[FlightOption] = []
            for option in all_options:
                if (
                    option.strategy_type is StrategyType.OFFICIAL
                    and option.segments
                    and (
                        option.segments[0].origin_airport,
                        option.segments[-1].destination_airport,
                    )
                    != baseline_airports
                ):
                    classified.append(
                        self._clear_derived_fields(
                            option,
                            strategy_type=StrategyType.SAME_CITY_AIRPORT,
                        )
                    )
                else:
                    classified.append(option)
            all_options = classified

        risk_filtered = [
            safe for option in all_options if (safe := apply_risk(option, request)) is not None
        ]
        deduplicated = self._deduplicate(risk_filtered)
        if baseline is None:
            warnings.append(
                "当前数据源未返回原始日期与城市的官方基准报价，候选未计算节省额或排名分"
            )
            options = self._select_diverse_top_n(
                sorted(
                    deduplicated,
                    key=self._unscored_sort_key,
                ),
            )
        else:
            options = self._select_diverse_top_n(
                rank_options(
                    deduplicated,
                    baseline,
                    request,
                ),
            )

        coverage, warnings = self._normalize_status(coverage, warnings)
        result = FlightSearchResult(
            search_id=search_id,
            coverage=coverage,
            baseline=baseline,
            options=options,
            warnings=warnings,
            searched_at=datetime.now(UTC),
        )
        remaining = deadline - loop.time()
        try:
            if remaining <= 0:
                raise TimeoutError
            async with asyncio.timeout(remaining):
                await self.cache.put_raw(
                    search_id,
                    request.model_dump_json(),
                    result.model_dump_json(),
                    request_key=request_key,
                )
        except TimeoutError:
            if "cache" not in coverage.failed:
                coverage.failed.append("cache")
            warning = "搜索总预算已耗尽，结果缓存写入失败"
            if warning not in warnings:
                warnings.append(warning)
            result = result.model_copy(update={"coverage": coverage, "warnings": warnings})
        except Exception:  # noqa: BLE001 - 缓存属于可降级边界，普通写入异常不能丢搜索结果。
            if "cache" not in coverage.failed:
                coverage.failed.append("cache")
            warning = "搜索结果缓存写入失败，已直接返回实时搜索结果"
            if warning not in warnings:
                warnings.append(warning)
            result = result.model_copy(update={"coverage": coverage, "warnings": warnings})
        return result
