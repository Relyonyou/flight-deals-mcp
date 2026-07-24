# Task 8 实时方案核验服务报告

## 实现范围

- 新增 `VerificationResult`：表达旧价、实时价、精确 `Decimal` 差额、可售状态、航段变化、最新购买链接和 UTC-aware 核验时间。
- 新增 `VerificationService.verify(search_id, option_id)`：允许读取过期快照仅作身份比对；每个有效请求都调用 `provider.verify` 获取实时结论。
- 不可售时不返回购买链接；可售时只返回 Provider 刷新方案的链接。
- 航段按完整有序 `FlightSegment` 序列比较，因此数量、航班号、起降机场、起降时间、舱位及其他航段字段任一改变都会标记 `segments_changed=True` 并建议重新比较。
- 空/未知 ID 与损坏快照抛出明确错误；Provider 的普通异常和 `CancelledError` 原样传播。

## RED / GREEN

1. RED：新增 `tests/test_verification_service.py` 后运行聚焦测试，因 `flight_deals_mcp.services.verification_service` 尚不存在而在收集阶段失败（`ModuleNotFoundError`）。
2. GREEN：添加结果模型和服务后，价格上涨/下降/不变、不可售、最新链接、航段变化、过期快照、ID/JSON 错误以及 Provider 异常/取消的 16 项测试通过。
3. 自审修正：测试夹具用 `model_copy(update=...)` 写入字符串链接不会重新验证为 `HttpUrl`；断言改为比较返回链接的字符串值，继续验证仅使用最新链接这一外部契约。

## 验证记录

- 聚焦：`UV_CACHE_DIR=D:\董鹏超\flight-deals-mcp\.uv-cache uv run pytest tests/test_verification_service.py -v`
  - `16 passed in 0.34s`
- 全量：`UV_CACHE_DIR=D:\董鹏超\flight-deals-mcp\.uv-cache uv run pytest -v`
  - `185 passed in 23.06s`
- Ruff：`UV_CACHE_DIR=D:\董鹏超\flight-deals-mcp\.uv-cache uv run ruff check src tests`
  - `All checks passed!`
- Diff：提交前执行 `git diff --cached --check`，应无空白错误。

## 自审

- 原快照只提供原价与待核验方案身份；`current_price_cny`、`available` 和购买链接完全来自 `provider.verify` 的结果。
- `VerificationService` 不捕获 Provider 调用异常，保证故障和取消不能被伪装成不可售。
- `verified_at` 由 `datetime.now(UTC)` 产生，模型也拒绝 naive 时间。
- 本任务未接入 MCP 层，遵守任务边界。

---

## 审查修复：快照完整性与金额边界

### 修复内容

- 核验读取快照时同时解析并验证 `request_json`（`SearchRequest`）和 `result_json`（`FlightSearchResult`）；任一解析/模型错误及结果 `search_id` 不匹配均统一为 `ValueError("invalid cached search snapshot")`，并保留原始异常作为 cause。
- 候选方案同时检查 `options` 与 `baseline`。相同 `option_id` 的完全相等副本可接受；同 ID 但字段不同视为损坏快照，阻止调用 Provider。
- `FlightOption.total_price_cny` 与 `VerificationResult` 的旧价、实时价必须为有限且非负的 `Decimal`；价差允许负数但必须有限。模型校验的错误消息明确说明金额约束。
- Provider 调用保持不捕获异常/取消；`verified_at` 继续只在 `await provider.verify(...)` 返回后生成。

### RED / GREEN

1. RED：新增 16 个审查回归用例后，聚焦测试为 `16 failed, 16 passed`。失败覆盖损坏 request JSON、结果 ID 错配、baseline-only、冲突重复 ID、绕过 `FlightOption` 的负实时价，以及 NaN/Infinity/负数金额。
2. GREEN：加入双快照解析、候选一致性检测和金额验证器后，聚焦测试为 `32 passed in 0.31s`。

### 最终验证

- 聚焦：`UV_CACHE_DIR=D:\董鹏超\flight-deals-mcp\.uv-cache uv run pytest tests/test_verification_service.py -v`
  - `32 passed in 0.31s`
- 全量：`UV_CACHE_DIR=D:\董鹏超\flight-deals-mcp\.uv-cache uv run pytest -v`
  - `201 passed in 17.37s`
- Ruff：`UV_CACHE_DIR=D:\董鹏超\flight-deals-mcp\.uv-cache uv run ruff check src tests`
  - `All checks passed!`
- 格式：`UV_CACHE_DIR=D:\董鹏超\flight-deals-mcp\.uv-cache uv run ruff format --check src/flight_deals_mcp/domain/models.py src/flight_deals_mcp/services/verification_service.py tests/test_verification_service.py`
  - `3 files already formatted`
- Diff：提交前运行 `git diff --cached --check`。

### 自审

- 缓存损坏、请求/结果不一致与冲突方案在 Provider 调用前失败，不能伪造可售结论。
- 价格计算继续以 `Decimal` 进行；即使 Provider 使用 `model_copy` 绕过输入模型校验，输出模型仍阻止非法实时金额。
- 相等 baseline/options 副本仍被接受，避免将搜索服务正常保存的基准重复误判为损坏。

---

## 最后修复：派生评分字段的规范化快照身份

### RED / GREEN

1. RED：新增“baseline 未评分、options 同方案仅 `baseline_savings_cny=0` / `score=0`”回归后，聚焦测试为 `1 failed, 33 passed`；旧的完整模型相等比较错误地把该正常重复方案视为损坏快照。
2. GREEN：重复 ID 比较改为 `model_dump(mode="json")` 的 canonical identity，只移除 `baseline_savings_cny` 与 `score` 后比较。聚焦测试为 `34 passed in 0.33s`。

### 保留的冲突边界

- 价格不同或航段不同的同 `option_id` 副本仍报 `invalid cached search snapshot`，并且不会调用 Provider。
- 购买链接、风险字段、`observed_at` 和其他实际方案字段均仍在 canonical identity 中；没有被过度放宽。

### 最终验证

- 聚焦：`UV_CACHE_DIR=D:\董鹏超\flight-deals-mcp\.uv-cache uv run pytest tests/test_verification_service.py -v`
  - `34 passed in 0.33s`
- 全量：`UV_CACHE_DIR=D:\董鹏超\flight-deals-mcp\.uv-cache uv run pytest -v`
  - `203 passed in 17.37s`
- Ruff：`UV_CACHE_DIR=D:\董鹏超\flight-deals-mcp\.uv-cache uv run ruff check src tests`
  - `All checks passed!`
- 格式：`UV_CACHE_DIR=D:\董鹏超\flight-deals-mcp\.uv-cache uv run ruff format --check src/flight_deals_mcp/services/verification_service.py tests/test_verification_service.py`
  - `2 files already formatted`
- Diff：提交前运行 `git diff --cached --check`。
