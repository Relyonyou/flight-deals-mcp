# 换机交接说明

更新时间：2026-07-28  
项目目录：`D:\董鹏超\flight-deals-mcp`  
分支：`feat/domestic-flight-deals-mcp`  
最近相关提交：见下方「当前状态」

## 当前状态

这是一个 Python 3.12 + FastMCP 的中国大陆国内航班方案发现器，只暴露两个
stdio MCP 工具：

- `find_flight_options`
- `verify_flight_option`

已完成领域模型、FlyAI CLI/实验性直连适配器、路线扩展、风险提示、排序、
SQLite 快照、实时核验、FastMCP Server、README、验收测试和 Python wheel 打包。

2026-07-27 起已落地并提交：

- 最终审查 Important 1–11 与 Minor 2 条修复（`be6483d`）
- 正式 Key 烟雾与风控过程记录（`75b944e`、`d05f6e7`）
- 本机环境：`uv` + 钉死 `.python-version` = 3.12；推荐 `flyai.cmd` 规避 PowerShell
  执行策略拦截 `.ps1`

最近自动化证据（修复后）：

- 全量测试：约 `249 passed`，另有 1 条 Windows 中文路径 shim 已知失败
- Ruff：通过
- wheel：可构建

真实烟雾（正式 Key，`official_cli`，2026-07-27 19:06，定时重试第 5 次）：

| 路线 | 基准 | 核验 | 短链 |
|---|---|---|---|
| 北京→杭州 2026-08-12 | JD5908 / ¥320 | 可售 ¥320 | HTTPS 200 → 飞猪 |
| 上海→成都 2026-08-12 | HO1039 / ¥480 | 可售 ¥480 | HTTPS 200 → 飞猪 |

证据：`.local/smoke-retry-latest.json`。登录后购买页与单成人适用性仍未人工确认。
人工矩阵：**2 条部分执行 / 22 条未执行**，生产验收未通过。

## 换电脑时复制什么

直接复制整个 `flight-deals-mcp` 文件夹，务必包含隐藏的 `.git` 目录。项目源码、
文档、Git 历史位于本目录内。

`.venv`、`.tools` 和 `.local` 属于本机运行内容；即使一并复制，新电脑也应重新
`uv sync`，不要依赖旧虚拟环境。FlyAI Key 在 `~/.flyai/config.json`，不要提交到 Git。

## 新电脑恢复步骤

先安装：

- Python 3.12（可用 `uv python install 3.12`）
- uv
- Node.js 18 或更高版本
- Git

然后在 PowerShell 执行：

```powershell
Set-Location 'D:\董鹏超\flight-deals-mcp'
uv sync
npm install --global '@fly-ai/flyai-cli@1.0.16' --registry https://registry.npmjs.org/
flyai.cmd --help
uv run pytest -q
uv run ruff check .
uv build
```

若 `flyai` 报「禁止运行脚本」，改用 `flyai.cmd`。

有正式 Key 时：

```powershell
flyai.cmd config set FLYAI_API_KEY 你的正式Key
$env:FLIGHT_PROVIDER_MODE = 'official_cli'
```

基准烟雾：

```powershell
uv run python scripts/smoke_retry_baseline.py
```

## 下一步建议

审查代码债已清。优先继续人工验收：

1. 登录飞猪购买页，确认第 1、3 行单成人价与航段；
2. 分批补矩阵其余路线（注意上游风控，控制并发与频率）；
3. 可选：用完整 `find_flight_options`（含日期浮动/自拼）做有限扩展烟雾。

状态矩阵见 [docs/acceptance/manual-route-matrix.md](docs/acceptance/manual-route-matrix.md)。  
审查结论文档见 [docs/reviews/2026-07-24-final-review-pending.md](docs/reviews/2026-07-24-final-review-pending.md)。
