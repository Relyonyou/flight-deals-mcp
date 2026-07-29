# Codex 调用 `flight-deals` 超时排查手册

面向：在 Codex 里调用 `find_flight_options` 后看到「官方数据源在 60 秒预算内超时 / 未获得航班结果」时使用。  
目标：区分 **上游真慢/真挂**、**本机 CLI 可用但 Codex MCP 环境坏了**、**沙箱挡网** 三类原因，并给出可执行修复。

下文用 `<项目目录>`、`<uv目录>`、`<Node安装目录>`、`<npm全局目录>`、`<用户目录>` 表示本机路径。

---

## 0. 先读结论（2026-07-28 已验证）

| 环境 | 同参：北京→广州 / 2026-08-05 / `date_flex_days=0` / 不托运 / 最长 12h / `balanced` |
|------|----------------------------------------------------------------------------------|
| PowerShell 直接跑 `flyai.cmd search-flight` | **约 1.2s 成功**，有报价 |
| 本机 `SearchService.find`（官方 CLI 模式） | **约 3.6s 成功**，baseline 有价，有候选 |
| Codex 内 `find_flight_options` | **曾复现：卡满约 60s 后报超时无结果** |

因此：

1. **不是「没有航班」**；同一天同线本机可有票。
2. 文案里的「60 秒」主要来自 **MCP Server 内部总预算** `search_timeout_seconds=60`（见 `src/flight_deals_mcp/settings.py`），**不是**「全网无航班」的结论。
3. Codex 侧 `tool_timeout_sec=90/120` 只能避免客户端先掐断；**救不了** Server 在 60s 内拿不到任何成功的 `flyai` 结果。
4. 高概率是：**Codex 拉起的 MCP 子进程环境不完整，或 Windows 沙箱导致 `flyai` 出网挂起**，直到 CLI/搜索预算耗尽。

---

## 1. 现象如何解读

### 1.1 典型用户可见文案

- `官方数据源在 60 秒预算内超时，并非确认无航班`
- `搜索未获得航班结果`
- `目前没有候选方案可进一步核验`
- 可能带 `search_id`（有 ID 只说明 MCP 跑完并返回了空/失败结构，不代表上游无票）

### 1.2 两层超时（不要混）

| 层级 | 默认/建议 | 含义 |
|------|-----------|------|
| A. Codex 客户端 `tool_timeout_sec` | 建议 ≥ 90，常配 120 | 客户端等多久等 MCP 工具返回 |
| B. Server `search_timeout_seconds` | **固定 60** | 一次 `find_flight_options` 的总搜索预算 |
| C. `FlyAICliProvider` 单次 CLI | **60s/次** | 单次 `flyai search-flight` 子进程等待上限 |

只要 **B 内没有任何 baseline 成功**，就会表现为「超时且无候选」。  
`date_flex_days=1` 会放大查询量，更容易打满 B；**但 `date_flex_days=0` 仍超时，说明问题不在「查询太重」，而在 baseline 这条官方查询本身在 Codex 里跑不通。**

---

## 2. 建议按序执行的排查步骤

> 在 PowerShell 中执行；先设 PATH，避免找不到 `node` / `flyai`。

### 步骤 A — 确认官方 CLI 本机可达（应 < 5s）

```powershell
$env:Path = '<uv目录>;<Node安装目录>;<npm全局目录>;C:\Windows\System32;C:\Windows;' + $env:Path
where.exe node
where.exe flyai.cmd
$sw = [Diagnostics.Stopwatch]::StartNew()
flyai.cmd search-flight --origin 北京 --destination 广州 --dep-date 2026-08-05 --seat-class-name 经济舱 --sort-type 3
"elapsed_sec=$([math]::Round($sw.Elapsed.TotalSeconds,1))"
```

**期望：** stdout 出现 `"status":0` 的 JSON，`elapsed_sec` 通常 < 5。  
**若此处失败/超时：** 先修 Key / 网络 / `flyai` 安装，与 Codex 无关。

Key 应已由官方 CLI 本地配置（例如 `<用户目录>\.flyai\`），**不要**写进 Codex `config.toml`。

### 步骤 B — 用与 MCP 相同的 Python 路径跑搜索服务

```powershell
$env:Path = '<uv目录>;<Node安装目录>;<npm全局目录>;C:\Windows\System32;C:\Windows;' + $env:Path
$env:FLIGHT_PROVIDER_MODE = 'official_cli'
Set-Location '<项目目录>'
uv run python -c @"
import asyncio, time
from datetime import date
from pathlib import Path
from flight_deals_mcp.settings import Settings
from flight_deals_mcp.providers.flyai_cli import FlyAICliProvider
from flight_deals_mcp.domain.models import SearchRequest, RiskPreference
from flight_deals_mcp.storage.cache import SearchCache
from flight_deals_mcp.services.search_service import SearchService
from flight_deals_mcp.route_engine.candidate_generator import CandidateGenerator

