from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Literal

from pydantic import SecretStr

ProviderMode = Literal["official_cli", "direct_mcp"]
ALLOWED_PROVIDER_MODES = {"official_cli", "direct_mcp"}


@dataclass(frozen=True, slots=True)
class Settings:
    """集中保存运行配置，避免业务模块直接读取环境变量。"""

    flyai_mcp_url: str
    flyai_api_key: SecretStr | None
    provider_mode: ProviderMode = "official_cli"
    provider_concurrency: int = 4
    search_timeout_seconds: int = 60
    cache_ttl_seconds: int = 300

    @classmethod
    def from_env(cls) -> Settings:
        """从环境变量构造配置；只有标准 MCP 直连要求正式 API Key。"""
        provider_mode = os.getenv("FLIGHT_PROVIDER_MODE", "official_cli").strip()
        if provider_mode not in ALLOWED_PROVIDER_MODES:
            raise RuntimeError(
                "FLIGHT_PROVIDER_MODE must be direct_mcp or official_cli"
            )

        api_key = os.getenv("FLYAI_API_KEY", "").strip()
        if provider_mode == "direct_mcp" and not api_key:
            raise RuntimeError("FLYAI_API_KEY is required")

        return cls(
            flyai_mcp_url=os.getenv(
                "FLYAI_MCP_URL", "https://flyai.open.fliggy.com/mcp"
            ).strip(),
            flyai_api_key=SecretStr(api_key) if api_key else None,
            provider_mode=provider_mode,
        )
