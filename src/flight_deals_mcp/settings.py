from __future__ import annotations

import os
from dataclasses import dataclass

from pydantic import SecretStr


@dataclass(frozen=True, slots=True)
class Settings:
    """集中保存运行配置，避免业务模块直接读取环境变量。"""

    flyai_mcp_url: str
    flyai_api_key: SecretStr
    provider_concurrency: int = 4
    search_timeout_seconds: int = 60
    cache_ttl_seconds: int = 300

    @classmethod
    def from_env(cls) -> Settings:
        """从环境变量构造配置；正式调用必须显式提供 API Key。"""
        api_key = os.getenv("FLYAI_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("FLYAI_API_KEY is required")
        return cls(
            flyai_mcp_url=os.getenv(
                "FLYAI_MCP_URL", "https://flyai.open.fliggy.com/mcp"
            ).strip(),
            flyai_api_key=SecretStr(api_key),
        )
