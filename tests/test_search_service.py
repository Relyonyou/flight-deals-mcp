"""搜索编排服务的行为测试。"""

from __future__ import annotations

import asyncio
import gc
import json
import time
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest

from flight_deals_mcp.domain import models
from flight_deals_mcp.domain.models import (
    FlightOption,
    FlightSearchQuery,
    RiskLevel,
    RiskPreference,
    SearchRequest,
    StrategyType,
)
from flight_deals_mcp.storage.cache import SearchCache

QUERY_DATE = date(2026, 8, 12)
CHINA_TIME = timezone(timedelta(hours=8))


def _query_key(query: FlightSearchQuery) -> tuple[Any, ...]:
    return (
        query.origin_city,
        query.destination_city,
        query.departure_date,
        query.transfer_city,
        query.direct_only,
    )


class StaticGenerator:
    """为编排测试提供数量可控且顺序稳定的三类候选。"""

    def __init__(
        self,
        *,
        dates: list[FlightSearchQuery] | None = None,
        hubs: list[str] | None = None,
        hidden: list[FlightSearchQuery] | None = None,
    ) -> None:
        self.dates = dates
        self.hubs = hubs or []
        self.hidden = hidden or []

    def date_queries(self, request: SearchRequest) -> list[FlightSearchQuery]:
        """返回显式日期候选，默认只包含原始请求。"""
        return self.dates or [
            FlightSearchQuery(
                origin_city=request.origin_city,
                destination_city=request.destination_city,
                departure_date=request.departure_date,
            )
        ]

    def self_transfer_hubs(self, request: SearchRequest) -> list[str]:
        """返回显式枢纽候选。"""
        return list(self.hubs)

    def hidden_city_queries(
        self,
        request: SearchRequest,
    ) -> list[FlightSearchQuery]:
        """返回显式隐藏城市候选。"""
        return list(self.hidden)


class ExplodingGenerator(StaticGenerator):
    """在指定候选生成阶段抛错，用于验证已创建任务会被收束。"""

    def __init__(self, failure_stage: str) -> None:
        super().__init__(hubs=["上海"])
        self.failure_stage = failure_stage

    def self_transfer_hubs(self, request: SearchRequest) -> list[str]:
        """按测试配置在自中转候选阶段失败。"""
        if self.failure_stage == "self_transfer":
            raise RuntimeError("self-transfer generator failure")
        return super().self_transfer_hubs(request)

    def hidden_city_queries(
        self,
        request: SearchRequest,
    ) -> list[FlightSearchQuery]:
        """按测试配置在隐藏城市候选阶段失败。"""
        if self.failure_stage == "hidden_city":
            raise RuntimeError("hidden-city generator failure")
        return super().hidden_city_queries(request)


class SlowDateGenerator(StaticGenerator):
    """在首个同步候选阶段耗尽预算，并记录后续阶段是否仍被调用。"""

    def __init__(self, delay_seconds: float) -> None:
        super().__init__()
        self.delay_seconds = delay_seconds
        self.self_transfer_calls = 0
        self.hidden_calls = 0

    def date_queries(self, request: SearchRequest) -> list[FlightSearchQuery]:
        """阻塞到预算耗尽后返回原始日期查询。"""
        time.sleep(self.delay_seconds)
        return super().date_queries(request)

    def self_transfer_hubs(self, request: SearchRequest) -> list[str]:
        """记录预算耗尽后不应发生的自中转生成调用。"""
        self.self_transfer_calls += 1
        return super().self_transfer_hubs(request)

    def hidden_city_queries(
        self,
        request: SearchRequest,
    ) -> list[FlightSearchQuery]:
        """记录预算耗尽后不应发生的隐藏城市生成调用。"""
        self.hidden_calls += 1
        return super().hidden_city_queries(request)


class ControlledProvider:
    """以真实异步等待记录搜索并发，并按查询返回可控结果。"""

    def __init__(
        self,
        responses: dict[tuple[Any, ...], list[FlightOption]] | None = None,
        *,
        delay_seconds: float = 0,
    ) -> None:
        self.responses = responses or {}
        self.failures: set[tuple[Any, ...]] = set()
        self.delays: dict[tuple[Any, ...], float] = {}
        self.delay_seconds = delay_seconds
        self.seen: list[FlightSearchQuery] = []
        self.active = 0
        self.peak = 0
        self.failure_raised = asyncio.Event()

    async def search(self, query: FlightSearchQuery) -> list[FlightOption]:
        """执行可取消的异步搜索，并记录实际同时运行的调用数。"""
        key = _query_key(query)
        self.seen.append(query)
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            await asyncio.sleep(self.delays.get(key, self.delay_seconds))
            if key in self.failures:
                self.failure_raised.set()
                raise RuntimeError("simulated provider failure")
            return list(self.responses.get(key, []))
        finally:
            self.active -= 1

    async def verify(self, option: FlightOption) -> FlightOption | None:
        """满足 Provider 协议；本任务不通过该入口核验。"""
        return option

    async def health_check(self) -> bool:
        """满足 Provider 协议并报告测试数据源可用。"""
        return True


