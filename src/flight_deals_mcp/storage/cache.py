"""基于 SQLite 的短时搜索快照缓存。"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import aiosqlite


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
                        created_at_epoch REAL NOT NULL
                    )
                    """
                )
            except BaseException:
                await db.rollback()
                raise
            else:
                await db.commit()
                self._initialized = True

    async def put_raw(
        self,
        search_id: str,
        request_json: str,
        result_json: str,
        *,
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
                    INSERT INTO searches (search_id, request_json, result_json, created_at_epoch)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(search_id) DO UPDATE SET
                        request_json = excluded.request_json,
                        result_json = excluded.result_json,
                        created_at_epoch = excluded.created_at_epoch
                    """,
                    (search_id, request_json, result_json, created_at_epoch),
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
