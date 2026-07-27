from __future__ import annotations

import asyncio
import ctypes
import json
import logging
import os
import re
import shutil
import sys
from ctypes import wintypes
from pathlib import Path

from flight_deals_mcp.domain.models import FlightOption, FlightSearchQuery
from flight_deals_mcp.providers.base import verify_via_search
from flight_deals_mcp.providers.normalizer import normalize_flyai

logger = logging.getLogger(__name__)


def _windows_system_directory() -> Path:
    """通过 Win32 API 获取真实系统目录，不信任可变环境变量。"""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    get_system_directory = kernel32.GetSystemDirectoryW
    get_system_directory.argtypes = [wintypes.LPWSTR, wintypes.UINT]
    get_system_directory.restype = wintypes.UINT

    size = 260
    while True:
        buffer = ctypes.create_unicode_buffer(size)
        length = get_system_directory(buffer, size)
        if length == 0:
            error_code = ctypes.get_last_error()
            raise ctypes.WinError(error_code)
        if length < size:
            return Path(buffer.value)
        size = length + 1


def _trusted_windows_command_processor() -> str:
    """只返回 Win32 API 定位的 cmd.exe，环境变量仅用于诊断。"""
    command_processor = _windows_system_directory() / "cmd.exe"
    trusted_path = str(command_processor)
    comspec = os.environ.get("COMSPEC")
    if comspec and os.path.normcase(os.path.realpath(comspec)) != os.path.normcase(
        os.path.realpath(trusted_path)
    ):
        logger.warning("ignoring COMSPEC that differs from system cmd.exe: %s", comspec)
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


def _redact_cli_diagnostic(text: str) -> str:
    """脱敏 CLI 诊断文本中的 token、Bearer 与常见密钥片段。"""
    redacted = text
    patterns = (
        (r"(?i)(bearer\s+)\S+", r"\1[REDACTED]"),
        (r"(?i)(api[_-]?key\s*[=:]\s*)\S+", r"\1[REDACTED]"),
        (r"(?i)(FLYAI_API_KEY\s*[=:]\s*)\S+", r"\1[REDACTED]"),
        (r"(?i)(authorization\s*[=:]\s*)\S+", r"\1[REDACTED]"),
        (r"(?i)(token\s*[=:]\s*)\S+", r"\1[REDACTED]"),
    )
    for pattern, replacement in patterns:
        redacted = re.sub(pattern, replacement, redacted)
    return redacted


def _decode_cli_stderr(stderr: bytes) -> str:
    """解码并脱敏 CLI stderr，避免把凭据写入日志或用户错误。"""
    return _redact_cli_diagnostic(stderr.decode("utf-8", errors="replace").strip())


_TRANSIENT_ERRORS = (
    TimeoutError,
    ConnectionError,
    OSError,
)


def _is_transient_error(exc: BaseException) -> bool:
    """判断是否为可最多重试一次的瞬时网络错误。"""
    if isinstance(exc, _TRANSIENT_ERRORS):
        return True
    try:
        import httpx
    except ImportError:
        return False
    return isinstance(
        exc,
        (
            httpx.TransportError,
            httpx.ConnectError,
            httpx.ReadTimeout,
        ),
    )


async def _retry_once(awaitable_factory):
    """对瞬时错误最多重试一次，业务/配置错误不重试。"""
    try:
        return await awaitable_factory()
    except BaseException as exc:
        if not _is_transient_error(exc):
            raise
        return await awaitable_factory()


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
            try:
                process.kill()
            except ProcessLookupError:
                pass
            return

        try:
            taskkill = await asyncio.create_subprocess_exec(
                str(_windows_system_directory() / "taskkill.exe"),
                "/PID",
                str(process.pid),
                "/T",
                "/F",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as exc:
            logger.warning(
                "failed to start taskkill for PID %s: %s",
                process.pid,
                exc,
            )
            self._kill_parent_process(process)
            return

        taskkill_stderr = b""
        taskkill_timed_out = False
        try:
            _, taskkill_stderr = await asyncio.wait_for(
                taskkill.communicate(),
                timeout=self._cleanup_timeout_seconds,
            )
        except TimeoutError:
            taskkill_timed_out = True
            try:
                taskkill.kill()
            except OSError as exc:
                logger.warning("failed to kill hung taskkill: %s", exc)
            try:
                await asyncio.wait_for(
                    taskkill.communicate(),
                    timeout=self._cleanup_timeout_seconds,
                )
            except TimeoutError:
                logger.warning("taskkill did not exit after forced termination")
            except OSError as exc:
                logger.warning("failed while waiting for taskkill cleanup: %s", exc)
            taskkill_stderr = b"taskkill timed out"
        except OSError as exc:
            logger.warning(
                "taskkill communication failed for PID %s: %s",
                process.pid,
                exc,
            )
            self._kill_parent_process(process)
            return

        if taskkill_timed_out or taskkill.returncode != 0:
            detail = taskkill_stderr.decode("utf-8", errors="replace").strip()
            logger.warning(
                "taskkill failed for PID %s: %s",
                process.pid,
                detail,
            )
            self._kill_parent_process(process)

    @staticmethod
    def _kill_parent_process(process: asyncio.subprocess.Process) -> None:
        """taskkill 不可靠时尽力终止父进程，并避免覆盖原始超时异常。"""
        try:
            process.kill()
        except ProcessLookupError:
            pass
        except OSError as exc:
            logger.warning("failed to kill flyai CLI parent process: %s", exc)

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
        except asyncio.CancelledError:
            await self._terminate_process_tree(process)
            try:
                await asyncio.wait_for(
                    process.communicate(),
                    timeout=self._cleanup_timeout_seconds,
                )
            except TimeoutError:
                logger.warning("flyai CLI process did not exit after cancellation cleanup")
            raise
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

        async def _execute() -> list[FlightOption]:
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
            detail = _decode_cli_stderr(stderr)
            try:
                output = stdout.decode("utf-8").strip()
            except UnicodeDecodeError as exc:
                raise RuntimeError(f"flyai CLI failed: {detail}") from exc
            try:
                payload = _extract_business_payload(output)
            except ValueError as exc:
                raise RuntimeError(f"flyai CLI failed: {detail}") from exc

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

        return await _retry_once(_execute)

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