class FailingCache:
    """模拟普通缓存写入故障。"""

    async def get_fresh_by_request_key(self, request_key: str) -> str | None:
        """测试桩：无缓存命中。"""
        return None

    async def put_raw(
        self,
        search_id: str,
        request_json: str,
        result_json: str,
        *,
        request_key: str | None = None,
        created_at: datetime | None = None,
    ) -> None:
        """始终报告缓存不可用。"""
        raise RuntimeError("simulated cache failure")


class SlowCache:
    """模拟可取消的慢缓存写入。"""

    def __init__(self, delay_seconds: float = 1) -> None:
        self.delay_seconds = delay_seconds
        self.active = 0
        self.started = asyncio.Event()

    async def get_fresh_by_request_key(self, request_key: str) -> str | None:
        """测试桩：无缓存命中。"""
        return None

    async def put_raw(
        self,
        search_id: str,
        request_json: str,
        result_json: str,
        *,
        request_key: str | None = None,
        created_at: datetime | None = None,
    ) -> None:
        """等待指定时长，并在取消时可靠清理活动计数。"""
        self.active += 1
        self.started.set()
        try:
            await asyncio.sleep(self.delay_seconds)
        finally:
            self.active -= 1


def _request(
    *,
    preference: RiskPreference = RiskPreference.BALANCED,
    max_duration_hours: int = 12,
) -> SearchRequest:
    return SearchRequest(
        origin_city="北京",
        destination_city="杭州",
        departure_date=QUERY_DATE,
        date_flex_days=1,
        max_duration_hours=max_duration_hours,
        risk_preference=preference,
    )


def _service(
    provider: ControlledProvider,
    generator: StaticGenerator,
    cache: SearchCache,
    *,
    concurrency: int = 4,
    timeout_seconds: float = 60,
):
    from flight_deals_mcp.services.search_service import SearchService

    return SearchService(
        provider,
        generator,
        cache,
        concurrency=concurrency,
        timeout_seconds=timeout_seconds,
    )


def _baseline_query(*, departure_date: date = QUERY_DATE) -> FlightSearchQuery:
    return FlightSearchQuery(
        origin_city="北京",
        destination_city="杭州",
        departure_date=departure_date,
    )


def _hidden_query(destination: str = "武汉") -> FlightSearchQuery:
    return FlightSearchQuery(
        origin_city="北京",
        destination_city=destination,
        departure_date=QUERY_DATE,
        transfer_city="杭州",
    )


async def _cancel_new_tasks(
    tasks_before: set[asyncio.Task[Any]],
) -> list[asyncio.Task[Any]]:
    """清理失败实现可能遗留的测试任务，并返回清理前仍未完成的任务。"""
    current = asyncio.current_task()
    leaked = [
        task
        for task in asyncio.all_tasks()
        if task is not current and task not in tasks_before and not task.done()
    ]
    for task in leaked:
        task.cancel()
    await asyncio.gather(*leaked, return_exceptions=True)
    return leaked


def test_search_result_models_preserve_coverage_and_baseline(option_factory):
    """搜索结果应显式携带覆盖范围、基准与搜索时间。"""
    assert hasattr(models, "SearchCoverage")
    assert hasattr(models, "FlightSearchResult")

    coverage = models.SearchCoverage(
        completed=["baseline"],
        failed=["hidden_city:武汉"],
        skipped=["date:2026-08-11"],
    )
    baseline = option_factory.official(price="700", duration=120)
    result = models.FlightSearchResult(
        search_id="search-1",
        coverage=coverage,
        baseline=baseline,
        options=[baseline],
        warnings=["部分搜索未完成"],
        searched_at=datetime(2026, 8, 1, tzinfo=UTC),
    )

    assert result.coverage == coverage
    assert result.baseline is baseline


@pytest.mark.asyncio
async def test_cancelling_find_settles_all_provider_jobs(tmp_path):
    """调用方取消 find 时，服务必须取消并等待全部 Provider 调用后再传播取消。"""
    provider = ControlledProvider(delay_seconds=1)
    service = _service(
        provider,
        StaticGenerator(hubs=["上海"], hidden=[_hidden_query()]),
        SearchCache(tmp_path / "cache.db"),
    )
    tasks_before = set(asyncio.all_tasks())
    find_task = asyncio.create_task(service.find(_request(preference=RiskPreference.EXPLORATORY)))
    while provider.active == 0:
        await asyncio.sleep(0)

    find_task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await find_task
    active_after_cancel = provider.active
    leaked = await _cancel_new_tasks(tasks_before)

    assert active_after_cancel == 0
    assert leaked == []


@pytest.mark.asyncio
async def test_cancelling_find_consumes_already_failed_job_exception(
    tmp_path,
):
    """取消 find 时也要 await 已失败 job，避免事件循环报告未取回异常。"""
    baseline_query = _baseline_query()
    hidden_query = _hidden_query()
    provider = ControlledProvider()
    provider.failures.add(_query_key(baseline_query))
    provider.delays[_query_key(baseline_query)] = 0.001
    provider.delays[_query_key(hidden_query)] = 1
    service = _service(
        provider,
        StaticGenerator(hidden=[hidden_query]),
        SearchCache(tmp_path / "cache.db"),
    )
    loop = asyncio.get_running_loop()
    previous_handler = loop.get_exception_handler()
    unhandled_contexts: list[dict[str, Any]] = []
    loop.set_exception_handler(lambda _loop, context: unhandled_contexts.append(context))
    find_task: asyncio.Task[Any] | None = None
    try:
        find_task = asyncio.create_task(
            service.find(_request(preference=RiskPreference.EXPLORATORY))
        )
        await provider.failure_raised.wait()
        await asyncio.sleep(0)

        find_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await find_task
        assert provider.active == 0

        del find_task
        find_task = None
        gc.collect()
        await asyncio.sleep(0)

        assert not any(
            context.get("message") == "Task exception was never retrieved"
            or isinstance(context.get("exception"), RuntimeError)
            for context in unhandled_contexts
        )
    finally:
        if find_task is not None and not find_task.done():
            find_task.cancel()
            await asyncio.gather(find_task, return_exceptions=True)
        loop.set_exception_handler(previous_handler)


