"""搜索快照 SQLite 缓存的行为测试。"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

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
    """写入后可读回原始请求和结果 JSON。"""
    cache = SearchCache(tmp_path / "cache.db")
    await cache.initialize()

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
