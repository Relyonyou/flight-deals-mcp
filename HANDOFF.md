# 换机交接说明

更新时间：2026-07-24  
项目目录：`D:\董鹏超\flight-deals-mcp`  
分支：`feat/domestic-flight-deals-mcp`  
交接前代码提交：`2586121076f976d8acfda7aaeb18724236fa3af5`

## 当前状态

这是一个 Python 3.12 + FastMCP 的中国大陆国内航班方案发现器，只暴露两个
stdio MCP 工具：

- `find_flight_options`
- `verify_flight_option`

已经完成领域模型、FlyAI CLI/实验性直连适配器、路线扩展、风险提示、排序、
SQLite 快照、实时核验、FastMCP Server、README、验收测试和 Python wheel 打包。

最近一次主流程自动化证据：

- 全量测试：`237 passed`
- Ruff：`All checks passed!`
- wheel 包含 Server、命令入口和两份 JSON 数据
- Windows npm `.cmd` shim 真实参数集成测试通过

真实烟雾测试也已完成一条：

- 路线：北京→杭州，2026-08-12
- FastMCP 内存客户端发现恰好两个工具
- 搜索：JD5908，CNY 350.00
- 立即核验：仍可售，CNY 350.00
- HTTPS 短链可重定向到对应飞猪路线，随后要求淘宝登录
- 登录后的价格页面和“1 名成人”适用性没有人工确认

当前不是生产验收完成状态：人工矩阵为 1 条部分执行、23 条未执行。

## 换电脑时复制什么

直接复制整个 `flight-deals-mcp` 文件夹，务必包含隐藏的 `.git` 目录。项目源码、
文档、Git 历史、本地报告、构建产物和临时 FlyAI CLI 都位于本目录内。

`.venv`、`.tools` 和 `.local` 属于本机运行内容；即使一并复制，新电脑也应重新安装
依赖，不要依赖旧虚拟环境。

`handoff` 目录还提供：

- 当前源码 ZIP；
- 完整 Git 历史 bundle；
- 文件校验值。

## 新电脑恢复步骤

先安装：

- Python 3.12
- uv
- Node.js 18 或更高版本
- Git

然后在 PowerShell 执行：

```powershell
Set-Location 'D:\董鹏超\flight-deals-mcp'
uv sync
npm install --global '@fly-ai/flyai-cli@1.0.16'
flyai --help
uv run pytest -q
uv run ruff check .
uv build
```

没有正式 FlyAI Key 时可先使用体验模式：

```powershell
$env:FLIGHT_PROVIDER_MODE = 'official_cli'
```

有正式 Key 时，推荐仍走官方 CLI：

```powershell
$env:FLYAI_API_KEY = '替换为正式 Key'
flyai config set FLYAI_API_KEY $env:FLYAI_API_KEY
$env:FLIGHT_PROVIDER_MODE = 'official_cli'
```

Codex 和其他 MCP 客户端配置请直接看 [README.md](README.md)。换机后如果项目路径或
uv 路径变化，要同步替换绝对路径。

## 继续开发前必须处理

全分支最终审查结论为 `Ready: No`，没有 Critical，但还有 11 个 Important 和
2 个 Minor。完整行号、原因和修复建议见：

[docs/reviews/2026-07-24-final-review-pending.md](docs/reviews/2026-07-24-final-review-pending.md)

建议下一次从以下顺序继续：

1. 严格隐藏城市两段语义；
2. 支持自拼中转第二天航班，并在核验时重新检查最短衔接时间；
3. 修复日期/机场调整风险等级和扩展方案被 Top 10 挤出的情况；
4. 处理共享超时取消时的 CLI 子进程清理；
5. 补普通搜索缓存读取和核验快照语义一致性；
6. 再处理 normalizer 时长、实验性直连配置、瞬时重试和覆盖城市范围。

完成修复后必须重新运行全量 pytest、Ruff、build 和真实 MCP 搜索/核验。