@pytest.mark.asyncio
@pytest.mark.parametrize("failure_stage", ["self_transfer", "hidden_city"])
async def test_generator_failure_settles_already_created_jobs(
    failure_stage,
    tmp_path,
):
    """后续候选生成失败时，先前创建的搜索任务必须全部取消并等待结束。"""
    provider = ControlledProvider(delay_seconds=1)
    service = _service(
        provider,
        ExplodingGenerator(failure_stage),
        SearchCache(tmp_path / "cache.db"),
    )
    tasks_before = set(asyncio.all_tasks())

    with pytest.raises(RuntimeError, match="generator failure"):
        await service.find(_request())
    await asyncio.sleep(0)
    active_after_failure = provider.active
    leaked = await _cancel_new_tasks(tasks_before)

    assert active_after_failure == 0
    assert leaked == []


@pytest.mark.asyncio
async def test_partial_failure_returns_completed_baseline_and_explicit_coverage(
    option_factory,
    tmp_path,
):
    """单个隐藏城市失败时保留基准结果，并如实标注失败范围。"""
    baseline_query = _baseline_query()
    hidden_query = _hidden_query()
    provider = ControlledProvider(
        {_query_key(baseline_query): [option_factory.official(price="700", duration=120)]}
    )
    provider.failures.add(_query_key(hidden_query))
    service = _service(
        provider,
        StaticGenerator(hidden=[hidden_query]),
        SearchCache(tmp_path / "cache.db"),
    )

    result = await service.find(_request(preference=RiskPreference.EXPLORATORY))

    assert result.baseline is not None
    assert "baseline" in result.coverage.completed
    assert "hidden_city:武汉" in result.coverage.failed
    assert result.options


@pytest.mark.asyncio
async def test_timeout_returns_finished_results_and_marks_unfinished_coverage(
    option_factory,
    tmp_path,
):
    """总预算耗尽时取消未完成搜索，但不丢弃已经完成的基准。"""
    baseline_query = _baseline_query()
    hidden_query = _hidden_query()
    provider = ControlledProvider(
        {
            _query_key(baseline_query): [option_factory.official(price="700", duration=120)],
        }
    )
    provider.delays[_query_key(baseline_query)] = 0.001
    provider.delays[_query_key(hidden_query)] = 0.2
    service = _service(
        provider,
        StaticGenerator(hidden=[hidden_query]),
        SearchCache(tmp_path / "cache.db"),
        timeout_seconds=0.08,
    )

    result = await service.find(_request(preference=RiskPreference.EXPLORATORY))

    assert result.baseline is not None
    assert result.coverage.completed == ["baseline"]
    assert "hidden_city:武汉" in result.coverage.skipped
    assert any("预算" in warning and "部分" in warning for warning in result.warnings)
    assert provider.active == 0


@pytest.mark.asyncio
async def test_all_provider_searches_share_a_four_call_concurrency_limit(
    option_factory,
    tmp_path,
):
    """日期、隐藏城市和枢纽两侧查询共用同一个四并发闸门。"""
    flex_before = _baseline_query(departure_date=QUERY_DATE - timedelta(days=1))
    baseline_query = _baseline_query()
    flex_after = _baseline_query(departure_date=QUERY_DATE + timedelta(days=1))
    hidden = [_hidden_query("武汉"), _hidden_query("南京"), _hidden_query("长沙")]
    provider = ControlledProvider(
        {_query_key(baseline_query): [option_factory.official(price="700", duration=120)]},
        delay_seconds=0.02,
    )
    service = _service(
        provider,
        StaticGenerator(
            dates=[flex_before, baseline_query, flex_after],
            hubs=["上海", "武汉"],
            hidden=hidden,
        ),
        SearchCache(tmp_path / "cache.db"),
    )

    await service.find(_request(preference=RiskPreference.EXPLORATORY))

    assert len(provider.seen) == 12
    assert provider.peak == 4


@pytest.mark.asyncio
async def test_configuration_cannot_raise_provider_concurrency_above_four(
    option_factory,
    tmp_path,
):
    """调用方传入更大值时，所有策略的 Provider 总并发仍不得超过四。"""
    hidden = [
        _hidden_query(destination) for destination in ["武汉", "南京", "长沙", "西安", "成都"]
    ]
    provider = ControlledProvider(
        {_query_key(_baseline_query()): [option_factory.official(price="700", duration=120)]},
        delay_seconds=0.02,
    )
    service = _service(
        provider,
        StaticGenerator(hidden=hidden),
        SearchCache(tmp_path / "cache.db"),
        concurrency=8,
    )

    await service.find(_request(preference=RiskPreference.EXPLORATORY))

    assert provider.peak == 4


