"""基于 SQLite 的短时搜索快照缓存。"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import aiosqlite

from flight_deals_mcp.domain.models import SearchRequest


class SearchCache:
    """保存搜索快照；普通读取隐藏过期结果，核验可读取旧快照作比较。"""

    def __init__(self, path: Path, ttl_seconds: int = 300) -> None:
        """使用给定 SQLite 文件创建缓存，默认有效期为 300 秒。"""
        self.path = Path(path)
        self.ttl = timedelta(seconds=ttl_seconds)
        self._initialized = False
        self._init_lock = asyncio.Lock()
        self._write_lock = asyncio.Lock()

    async def initialize(self) -> None:
        """创建可重复初始化的搜索快照表。"""
        if self._initialized:
            return

        self.path.parent.mkdir(parents=True, exist_ok=True)
        async with self._init_lock, aiosqlite.connect(self.path, timeout=5.0) as db:
            if self._initialized:
                return
            await self._configure_connection(db)
            await db.execute("BEGIN IMMEDIATE")
            try:
                await db.execute(
                    """
                    CREATE TABLE IF NOT EXISTS searches (
                        search_id TEXT PRIMARY KEY,
                        request_json TEXT NOT NULL,
                        result_json TEXT NOT NULL,
                        created_at_epoch REAL NOT NULL,
                        request_key TEXT
                    )
                    """
                )
                await self._ensure_request_key_column(db)
            except BaseException:
                await db.rollback()
                raise
            else:
                await db.commit()
                self._initialized = True

    @staticmethod
    def normalize_request_key(request: SearchRequest) -> str:
        """生成包含全部过滤条件的规范化请求键。"""
        return json.dumps(
            request.model_dump(mode="json"),
            ensure_ascii=False,
            sort_keys=True,
        )

    @staticmethod
    async def _ensure_request_key_column(db: aiosqlite.Connection) -> None:
        """为旧数据库补加 request_key 列。"""
        cursor = await db.execute("PRAGMA table_info(searches)")
        rows = await cursor.fetchall()
        await cursor.close()
        columns = {row[1] for row in rows}
        if "request_key" not in columns:
            await db.execute("ALTER TABLE searches ADD COLUMN request_key TEXT")

    async def put_raw(
        self,
        search_id: str,
        request_json: str,
        result_json: str,
        *,
        request_key: str | None = None,
        created_at: datetime | None = None,
    ) -> None:
        """原样保存请求和结果 JSON，并覆盖同一 search_id 的旧快照。"""
        created_at_epoch = self._to_utc_epoch(created_at or datetime.now(UTC))
        await self.initialize()
        async with self._write_lock, aiosqlite.connect(self.path, timeout=5.0) as db:
            await self._configure_connection(db)
            await db.execute("BEGIN IMMEDIATE")
            try:
                await db.execute(
                    """
                    INSERT INTO searches (
                        search_id,
                        request_json,
                        result_json,
                        created_at_epoch,
                        request_key
                    )
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(search_id) DO UPDATE SET
                        request_json = excluded.request_json,
                        result_json = excluded.result_json,
                        created_at_epoch = excluded.created_at_epoch,
                        request_key = excluded.request_key
                    """,
                    (search_id, request_json, result_json, created_at_epoch, request_key),
                )
            except BaseException:
                await db.rollback()
                raise
            else:
                await db.commit()

    async def get_raw(
        self,
        search_id: str,
        *,
        allow_expired: bool = False,
    ) -> tuple[str, str] | None:
        """取得请求与结果 JSON；除非允许，否则不返回已过期快照。"""
        await self.initialize()
        async with aiosqlite.connect(self.path, timeout=5.0) as db:
            await self._configure_connection(db)
            cursor = await db.execute(
                """
                SELECT request_json, result_json, created_at_epoch
                FROM searches
                WHERE search_id = ?
                """,
                (search_id,),
            )
            row = await cursor.fetchone()
            await cursor.close()

        if row is None:
            return None

        is_expired = datetime.now(UTC).timestamp() - row[2] > self.ttl.total_seconds()
        # 核验阶段需要取得旧快照作比对，但实时价格仍应由 Provider 重新查询。
        if is_expired and not allow_expired:
            return None
        return row[0], row[1]

    async def get_fresh_by_request_key(self, request_key: str) -> str | None:
        """按规范化请求键读取未过期结果 JSON。"""
        await self.initialize()
        async with aiosqlite.connect(self.path, timeout=5.0) as db:
            await self._configure_connection(db)
            cursor = await db.execute(
                """
                SELECT result_json, created_at_epoch
                FROM searches
                WHERE request_key = ?
                ORDER BY created_at_epoch DESC
                LIMIT 1
                """,
                (request_key,),
            )
            row = await cursor.fetchone()
            await cursor.close()

        if row is None:
            return None

        is_expired = datetime.now(UTC).timestamp() - row[1] > self.ttl.total_seconds()
        if is_expired:
            return None
        return row[0]

    @staticmethod
    async def _configure_connection(db: aiosqlite.Connection) -> None:
        """设置 SQLite 的忙等待时间，降低短暂写锁导致调用失败的概率。"""
        await db.execute("PRAGMA busy_timeout = 5000")

    @staticmethod
    def _to_utc_epoch(value: datetime) -> float:
        """将带时区的时间转换为 UTC epoch，拒绝含糊的本地时间。"""
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("created_at 必须是带时区的时间")
        return value.astimezone(UTC).timestamp()