async def main():
    settings = Settings.from_env()
    provider = FlyAICliProvider()
    cache = SearchCache(Path('.local') / 'timeout_probe.db', ttl_seconds=60)
    await cache.initialize()
    svc = SearchService(
        provider,
        CandidateGenerator(),
        cache,
        concurrency=settings.provider_concurrency,
        timeout_seconds=settings.search_timeout_seconds,
    )
    req = SearchRequest(
        origin_city='北京',
        destination_city='广州',
        departure_date=date(2026, 8, 5),
        date_flex_days=0,
        checked_baggage=False,
        max_duration_hours=12,
        risk_preference=RiskPreference.BALANCED,
    )
    t0 = time.time()
    result = await svc.find(req)
    print('elapsed', round(time.time() - t0, 1))
    print('search_id', result.search_id)
    print('baseline', getattr(result.baseline, 'total_price_cny', None))
    print('options', len(result.options))
    print('coverage', result.coverage.model_dump())
    print('warnings', result.warnings)

asyncio.run(main())
"@
```

**期望：** `elapsed` 数秒级；`baseline` 非空；`coverage.completed` 含 `baseline`。  
**若此处成功、仅 Codex 失败：** 问题在 Codex MCP 子进程环境 / 沙箱，继续步骤 C。

### 步骤 C — 核对 Codex MCP 配置

文件：`<用户目录>\.codex\config.toml`

必查项：

1. **`[mcp_servers.flight-deals]` 存在且未禁用**
2. **`command`** 指向本机 `uv` 绝对路径  
3. **`args` / `cwd`** 指向 `<项目目录>`  
4. **`startup_timeout_sec` ≥ 60**，**`tool_timeout_sec` ≥ 90**（建议 120）  
5. **`env.FLIGHT_PROVIDER_MODE = "official_cli"`**  
6. **`env.Path` 必须包含：** uv 目录、Node 安装目录、npm 全局目录、`C:\Windows\System32`
7. **显式提供或通过 `env_vars` 转发：**  
   `USERPROFILE` / `HOME` / `APPDATA` / `LOCALAPPDATA` / `TEMP` / `TMP` / `SystemRoot` / `ComSpec` / `PATHEXT`  
   （Codex **默认不把完整用户环境交给 stdio MCP**。）
8. 改配置后必须 **完全退出并重启 Codex**。

参考片段见仓库 [README.md](../README.md) 的 Codex 配置节。

若步骤 A/B 成功而 Codex 仍 60s 超时：在该会话将沙箱改为 **Full access / `danger-full-access`** 再试（验证是否为 MCP 子进程出网被拦）。

### 步骤 D — Codex 内最小复现提示词

```text
只调用 flight-deals 的 find_flight_options：
origin_city=北京，destination_city=广州，departure_date=2026-08-05，
date_flex_days=0，checked_baggage=false，max_duration_hours=12，risk_preference=balanced。
返回 coverage / warnings / baseline 价格 / options 数量；不要先核验。
```

---

## 3. 决策树

```text
Codex 报「60 秒预算超时 / 无航班结果」
        │
        ├─ 步骤 A：flyai.cmd 本机失败/超时
        │     └─ 修官方 CLI / Key / 外网；与 Codex 配置无关
        │
        ├─ 步骤 A 成功，步骤 B 失败
        │     └─ 查 Python venv、FLIGHT_PROVIDER_MODE、项目 .local 写权限
        │
        ├─ 步骤 A/B 成功，仅 Codex 失败
        │     ├─ 未重启 Codex / Path 缺 node 或 flyai → 补 env 后全量重启
        │     ├─ 缺 USERPROFILE 等 → 按 README 补全 env / env_vars
        │     └─ env 已齐仍超时 → 怀疑沙箱挡网：danger-full-access 对照
        │
        └─ Codex 偶发成功、加重条件（date_flex=1）才超时
              └─ 属预算内查询过重：先 date_flex=0 出 baseline，再扩展
```

---

## 4. 给 Codex 的行为约束（排查时）

1. **不要**把「60 秒预算超时」表述成「确认无航班」。  
2. **不要**在未跑通 `date_flex_days=0` 前就加日期浮动或要求核验。  
3. **不要**把 `FLYAI_API_KEY` 写入 `config.toml` 或对话明文。  
4. 工具返回后优先解读：`coverage`、`warnings`、是否有 `baseline`。  
5. Windows 上优先保证子进程能解析 **`flyai.cmd` + `node.exe`**。

---

## 5. 相关代码锚点

| 主题 | 位置 |
|------|------|
| 搜索总预算默认 60s | `src/flight_deals_mcp/settings.py` |
| 注入 SearchService | `src/flight_deals_mcp/server.py` |
| 预算耗尽与 coverage | `src/flight_deals_mcp/services/search_service.py` |
| 单次 CLI 60s 与 Windows `.cmd` 启动 | `src/flight_deals_mcp/providers/flyai_cli.py` |

---

## 6. 一页纸对照实验

1. 步骤 A `elapsed_sec` = ______；是否 `status:0`？ ______  
2. 步骤 B `elapsed` = ______；`baseline` = ______；`coverage` = ______  
3. Codex 是否已完全退出重启？ ______  
4. `config.toml` 中 `Path` 是否含 Node 与 npm 全局目录？ ______  
5. 是否已设 `USERPROFILE` / `SystemRoot`？ ______  
6. 沙箱模式 = ______  
7. 工具原始返回中的 `warnings` / `coverage` = ______  

若 1、2 成功且 3–5 为是、6 为收紧沙箱、7 仍为 60s 超时 → **判定为 Codex/Windows 沙箱或 MCP 出网问题**，优先 Full access 对照，而不是改业务查询条件。
