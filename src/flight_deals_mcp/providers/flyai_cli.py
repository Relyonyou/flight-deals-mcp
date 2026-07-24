from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import sys
from pathlib import Path

from flight_deals_mcp.domain.models import FlightOption, FlightSearchQuery
from flight_deals_mcp.providers.base import verify_via_search
from flight_deals_mcp.providers.normalizer import normalize_flyai

logger = logging.getLogger(__name__)


def _trusted_windows_command_processor() -> str:
    """只返回 SystemRoot 下的 cmd.exe，忽略可被环境覆盖的任意 COMSPEC。"""
    system_root = os.environ.get("SystemRoot")
    if not system_root:
        raise RuntimeError(
            "cannot launch flyai batch shim: SystemRoot is not set"
        )

    command_processor = Path(system_root) / "System32" / "cmd.exe"
    if not command_processor.is_absolute() or not command_processor.is_file():
        raise RuntimeError(
            "cannot launch flyai batch shim: trusted SystemRoot cmd.exe not found"
        )

    trusted_path = str(command_processor)
    comspec = os.environ.get("COMSPEC")
    if comspec and os.path.normcase(os.path.realpath(comspec)) != os.path.normcase(
        os.path.realpath(trusted_path)
    ):
        logger.warning("ignoring untrusted COMSPEC outside SystemRoot: %s", comspec)
    return trusted_path


def _quote_windows_batch_argument(value: str) -> str:
    """为 cmd.exe 的 batch 调用引用单个参数，并拒绝会触发再次解析的字符。"""
    if any(character in value for character in ('"', "%", "\r", "\n", "\0")):
        raise ValueError(
            "flyai CLI argument cannot be safely quoted for a Windows batch shim"
        )
    return f'"{value}"'


def _subprocess_command(
    executable: str,
    args: tuple[str, ...],
) -> tuple[tuple[str, ...], dict[str, str] | None]:
    """Windows batch shim 经显式 cmd.exe 启动，其余平台和可执行文件保持直启。"""
    if sys.platform != "win32" or Path(executable).suffix.lower() not in {
        ".bat",
        ".cmd",
    }:
        return (executable, *args), None

    environment = os.environ.copy()
    placeholders = []
    for index, value in enumerate((executable, *args)):
        variable = f"_FLIGHT_DEALS_MCP_FLYAI_ARG_{index}"
        environment[variable] = _quote_windows_batch_argument(value)
        placeholders.append(f"%{variable}%")
    return (
        (
            _trusted_windows_command_processor(),
            "/d",
            "/s",
            "/v:off",
            "/c",
            " ".join(placeholders),
        ),
        environment,
    )


def _extract_business_payload(output: str) -> dict:
    """扫描 stdout 任意位置，并提取唯一一致的业务 JSON 对象。"""
    decoder = json.JSONDecoder()
    candidates: list[dict] = []
    index = 0
    while index < len(output):
        object_start = output.find("{", index)
        if object_start < 0:
            break
        try:
            decoded, end = decoder.raw_decode(output, object_start)
        except json.JSONDecodeError:
            index = object_start + 1
            continue
        index = max(end, object_start + 1)
        if isinstance(decoded, dict) and "status" in decoded:
            candidates.append(decoded)

    if not candidates:
        raise ValueError("flyai CLI returned no JSON payload")
    payload = candidates[0]
    if any(candidate != payload for candidate in candidates[1:]):
        raise RuntimeError("flyai CLI returned conflicting JSON payloads")
    return payload


class FlyAICliProvider:
    """通过官方 CLI 获取数据；业务代码不依赖 Node.js 实现细节。"""

    def __init__(self, executable: str | None = None) -> None:
        self.executable = (
            executable or shutil.which("flyai") or shutil.which("flyai.cmd")
        )
        self._timeout_seconds = 60
        self._cleanup_timeout_seconds = 5
        if not self.executable:
            raise RuntimeError("flyai CLI is not installed")

    async def _terminate_process_tree(
        self,
        process: asyncio.subprocess.Process,
    ) -> None:
        """按平台终止 CLI；Windows 必须覆盖 cmd 启动的整个进程树。"""
        if sys.platform != "win32":
            process.kill()
            return

        taskkill = await asyncio.create_subprocess_exec(
            "taskkill",
            "/PID",
            str(process.pid),
            "/T",
            "/F",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, taskkill_stderr = await asyncio.wait_for(
                taskkill.communicate(),
                timeout=self._cleanup_timeout_seconds,
            )
        except TimeoutError:
            taskkill.kill()
            try:
                await asyncio.wait_for(
                    taskkill.communicate(),
                    timeout=self._cleanup_timeout_seconds,
                )
            except TimeoutError:
                logger.warning("taskkill did not exit after forced termination")
            taskkill_stderr = b"taskkill timed out"

        if taskkill.returncode:
            detail = taskkill_stderr.decode("utf-8", errors="replace").strip()
            logger.warning(
                "taskkill failed for PID %s: %s",
                process.pid,
                detail,
            )
            try:
                process.kill()
            except ProcessLookupError:
                pass

    async def _run(self, *args: str) -> tuple[int, bytes, bytes]:
        """运行一次官方 CLI，并在超时后终止子进程。"""
        command, environment = _subprocess_command(str(self.executable), args)
        process = await asyncio.create_subprocess_exec(
            *command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=environment,
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate(),
                timeout=self._timeout_seconds,
            )
        except TimeoutError as exc:
            await self._terminate_process_tree(process)
            try:
                await asyncio.wait_for(
                    process.communicate(),
                    timeout=self._cleanup_timeout_seconds,
                )
            except TimeoutError:
                logger.warning("flyai CLI process did not exit after termination")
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
            payload = _extract_business_payload(output)
        except ValueError as exc:
            detail = stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"flyai CLI failed: {detail}") from exc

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
        executable = str(self.executable)
        path = Path(executable)
        if path.is_absolute() or path.parent != Path():
            if not path.is_file():
                return False
            if sys.platform == "win32":
                return path.suffix.lower() in {".bat", ".cmd", ".com", ".exe"}
            return os.access(path, os.X_OK)
        return shutil.which(executable) is not None
