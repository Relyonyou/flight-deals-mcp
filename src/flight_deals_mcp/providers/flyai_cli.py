from __future__ import annotations

import asyncio
import json
import logging
import shutil

from flight_deals_mcp.domain.models import FlightOption, FlightSearchQuery
from flight_deals_mcp.providers.base import verify_via_search
from flight_deals_mcp.providers.normalizer import normalize_flyai

logger = logging.getLogger(__name__)


class FlyAICliProvider:
    """通过官方 CLI 获取数据；业务代码不依赖 Node.js 实现细节。"""

    def __init__(self, executable: str | None = None) -> None:
        self.executable = (
            executable or shutil.which("flyai") or shutil.which("flyai.cmd")
        )
        self._timeout_seconds = 60
        if not self.executable:
            raise RuntimeError("flyai CLI is not installed")

    async def _run(self, *args: str) -> tuple[int, bytes, bytes]:
        """运行一次官方 CLI，并在超时后终止子进程。"""
        process = await asyncio.create_subprocess_exec(
            self.executable,
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate(),
                timeout=self._timeout_seconds,
            )
        except TimeoutError as exc:
            process.kill()
            await process.communicate()
            raise RuntimeError(
                f"flyai CLI timed out after {self._timeout_seconds} seconds"
            ) from exc
        return process.returncode or 0, stdout, stderr

    async def search(self, query: FlightSearchQuery) -> list[FlightOption]:
        """运行官方 search-flight，并只接受结构完整的成功 JSON。"""
        args = [
            "search-flight",
            "--origin",
            query.origin_city,
            "--destination",
            query.destination_city,
            "--dep-date",
            query.departure_date.isoformat(),
            "--seat-class-name",
            "经济舱",
            "--sort-type",
            "3",
        ]
        if query.direct_only:
            args.extend(["--journey-type", "1"])
        if query.transfer_city:
            args.extend(
                ["--journey-type", "2", "--transfer-city", query.transfer_city]
            )

        returncode, stdout, stderr = await self._run(*args)
        try:
            output = stdout.decode("utf-8").strip()
        except UnicodeDecodeError as exc:
            detail = stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"flyai CLI failed: {detail}") from exc
        try:
            payload = json.loads(output)
        except json.JSONDecodeError as output_error:
            # 某些 CLI 版本会在 JSON 前打印诊断；单行 JSON 仍可从末行恢复。
            try:
                payload = json.loads(output.splitlines()[-1])
            except (IndexError, json.JSONDecodeError):
                detail = stderr.decode("utf-8", errors="replace").strip()
                raise RuntimeError(f"flyai CLI failed: {detail}") from output_error

        if not isinstance(payload, dict):
            return normalize_flyai(payload, query)

        detail = stderr.decode("utf-8", errors="replace").strip()
        if payload.get("status") != 0:
            raise RuntimeError(
                f"flyai CLI returned {returncode}: {payload.get('message')} {detail}"
            )

        # Windows 中 CLI 可能已输出业务成功 JSON，却在 Node 关闭时断言并返回非零；
        # 此时保留进程诊断日志，但业务结果仍按成功载荷交给统一 normalizer。
        if returncode:
            logger.warning(
                "flyai CLI returned %s after successful JSON: %s",
                returncode,
                detail,
            )
        return normalize_flyai(payload, query)

    async def verify(self, option: FlightOption) -> FlightOption | None:
        """通过重新搜索核验报价。"""
        return await verify_via_search(self.search, option)

    async def health_check(self) -> bool:
        """确认官方 CLI 已被显式提供或能从 PATH 找到。"""
        return bool(self.executable)
