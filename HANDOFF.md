# 换机交接说明

更新时间：2026-07-28  
项目目录：`D:\董鹏超\flight-deals-mcp`  
分支：`feat/domestic-flight-deals-mcp`

## 当前状态

Python 3.12 + FastMCP 国内航班方案发现 MCP，工具：

- `find_flight_options`
- `verify_flight_option`

已完成：MVP 实现、审查 Important/Minor 修复、正式 Key 环境下 **24/24** 矩阵行的
基准搜索 + 核验 + HTTPS 短链烟雾（baseline-only）。

仍缺：登录后购买页人工确认、单成人适用性、扩展策略覆盖。**生产验收未通过**。

矩阵见 [docs/acceptance/manual-route-matrix.md](docs/acceptance/manual-route-matrix.md)。

## 新电脑恢复

```powershell
Set-Location 'D:\董鹏超\flight-deals-mcp'
uv sync
npm install --global '@fly-ai/flyai-cli@1.0.16' --registry https://registry.npmjs.org/
flyai.cmd config set FLYAI_API_KEY 你的正式Key
uv run pytest -q
```

矩阵烟雾：

```powershell
# 全部 24 行（注意风控，耗时长）
uv run python scripts/smoke_matrix_batch.py

# 子集
$env:SMOKE_MATRIX_IDS = '1,2,3'
uv run python scripts/smoke_matrix_batch.py
```

## 下一步

1. 抽查若干购买链接，登录确认单成人价与航段；
2. 可选：对重点路线跑 `date_flex_days=1` 全量扩展烟雾；
3. 评估是否合入 `main` / 打 tag（仍应标明未完成人工购买页验收）。