@pytest.mark.asyncio
async def test_self_transfer_queries_both_sides_direct_only_and_combines_official_singles(
    option_factory,
    tmp_path,
):
    """自中转只组合两侧 direct_only 查询中的单段官方票。"""
    baseline_query = _baseline_query()
    first_query = FlightSearchQuery(
        origin_city="北京",
        destination_city="上海",
        departure_date=QUERY_DATE,
        direct_only=True,
    )
    second_query = FlightSearchQuery(
        origin_city="上海",
        destination_city="杭州",
        departure_date=QUERY_DATE,
        direct_only=True,
    )
    baseline = option_factory.official(price="700", duration=120)
    first = option_factory("北京", "上海", "08:00", "10:00", "220")
    second = option_factory("上海", "杭州", "13:00", "15:00", "230")
    invalid_multi = first.model_copy(
        update={
            "option_id": "not-a-single-ticket",
            "segments": [*first.segments, *second.segments],
        }
    )
    provider = ControlledProvider(
        {
            _query_key(baseline_query): [baseline],
            _query_key(first_query): [invalid_multi, first],
            _query_key(second_query): [second],
        }
    )
    service = _service(
        provider,
        StaticGenerator(hubs=["上海"]),
        SearchCache(tmp_path / "cache.db"),
    )

    result = await service.find(_request())

    self_transfers = [
        option for option in result.options if option.strategy_type is StrategyType.SELF_TRANSFER
    ]
    assert len(self_transfers) == 1
    assert self_transfers[0].ticket_count == 2
    hub_queries = [
        query
        for query in provider.seen
        if query.origin_city == "上海" or query.destination_city == "上海"
    ]
    assert len(hub_queries) == 3
    assert all(query.direct_only for query in hub_queries)
    assert "self_transfer" in result.coverage.completed


@pytest.mark.asyncio
async def test_failed_hub_waits_for_both_provider_calls_to_settle(
    option_factory,
    tmp_path,
):
    """枢纽一侧失败后也要收束另一侧调用，find 返回时不得遗留后台搜索。"""
    baseline_query = _baseline_query()
    first_query = FlightSearchQuery(
        origin_city="北京",
        destination_city="上海",
        departure_date=QUERY_DATE,
        direct_only=True,
    )
    second_query = FlightSearchQuery(
        origin_city="上海",
        destination_city="杭州",
        departure_date=QUERY_DATE,
        direct_only=True,
    )
    provider = ControlledProvider(
        {
            _query_key(baseline_query): [option_factory.official(price="700", duration=120)],
            _query_key(second_query): [option_factory("上海", "杭州", "13:00", "15:00", "230")],
        }
    )
    provider.failures.add(_query_key(first_query))
    provider.delays[_query_key(first_query)] = 0.001
    provider.delays[_query_key(second_query)] = 0.05
    service = _service(
        provider,
        StaticGenerator(hubs=["上海"]),
        SearchCache(tmp_path / "cache.db"),
    )

    result = await service.find(_request())

    assert provider.active == 0
    assert "self_transfer:上海" in result.coverage.failed
    assert "self_transfer:1_hub_queries" in result.coverage.failed
    assert "self_transfer" not in result.coverage.completed
    assert "self_transfer" not in result.coverage.skipped


@pytest.mark.asyncio
async def test_self_transfer_obeys_max_duration(option_factory, tmp_path):
    """有效的两票组合若超过用户最长时长，也不得进入最终结果。"""
    baseline_query = _baseline_query()
    first_query = FlightSearchQuery(
        origin_city="北京",
        destination_city="上海",
        departure_date=QUERY_DATE,
        direct_only=True,
    )
    second_query = FlightSearchQuery(
        origin_city="上海",
        destination_city="杭州",
        departure_date=QUERY_DATE,
        direct_only=True,
    )
    provider = ControlledProvider(
        {
            _query_key(baseline_query): [option_factory.official(price="700", duration=120)],
            _query_key(first_query): [option_factory("北京", "上海", "08:00", "10:00", "220")],
            _query_key(second_query): [option_factory("上海", "杭州", "13:00", "15:00", "230")],
        }
    )
    service = _service(
        provider,
        StaticGenerator(hubs=["上海"]),
        SearchCache(tmp_path / "cache.db"),
    )

    result = await service.find(_request(max_duration_hours=4))

    assert not any(option.strategy_type is StrategyType.SELF_TRANSFER for option in result.options)


@pytest.mark.asyncio
async def test_missing_baseline_returns_unscored_completed_candidates(
    option_factory,
    tmp_path,
):
    """缺少原始日期官方基准时仍返回已完成候选，但不伪造节省额或排名分。"""
    flex_query = _baseline_query(departure_date=QUERY_DATE + timedelta(days=1))
    flex_option = option_factory.official(price="500", duration=120).model_copy(
        update={
            "option_id": "flex-only",
            "segments": [
                option_factory.official(price="500", duration=120)
                .segments[0]
                .model_copy(
                    update={
                        "departure_at": datetime(2026, 8, 13, 8, tzinfo=UTC),
                        "arrival_at": datetime(2026, 8, 13, 10, tzinfo=UTC),
                    }
                )
            ],
        }
    )
    provider = ControlledProvider({_query_key(flex_query): [flex_option]})
    service = _service(
        provider,
        StaticGenerator(dates=[_baseline_query(), flex_query]),
        SearchCache(tmp_path / "cache.db"),
    )

    result = await service.find(_request())

    assert result.baseline is None
    assert [option.option_id for option in result.options] == ["flex-only"]
    assert result.options[0].strategy_type is StrategyType.DATE_FLEX
    assert result.options[0].baseline_savings_cny is None
    assert result.options[0].score is None
    assert any("基准" in warning for warning in result.warnings)


