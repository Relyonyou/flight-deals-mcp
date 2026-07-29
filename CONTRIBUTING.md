# 贡献指南

## 开始之前

感谢关注 `flight-deals-mcp`。提交前请确认：

- 已阅读 [README.md](README.md) 中的 MVP 范围与风险说明；
- 理解本项目**尚未通过生产验收**，不要在文档或宣传中弱化该结论；
- 不提交 API Key、`.local/` 缓存、身份/支付信息或未脱敏行程日志。

## 开发环境

需要：

- Python 3.12
- [uv](https://docs.astral.sh/uv/)
- 若要跑 live 烟雾（可选）：Node.js、npm、`@fly-ai/flyai-cli@1.0.16`

```powershell
uv sync --dev
```

## 提交变更

- 保持改动聚焦；不要顺手重构无关模块。
- 不要修改 MCP 工具签名，除非 Issue/PR 明确讨论并更新 README 与验收测试。
- 不要削弱隐藏城市、自拼中转、购买前核验等相关安全/风险提示。
- Commit 信息简洁说明「为什么」，避免把密钥或本机绝对路径写进说明。

## 测试与构建

普通贡献必须通过：

```powershell
uv run pytest -q
uv run ruff check .
uv build
```

针对文档/治理相关改动，可额外运行：

```powershell
uv run pytest tests/test_acceptance.py -q
```

**Live FlyAI 烟雾测试是可选的**，依赖正式 Key 与上游可用性，**不是**日常 CI 的一部分。不要在 CI 或公开日志中写入真实 Key。

## 文档与兼容性

- 用户可见行为变化：同步更新 README 和相关 `docs/`。
- 验收状态变化：更新 `docs/acceptance/manual-route-matrix.md`，且不得虚构「已通过生产验收」。
- Windows MCP 子进程需能解析 `uv`、`node`、`flyai.cmd`；文档示例请保持可移植占位符。

## 安全与隐私

- 安全漏洞请按 [SECURITY.md](SECURITY.md) 私下报告。
- 遵守 [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md)。
- Issue / PR 中禁止粘贴 API Key、缓存数据库、身份信息、支付信息或未脱敏行程。

## Pull Request 检查清单

- [ ] `uv run pytest -q` 通过
- [ ] `uv run ruff check .` 通过
- [ ] 如有需要已更新 README / docs
- [ ] 未提交密钥、`.local/`、个人行程或未脱敏日志
- [ ] 未削弱隐藏城市 / 自拼中转 / 购买前核验相关警告
