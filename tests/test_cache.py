"""搜索快照 SQLite 缓存的行为测试。"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import aiosqlite
import pytest

from flight_deals_mcp.storage.cache import SearchCache


@pytest.mark.asyncio
async def test_initialize_can_run_repeatedly(tmp_path):
    """初始化可安全重复执行。"""
    cache = SearchCache(tmp_path / "cache.db")

    await cache.initialize()
    await cache.initialize()

    await cache.put_raw("search-1", '{"origin":"PEK"}', '{"items":[]}')
    assert await cache.get_raw("search-1") == ('{"origin":"PEK"}', '{"items":[]}')


@pytest.mark.asyncio
async def test_put_and_get_raw_snapshot(tmp_path):
    """首次写入会初始化数据库，并可读回原始请求和结果 JSON。"""
    cache = SearchCache(tmp_path / "cache.db")

    await cache.put_raw("search-1", '{"origin":"PEK"}', '{"items":[1]}')

    assert await cache.get_raw("search-1") == ('{"origin":"PEK"}', '{"items":[1]}')


@pytest.mark.asyncio
async def test_cache_keeps_snapshot_at_ttl_boundary(tmp_path, monkeypatch):
    """恰好处于 TTL 边界的快照仍可读取。"""
    from flight_deals_mcp.storage import cache as cache_module

    now = datetime(2026, 7, 24, 12, 0, tzinfo=UTC)

    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            assert tz is UTC
            return now

    monkeypatch.setattr(cache_module, "datetime", FrozenDatetime)
    cache = SearchCache(tmp_path / "cache.db", ttl_seconds=300)
    await cache.initialize()
    await cache.put_raw("search-1", "{}", "{}", created_at=now - timedelta(seconds=300))

    assert await cache.get_raw("search-1") == ("{}", "{}")


@pytest.mark.asyncio
async def test_cache_hides_expired_search_unless_allowed(tmp_path, monkeypatch):
    """普通读取隐藏过期快照，核验读取可取得它。"""
    from flight_deals_mcp.storage import cache as cache_module

    now = datetime(2026, 7, 24, 12, 0, tzinfo=UTC)

    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            assert tz is UTC
            return now

    monkeypatch.setattr(cache_module, "datetime", FrozenDatetime)
    cache = SearchCache(tmp_path / "cache.db", ttl_seconds=300)
    await cache.initialize()
    await cache.put_raw("search-1", "{}", "{}", created_at=now - timedelta(seconds=301))

    assert await cache.get_raw("search-1") is None
    assert await cache.get_raw("search-1", allow_expired=True) == ("{}", "{}")


@pytest.mark.asyncio
async def test_put_replaces_existing_search_id(tmp_path):
    """相同 search_id 的新快照覆盖旧快照。"""
    cache = SearchCache(tmp_path / "cache.db")
    await cache.initialize()
    await cache.put_raw("search-1", '{"version":1}', '{"items":[1]}')
    await cache.put_raw("search-1", '{"version":2}', '{"items":[2]}')

    assert await cache.get_raw("search-1") == ('{"version":2}', '{"items":[2]}')


@pytest.mark.asyncio
async def test_get_raw_returns_none_for_missing_search(tmp_path):
    """不存在的 search_id 返回空值。"""
    cache = SearchCache(tmp_path / "cache.db")
    await cache.initialize()

    assert await cache.get_raw("missing") is None


@pytest.mark.asyncio
async def test_snapshot_survives_cache_reopen(tmp_path):
    """关闭并重开缓存后快照仍可读取。"""
    path = tmp_path / "cache.db"
    cache = SearchCache(path)
    await cache.initialize()
    await cache.put_raw("search-1", '{"origin":"PEK"}', '{"items":[]}')

    reopened_cache = SearchCache(path)
    await reopened_cache.initialize()

    assert await reopened_cache.get_raw("search-1") == ('{"origin":"PEK"}', '{"items":[]}')


@pytest.mark.asyncio
async def test_concurrent_writes_complete_without_database_locked(tmp_path):
    """多个写入并发发生时，缓存不会向调用方暴露锁定错误。"""
    cache = SearchCache(tmp_path / "cache.db")
    await asyncio.gather(*(cache.initialize() for _ in range(4)))

    await asyncio.gather(
        *(
            cache.put_raw(f"search-{index}", '{"origin":"PEK"}', f'{{"items":[{index}]}}')
            for index in range(16)
        )
    )

    assert await cache.get_raw("search-15") == ('{"origin":"PEK"}', '{"items":[15]}')


@pytest.mark.asyncio
async def test_concurrent_initialize_and_first_put_do_not_race_table_creation(tmp_path, monkeypatch):
    """同一新实例初始化与首次写入并发时，写入会等待表初始化完成。"""
    cache = SearchCache(tmp_path / "cache.db")
    original_initialize = cache.initialize
    initialize_entered = asyncio.Event()
    release_initialize = asyncio.Event()

    async def delayed_initialize():
        initialize_entered.set()
        await release_initialize.wait()
        await original_initialize()

    monkeypatch.setattr(cache, "initialize", delayed_initialize)
    initialize_task = asyncio.create_task(cache.initialize())
    await initialize_entered.wait()
    put_task = asyncio.create_task(cache.put_raw("search-1", "{}", "{}"))
    await asyncio.sleep(0)
    release_initialize.set()

    await asyncio.gather(initialize_task, put_task)

    assert await cache.get_raw("search-1") == ("{}", "{}")


@pytest.mark.asyncio
async def test_two_cache_instances_write_same_database_without_locked_error(tmp_path):
    """两个独立缓存实例并发写同一数据库时，结果可读且不暴露锁错误。"""
    path = tmp_path / "cache.db"
    first_cache = SearchCache(path)
    second_cache = SearchCache(path)

    await asyncio.gather(
        first_cache.put_raw("first", '{"source":1}', '{"items":[1]}'),
        second_cache.put_raw("second", '{"source":2}', '{"items":[2]}'),
        first_cache.put_raw("shared", '{"source":"first"}', '{"items":[1]}'),
        second_cache.put_raw("shared", '{"source":"second"}', '{"items":[2]}'),
    )

    assert await first_cache.get_raw("first") == ('{"source":1}', '{"items":[1]}')
    assert await second_cache.get_raw("second") == ('{"source":2}', '{"items":[2]}')
    assert await first_cache.get_raw("shared") in {
        ('{"source":"first"}', '{"items":[1]}'),
        ('{"source":"second"}', '{"items":[2]}'),
    }


@pytest.mark.asyncio
async def test_put_rejects_naive_created_at(tmp_path):
    """拒绝未带时区的创建时间，避免本地时区歧义。"""
    cache = SearchCache(tmp_path / "cache.db")
    naive_time = datetime(2026, 7, 24, 12, 0, tzinfo=UTC).replace(tzinfo=None)

    with pytest.raises(ValueError, match="带时区"):
        await cache.put_raw("search-1", "{}", "{}", created_at=naive_time)


@pytest.mark.asyncio
async def test_put_and_get_preserve_invalid_json_verbatim(tmp_path):
    """缓存不解析 JSON，任意原文均按原样往返。"""
    cache = SearchCache(tmp_path / "cache.db")
    request_json = "{not valid json"
    result_json = "not-json\nwith trailing data"

    await cache.put_raw("search-1", request_json, result_json)

    assert await cache.get_raw("search-1") == (request_json, result_json)


@pytest.mark.asyncio
async def test_get_fresh_by_request_key_returns_only_unexpired_result(tmp_path, monkeypatch):
    from flight_deals_mcp.storage import cache as cache_module

    now = datetime(2026, 7, 24, 12, 0, tzinfo=UTC)

    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            assert tz is UTC
            return now

    monkeypatch.setattr(cache_module, "datetime", FrozenDatetime)
    cache = SearchCache(tmp_path / "cache.db", ttl_seconds=300)
    request_key = '{"departure_date":"2026-08-12","origin_city":"北京"}'
    await cache.put_raw(
        "search-1",
        "{}",
        '{"items":[1]}',
        request_key=request_key,
        created_at=now - timedelta(seconds=100),
    )
    await cache.put_raw(
        "search-2",
        "{}",
        '{"items":[2]}',
        request_key=request_key,
        created_at=now - timedelta(seconds=400),
    )

    assert await cache.get_fresh_by_request_key(request_key) == '{"items":[1]}'
    assert await cache.get_fresh_by_request_key("missing") is None


@pytest.mark.asyncio
async def test_corrupt_sqlite_file_raises_database_error(tmp_path):
    """损坏的 SQLite 文件错误向上传递，不能被缓存悄悄吞掉。"""
    path = tmp_path / "cache.db"
    path.write_bytes(b"this is not a SQLite database")
    cache = SearchCache(path)

    with pytest.raises(aiosqlite.DatabaseError):
        await cache.initialize()