@pytest.mark.asyncio
async def test_baseline_is_lowest_original_official_and_other_airport_is_classified(
    option_factory,
    tmp_path,
):
    """基准只取原始城市日期最低官方价，其他机场报价另行分类。"""
    baseline = option_factory.official(price="600", duration=120).model_copy(
        update={"option_id": "lowest-official"}
    )
    alternate = option_factory.official(price="700", duration=120)
    alternate_segment = alternate.segments[0].model_copy(update={"origin_airport": "PEK"})
    alternate = alternate.model_copy(
        update={"option_id": "alternate-airport", "segments": [alternate_segment]}
    )
    disguised_cheaper = option_factory.official(price="300", duration=120).model_copy(
        update={"option_id": "not-official", "strategy_type": StrategyType.DATE_FLEX}
    )
    query = _baseline_query()
    provider = ControlledProvider({_query_key(query): [alternate, disguised_cheaper, baseline]})
    service = _service(
        provider,
        StaticGenerator(),
        SearchCache(tmp_path / "cache.db"),
    )

    result = await service.find(_request())

    assert result.baseline is not None
    assert result.baseline.option_id == "lowest-official"
    by_id = {option.option_id: option for option in result.options}
    assert by_id["alternate-airport"].strategy_type is StrategyType.SAME_CITY_AIRPORT
    assert "not-official" not in by_id


@pytest.mark.asyncio
async def test_baseline_excludes_options_over_max_duration(option_factory, tmp_path):
    """超过最长时长的低价官方票不能成为基准或污染后续节省额。"""
    too_long = option_factory.official(price="650", duration=500).model_copy(
        update={"option_id": "cheap-but-too-long"}
    )
    valid = option_factory.official(price="700", duration=120).model_copy(
        update={"option_id": "valid-baseline"}
    )
    provider = ControlledProvider({_query_key(_baseline_query()): [too_long, valid]})
    service = _service(
        provider,
        StaticGenerator(),
        SearchCache(tmp_path / "cache.db"),
    )

    result = await service.find(_request(max_duration_hours=4))

    assert result.baseline is not None
    assert result.baseline.option_id == "valid-baseline"
    assert [option.option_id for option in result.options] == ["valid-baseline"]
    assert result.options[0].baseline_savings_cny == 0


@pytest.mark.asyncio
async def test_options_are_stably_deduplicated_and_limited_to_ten(
    option_factory,
    tmp_path,
):
    """重复报价仅保留一次，稳定排序后的最终结果不超过十条。"""
    baseline = option_factory.official(price="700", duration=120).model_copy(
        update={"option_id": "baseline"}
    )
    options = [baseline, baseline.model_copy()]
    options.extend(
        option_factory.official(price=str(690 - index), duration=120).model_copy(
            update={"option_id": f"option-{index:02d}"}
        )
        for index in range(12)
    )
    provider = ControlledProvider({_query_key(_baseline_query()): options})
    service = _service(
        provider,
        StaticGenerator(),
        SearchCache(tmp_path / "cache.db"),
    )

    first = await service.find(_request())
    second = await service.find(_request())

    assert len(first.options) == 10
    assert len({option.option_id for option in first.options}) == 10
    assert [option.option_id for option in first.options] == [
        option.option_id for option in second.options
    ]


@pytest.mark.asyncio
async def test_deduplication_keeps_distinct_flights_when_option_ids_collide(
    option_factory,
    tmp_path,
):
    """方案标识碰撞时以完整内容区分，不能误删不同航班。"""
    baseline = option_factory.official(price="700", duration=120).model_copy(
        update={"option_id": "baseline"}
    )
    alpha = option_factory.official(price="600", duration=120).model_copy(
        update={"option_id": "collision"}
    )
    bravo_segment = alpha.segments[0].model_copy(update={"flight_number": "DIFFERENT"})
    bravo = alpha.model_copy(update={"segments": [bravo_segment]})
    provider = ControlledProvider({_query_key(_baseline_query()): [baseline, alpha, bravo]})
    service = _service(
        provider,
        StaticGenerator(),
        SearchCache(tmp_path / "cache.db"),
    )

    result = await service.find(_request())

    assert [
        option.segments[0].flight_number
        for option in result.options
        if option.option_id == "collision"
    ] == ["DIFFERENT", "T0800"]


