# 贡献指南

感谢你对 flight-deals-mcp 的关注。提交贡献即表示你同意遵守本仓库的[行为准则](CODE_OF_CONDUCT.md)。

## 开始之前

请先阅读 README 和现有 Issue，确认工作范围。不要在贡献中弱化隐藏城市（hidden-city）和自转机（self-transfer）的风险警告；这些警告必须随相关用户体验一并保留。

## 开发环境

需要 Python 3.12 和 [uv](https://docs.astral.sh/uv/)。安装开发依赖：

```powershell
uv sync --dev
```

## 提交变更

保持改动聚焦、可审阅，并在提交说明中解释用户可见的影响。行为变更必须包含测试；面向用户的变更必须同步更新 README 或相关文档。

## 测试与构建

提交前运行：

```powershell
uv run pytest -q
uv run ruff check .
uv build
```

实时 FlyAI smoke test 为显式选择（opt-in），不属于常规 CI；不要把它作为普通测试流程的一部分。

## 文档与兼容性

文档应准确描述实际行为、限制和风险。保持已公开接口的兼容性，除非变更明确说明迁移方式和影响。

## 安全与隐私

不得提交 API 密钥、`.local` 文件、缓存、个人行程数据或未经脱敏的日志。发现安全问题请遵循 [SECURITY.md](SECURITY.md)，不要在公开渠道披露敏感细节。

## Pull Request 检查清单

- [ ] 改动范围聚焦，且没有包含无关格式化或业务逻辑变更。
- [ ] 行为变更已包含测试；用户可见变更已更新 README 或文档。
- [ ] 已运行 `uv run pytest -q`、`uv run ruff check .` 和 `uv build`。
- [ ] 没有提交密钥、`.local`、缓存、个人行程数据或未经脱敏的日志。
- [ ] 隐藏城市和自转机风险警告未被弱化。
