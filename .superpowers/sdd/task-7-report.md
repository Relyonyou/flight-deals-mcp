# Task 7 搜索编排服务实现报告

## 实现范围

- 新增 `SearchCoverage`、`FlightSearchResult` 领域模型。
- 新增 `SearchService.find`，统一并发编排日期浮动、自中转与隐藏城市搜索。
- 所有 Provider 搜索共用一个信号量；配置只能收紧，硬上限始终为 4。
- `find` 使用单一总等待预算，超时后取消并收束未完成任务，保留已完成结果并将未完成标签写入 `coverage.skipped`。
- 自中转两侧查询均显式设置 `direct_only=True`，且只组合单段、单票、`OFFICIAL` 报价。
- 基准只来自原始出发城市、目的城市、请求日期的官方查询结果，并取最低价；日期浮动与同城机场策略不参与基准选择。
- 无基准时保留已完成候选，但不计算 `baseline_savings_cny` 或 `score`。
- 所有策略统一经过 `apply_risk` 的最长时长过滤；隐藏城市由该函数补齐高风险等级、行李限制和风险提示。
- 最终结果使用完整方案指纹稳定去重，有基准时调用 `rank_options`，并截取前 10 条。
- 将请求与结果的 JSON 快照写入 `SearchCache`；请求模型仅包含航程条件，不包含 PII。

## RED / GREEN 记录

1. 结果模型
   - RED：`test_search_result_models_preserve_coverage_and_baseline` 因 `SearchCoverage` 缺失失败。
   - GREEN：新增两个结果模型后，聚焦测试 `1 passed`。
2. 编排主流程
   - RED：新增部分失败、整体超时、共享并发、自中转、基准缺失、同城机场、去重、缓存、隐藏风险测试后，因 `flight_deals_mcp.services` 尚不存在而 `9 failed, 1 passed`。
   - GREEN：实现服务后，聚焦测试 `10 passed`。
3. 边界自审
   - RED：发现枢纽一侧失败后另一侧调用可能遗留后台运行，以及 `option_id` 碰撞时误去重；对应测试 `2 failed, 1 passed`。
   - GREEN：两侧查询使用 `gather(return_exceptions=True)` 收束，并改用完整方案指纹去重；对应测试 `3 passed`。
4. 并发硬上限
   - RED：传入 `concurrency=8` 时测试观测到 Provider 峰值为 6。
   - GREEN：配置值改为只能收紧、不能突破 4；回归测试 `1 passed`。

## 最终验证

- 聚焦测试：`uv run pytest tests/test_search_service.py -q`
  - 结果：`14 passed in 0.45s`
- 全量测试：`uv run pytest -q`
  - 结果：`157 passed in 21.48s`
- Ruff：`uv run ruff check src tests`
  - 结果：`All checks passed!`
- 任务文件格式：`uv run ruff format --check`（本任务涉及的 4 个文件）
  - 结果：`4 files already formatted`
- Diff check：提交前运行 `git diff --cached --check`。

## 自审

- 覆盖状态按计划顺序稳定输出：成功进入 `completed`，Provider 异常进入 `failed`，预算取消或未启用策略进入 `skipped`；不会把超时响应描述为全量完成。
- 枢纽任务的两个 Provider 调用共享同一信号量，单侧失败时仍等待另一侧收束；超时取消时不会遗留后台调用。
- 原始日期查询中的非官方派生报价被排除；同城机场分类只在选定真实基准之后进行。
- 无基准分支不调用排名器，候选的节省额与得分保持 `None`。
- 去重不单独信任 `option_id`，避免 ID 碰撞删除不同航班；排序仍由既有确定性排名器负责。
- 未实现任务 8 的核验入口或 MCP 层。