@pytest.mark.asyncio
async def test_semantic_deduplication_ignores_collection_metadata_and_prefers_strategy(
    option_factory,
    tmp_path,
):
    """同一实际方案跨策略和采集元数据变化时，只保留确定性的低风险代表。"""
    baseline_query = _baseline_query()
    flex_query = _baseline_query(departure_date=QUERY_DATE + timedelta(days=1))
    official = option_factory.official(price="600", duration=120).model_copy(
        update={"option_id": "official-representative"}
    )
    metadata_variant = FlightOption.model_validate(
        {
            **official.model_dump(),
            "option_id": "date-copy",
            "purchase_links": ["https://other.example/buy"],
            "source": "other-provider",
            "observed_at": official.observed_at + timedelta(minutes=1),
            "total_price_cny": Decimal("600.0"),
            "segments": [
                segment.model_copy(
                    update={
                        "departure_at": segment.departure_at.astimezone(UTC),
                        "arrival_at": segment.arrival_at.astimezone(UTC),
                    }
                )
                for segment in official.segments
            ],
        }
    )
    responses = {
        _query_key(baseline_query): [official],
        _query_key(flex_query): [metadata_variant],
    }
    first_service = _service(
        ControlledProvider(responses),
        StaticGenerator(dates=[baseline_query, flex_query]),
        SearchCache(tmp_path / "first.db"),
    )
    reverse_service = _service(
        ControlledProvider(responses),
        StaticGenerator(dates=[flex_query, baseline_query]),
        SearchCache(tmp_path / "reverse.db"),
    )

    first = await first_service.find(_request())
    reverse = await reverse_service.find(_request())

    assert [option.option_id for option in first.options] == ["official-representative"]
    assert [option.option_id for option in reverse.options] == ["official-representative"]
    assert first.options[0].strategy_type is StrategyType.OFFICIAL
    assert reverse.options[0].strategy_type is StrategyType.OFFICIAL


@pytest.mark.asyncio
async def test_missing_baseline_sorts_deterministically_before_top_ten(
    option_factory,
    tmp_path,
):
    """无基准时按稳定语义键排序后截取前十，不能依赖 Provider 输入顺序。"""
    flex_query = _baseline_query(departure_date=QUERY_DATE + timedelta(days=1))
    candidates = [
        option_factory.official(
            price=str(600 + index),
            duration=120 + index,
        ).model_copy(update={"option_id": f"candidate-{index:02d}"})
        for index in range(12)
    ]
    dates = [_baseline_query(), flex_query]
    first_service = _service(
        ControlledProvider({_query_key(flex_query): candidates}),
        StaticGenerator(dates=dates),
        SearchCache(tmp_path / "first.db"),
    )
    reverse_service = _service(
        ControlledProvider({_query_key(flex_query): list(reversed(candidates))}),
        StaticGenerator(dates=dates),
        SearchCache(tmp_path / "reverse.db"),
    )

    first = await first_service.find(_request())
    reverse = await reverse_service.find(_request())

    expected_ids = [f"candidate-{index:02d}" for index in range(10)]
    assert first.baseline is None
    assert reverse.baseline is None
    assert [option.option_id for option in first.options] == expected_ids
    assert [option.option_id for option in reverse.options] == expected_ids
    assert all(option.score is None for option in first.options)
    assert all(option.baseline_savings_cny is None for option in first.options)


@pytest.mark.asyncio
async def test_search_writes_request_and_result_json_snapshot(
    option_factory,
    tmp_path,
):
    """完成搜索后缓存只写可重放的请求和结果 JSON 快照。"""
    query = _baseline_query()
    provider = ControlledProvider(
        {_query_key(query): [option_factory.official(price="700", duration=120)]}
    )
    cache = SearchCache(tmp_path / "cache.db")
    service = _service(provider, StaticGenerator(), cache)
    request = _request()

    result = await service.find(request)

    snapshot = await cache.get_raw(result.search_id)
    assert snapshot is not None
    request_payload, result_payload = map(json.loads, snapshot)
    assert request_payload == request.model_dump(mode="json")
    assert result_payload["search_id"] == result.search_id
    assert result_payload["coverage"] == result.coverage.model_dump(mode="json")
    assert set(request_payload) == set(SearchRequest.model_fields)


@pytest.mark.asyncio
async def test_cache_failure_is_reported_without_losing_search_result(
    option_factory,
):
    """普通缓存异常只降低覆盖范围，不能丢弃已经得到的搜索结果。"""
    baseline = option_factory.official(price="700", duration=120)
    provider = ControlledProvider({_query_key(_baseline_query()): [baseline]})
    service = _service(provider, StaticGenerator(), FailingCache())

    result = await service.find(_request())

    assert result.baseline is not None
    assert result.baseline.option_id == baseline.option_id
    assert "cache" in result.coverage.failed
    assert any("缓存" in warning and "失败" in warning for warning in result.warnings)


@pytest.mark.asyncio
async def test_slow_cache_shares_find_deadline_and_degrades_to_result(
    option_factory,
):
    """缓存写入与 Provider 共用总预算，超时后应迅速降级返回实时结果。"""
    baseline = option_factory.official(price="700", duration=120)
    provider = ControlledProvider({_query_key(_baseline_query()): [baseline]})
    cache = SlowCache(delay_seconds=0.2)
    service = _service(
        provider,
        StaticGenerator(),
        cache,
        timeout_seconds=0.03,
    )
    loop = asyncio.get_running_loop()
    started_at = loop.time()

    result = await service.find(_request())

    elapsed = loop.time() - started_at
    assert elapsed < 0.15
    assert result.baseline is not None
    assert result.baseline.option_id == baseline.option_id
    assert "cache" in result.coverage.failed
    assert any("缓存" in warning and "预算" in warning for warning in result.warnings)
    assert cache.active == 0


@pytest.mark.asyncio
async def test_exhausted_deadline_skips_unstarted_strategies_and_cache(
    option_factory,
):
    """同步候选阶段耗尽预算后，不再启动 Provider、后续策略或缓存写入。"""
    provider = ControlledProvider(
        {_query_key(_baseline_query()): [option_factory.official(price="700", duration=120)]}
    )
    generator = SlowDateGenerator(delay_seconds=0.04)
    cache = SlowCache()
    service = _service(
        provider,
        generator,
        cache,
        timeout_seconds=0.02,
    )

    result = await service.find(_request())

    assert provider.seen == []
    assert generator.self_transfer_calls == 0
    assert generator.hidden_calls == 0
    assert "baseline" in result.coverage.skipped
    assert "self_transfer" in result.coverage.skipped
    assert "hidden_city" in result.coverage.skipped
    assert "cache" in result.coverage.failed
    assert cache.active == 0
    assert len(result.warnings) == len(set(result.warnings))
    assert len(result.coverage.completed) == len(set(result.coverage.completed))
    assert len(result.coverage.failed) == len(set(result.coverage.failed))
    assert len(result.coverage.skipped) == len(set(result.coverage.skipped))


@pytest.mark.asyncio
async def test_cancelling_find_during_cache_write_propagates_cancel(
    option_factory,
):
    """缓存阶段的外部取消不能被普通缓存降级分支吞掉。"""
    baseline = option_factory.official(price="700", duration=120)
    provider = ControlledProvider({_query_key(_baseline_query()): [baseline]})
    cache = SlowCache()
    service = _service(provider, StaticGenerator(), cache)
    find_task = asyncio.create_task(service.find(_request()))
    await cache.started.wait()

    find_task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await find_task
    assert cache.active == 0


@pytest.mark.asyncio
async def test_hidden_city_is_risk_processed_and_all_strategies_obey_duration(
    option_factory,
    tmp_path,
):
    """隐藏城市必须补齐高风险提示，普通、自中转和隐藏城市都受时长限制。"""
    baseline_query = _baseline_query()
    hidden_query = _hidden_query()
    baseline = option_factory.official(price="700", duration=120)
    too_long_official = option_factory.official(price="650", duration=500).model_copy(
        update={"option_id": "too-long-official"}
    )
    hidden = option_factory.hidden_city().model_copy(
        update={
            "option_id": "safe-duration-hidden",
            "strategy_type": StrategyType.OFFICIAL,
            "risk_level": RiskLevel.LOW,
            "risk_reasons": [],
            "total_duration_minutes": 180,
        }
    )
    provider = ControlledProvider(
        {
            _query_key(baseline_query): [baseline, too_long_official],
            _query_key(hidden_query): [hidden],
        }
    )
    service = _service(
        provider,
        StaticGenerator(hidden=[hidden_query]),
        SearchCache(tmp_path / "cache.db"),
    )

    result = await service.find(
        _request(
            preference=RiskPreference.EXPLORATORY,
            max_duration_hours=4,
        )
    )

    by_id = {option.option_id: option for option in result.options}
    assert "too-long-official" not in by_id
    assert by_id["safe-duration-hidden"].strategy_type is StrategyType.HIDDEN_CITY
    assert by_id["safe-duration-hidden"].risk_level is RiskLevel.HIGH
    assert by_id["safe-duration-hidden"].checked_baggage_compatible is False
    assert len(by_id["safe-duration-hidden"].risk_reasons) >= 5


@pytest.mark.asyncio
async def test_hidden_city_rejects_empty_or_route_mismatched_provider_results(
    option_factory,
    tmp_path,
):
    """隐藏城市报价必须有航段、匹配票面终点，且真实目的地出现在末段前。"""
    hidden_query = _hidden_query()
    valid = option_factory.hidden_city().model_copy(
        update={
            "option_id": "valid-hidden",
            "strategy_type": StrategyType.OFFICIAL,
        }
    )
    empty = valid.model_copy(update={"option_id": "empty", "segments": []})
    wrong_last_segment = valid.segments[-1].model_copy(
        update={"destination_city": "南京", "destination_airport": "NKG"}
    )
    wrong_last = valid.model_copy(
        update={
            "option_id": "wrong-last",
            "segments": [valid.segments[0], wrong_last_segment],
        }
    )
    true_destination_only_last = option_factory.official(
        price="450",
        duration=120,
    ).model_copy(update={"option_id": "true-destination-only-last"})
    provider = ControlledProvider(
        {
            _query_key(_baseline_query()): [option_factory.official(price="700", duration=120)],
            _query_key(hidden_query): [
                empty,
                wrong_last,
                true_destination_only_last,
                valid,
            ],
        }
    )
    service = _service(
        provider,
        StaticGenerator(hidden=[hidden_query]),
        SearchCache(tmp_path / "cache.db"),
    )

    result = await service.find(_request(preference=RiskPreference.EXPLORATORY))

    hidden_ids = {
        option.option_id
        for option in result.options
        if option.strategy_type is StrategyType.HIDDEN_CITY
    }
    assert hidden_ids == {"valid-hidden"}


@pytest.mark.asyncio
async def test_hidden_city_rejects_three_segment_itineraries(option_factory, tmp_path):
    """真实目的地出现在中间段但超过两段的行程不得视为隐藏城市。"""
    hidden_query = _hidden_query()
    first = option_factory("北京", "杭州", "08:00", "10:00", "420")
    middle = option_factory("杭州", "南京", "11:00", "12:00", "0")
    last = option_factory("南京", "武汉", "13:00", "15:00", "0")
    three_segment = first.model_copy(
        update={
            "option_id": "three-segment",
            "strategy_type": StrategyType.OFFICIAL,
            "segments": [*first.segments, *middle.segments, *last.segments],
            "ticketed_destination": "武汉",
        }
    )
    provider = ControlledProvider(
        {
            _query_key(_baseline_query()): [option_factory.official(price="700", duration=120)],
            _query_key(hidden_query): [three_segment],
        }
    )
    service = _service(
        provider,
        StaticGenerator(hidden=[hidden_query]),
        SearchCache(tmp_path / "cache.db"),
    )

    result = await service.find(_request(preference=RiskPreference.EXPLORATORY))

    assert not any(
        option.strategy_type is StrategyType.HIDDEN_CITY for option in result.options
    )


@pytest.mark.asyncio
async def test_self_transfer_searches_next_day_second_leg(option_factory, tmp_path):
    """自拼第二张票应同时查询原日期与次日。"""
    baseline_query = _baseline_query()
    first_query = FlightSearchQuery(
        origin_city="北京",
        destination_city="上海",
        departure_date=QUERY_DATE,
        direct_only=True,
    )
    second_today = FlightSearchQuery(
        origin_city="上海",
        destination_city="杭州",
        departure_date=QUERY_DATE,
        direct_only=True,
    )
    second_next_day = FlightSearchQuery(
        origin_city="上海",
        destination_city="杭州",
        departure_date=QUERY_DATE + timedelta(days=1),
        direct_only=True,
    )
    baseline = option_factory.official(price="700", duration=120)
    first = option_factory("北京", "上海", "20:00", "22:00", "220")
    next_day = option_factory("上海", "杭州", "06:00", "08:00", "210").model_copy(
        update={
            "segments": [
                option_factory("上海", "杭州", "06:00", "08:00", "210")
                .segments[0]
                .model_copy(
                    update={
                        "departure_at": datetime(2026, 8, 13, 6, tzinfo=CHINA_TIME),
                        "arrival_at": datetime(2026, 8, 13, 8, tzinfo=CHINA_TIME),
                    }
                )
            ],
        }
    )
    provider = ControlledProvider(
        {
            _query_key(baseline_query): [baseline],
            _query_key(first_query): [first],
            _query_key(second_today): [],
            _query_key(second_next_day): [next_day],
        }
    )
    service = _service(
        provider,
        StaticGenerator(hubs=["上海"]),
        SearchCache(tmp_path / "cache.db"),
    )

    result = await service.find(_request())

    assert _query_key(second_today) in {_query_key(q) for q in provider.seen}
    assert _query_key(second_next_day) in {_query_key(q) for q in provider.seen}
    assert any(option.strategy_type is StrategyType.SELF_TRANSFER for option in result.options)


@pytest.mark.asyncio
async def test_find_returns_fresh_cache_hit_without_new_provider_calls(
    option_factory,
    tmp_path,
):
    """相同规范化请求在缓存有效期内应直接返回快照。"""
    query = _baseline_query()
    baseline = option_factory.official(price="700", duration=120)
    provider = ControlledProvider({_query_key(query): [baseline]})
    cache = SearchCache(tmp_path / "cache.db")
    service = _service(provider, StaticGenerator(), cache)
    request = _request()

    first = await service.find(request)
    second = await service.find(request)

    assert first.search_id == second.search_id
    assert len(provider.seen) == 1


@pytest.mark.asyncio
async def test_top_ten_keeps_strategy_diversity(option_factory, tmp_path):
    """Top 10 应保留不同策略/风险组的代表，而非全部被官方低价占满。"""
    baseline = option_factory.official(price="700", duration=120).model_copy(
        update={"option_id": "baseline"}
    )
    officials = [
        baseline.model_copy(
            update={
                "option_id": f"official-{index:02d}",
                "total_price_cny": Decimal(690 - index),
            }
        )
        for index in range(8)
    ]
    first_leg = option_factory("北京", "上海", "08:00", "10:00", "220")
    second_leg = option_factory("上海", "杭州", "13:00", "15:00", "210")
    first_query = FlightSearchQuery(
        origin_city="北京",
        destination_city="上海",
        departure_date=QUERY_DATE,
        direct_only=True,
    )
    second_query = FlightSearchQuery(
        origin_city="上海",
        destination_city="杭州",
        departure_date=QUERY_DATE,
        direct_only=True,
    )
    provider = ControlledProvider(
        {
            _query_key(_baseline_query()): [*officials, baseline],
            _query_key(first_query): [first_leg],
            _query_key(second_query): [second_leg],
        }
    )
    service = _service(
        provider,
        StaticGenerator(hubs=["上海"]),
        SearchCache(tmp_path / "cache.db"),
    )

    result = await service.find(_request())

    strategies = {option.strategy_type for option in result.options}
    assert StrategyType.SELF_TRANSFER in strategies
    assert len(result.options) == 10
