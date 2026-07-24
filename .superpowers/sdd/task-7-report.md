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

---

## 审查修复追加记录

### 修复内容

- `find` 在创建第一项任务之前进入 `try/finally` 生命周期边界；无论调用方取消、候选生成异常或后续处理异常，都会取消并等待全部未完成 job，随后继续传播原始异常或 `CancelledError`。
- 在 `find` 开始时基于事件循环单调时钟建立唯一 deadline。Provider 等待只使用剩余时间；候选生成耗尽预算后跳过未开始策略；缓存写入同样只使用剩余时间。
- 基准候选先经过 `apply_risk`，超过 `max_duration_hours` 的低价官方票不再成为 baseline 或排名依据。
- 普通缓存异常被降级为 `coverage.failed=["cache"]` 和明确 warning；缓存超时使用同一标签返回实时结果。仅捕获普通 `Exception`，不会吞掉 `CancelledError`。
- 无 baseline 时使用风险、价格、时长、策略优先级和语义指纹确定性排序后再取前 10，不计算 savings/score。
- 自中转 aggregate 仅在没有 pending 且至少一个 hub job 成功落定时进入 `completed`；全 hub 失败只保留失败明细与汇总，存在 pending 时进入 `skipped`。
- 去重改为语义身份：规范化时区与 Decimal 价格，包含目的地、票数、航段、价格和结构字段；排除 `option_id`、`observed_at`、购买链接和 source。相同语义的跨策略方案按风险、策略优先级和稳定 tie-break 选择代表。
- 隐藏城市报价额外要求航段非空、末段目的城市匹配查询票面终点，且真实目的地出现在末段之前。
- coverage 与 warnings 在返回前稳定去重；自中转 aggregate 的 completed/skipped 冲突由 skipped 状态收敛。

### 审查修复 RED / GREEN

1. 生命周期收束
   - RED：取消 `find` 后 Provider 活动数为 4；`self_transfer_hubs` / `hidden_city_queries` 抛错后分别遗留活动任务，`3 failed`。
   - GREEN：新增完整生命周期 wrapper 与统一 settle helper，`3 passed`。
2. baseline 时长
   - RED：650 元、500 分钟的报价错误取代 700 元、120 分钟报价成为 baseline，`1 failed`。
   - GREEN：baseline 候选先应用风险时长过滤，`1 passed`。
3. 缓存降级
   - RED：普通 `put_raw` 异常直接从 `find` 抛出并丢失实时结果，`1 failed`。
   - GREEN：普通异常记录 `cache` 覆盖标签并返回结果；成功快照仍保持 request/result/search_id 一致，`2 passed`。
4. 自中转 aggregate coverage
   - RED：唯一 hub 失败时 aggregate 仍错误出现在 `completed`，`1 failed`。
   - GREEN：以 successful / failed / pending hub 计数决定 aggregate 状态，成功、全失败和超时用例 `3 passed`。
5. 隐藏城市结构
   - RED：末段目的城市与查询票面终点不一致的报价被接受，`1 failed`。
   - GREEN：补齐非空、末段终点和真实目的地位置校验，`1 passed`。
6. 语义去重与无基准排序
   - RED：同一方案因跨策略和采集元数据差异保留两条；Provider 反序导致无 baseline 的 Top10 不同，`2 failed`。
   - GREEN：语义分组、确定性代表选择和无得分稳定排序后，与 ID 碰撞保护一起 `3 passed`。
   - 追加 RED：等值 Decimal 表示和等值时区表示未合并，`1 failed`。
   - 追加 GREEN：价格规范化、航段时间统一到 UTC 后，`1 passed`。
7. 端到端 deadline
   - RED：30ms 总预算下慢缓存令 `find` 实际耗时约 203ms，`1 failed`。
   - GREEN：缓存使用 remaining timeout；缓存阶段外部取消仍传播，相关用例 `3 passed`。
   - RED：同步日期候选耗尽预算后仍启动 Provider 并继续调用后续策略，`1 failed`。
   - GREEN：每个候选阶段和任务创建前检查 deadline，未开始范围明确进入 skipped，标签稳定去重，`1 passed`。

### 审查修复最终验证

- 聚焦测试：`uv run pytest tests/test_search_service.py -q`
  - 结果：`25 passed in 0.78s`
- 全量测试：`uv run pytest -q`
  - 结果：`168 passed in 22.69s`
- Ruff：`uv run ruff check src tests`
  - 结果：`All checks passed!`
- 任务文件格式：`uv run ruff format --check src/flight_deals_mcp/services/search_service.py tests/test_search_service.py`
  - 结果：`2 files already formatted`
- Diff check：提交前运行 `git diff --cached --check`。

### 审查修复自审

- `CancelledError` 在 Provider 等待和 cache 写入阶段均有回归测试，普通缓存降级分支只捕获 `Exception`。
- deadline 从 public `find` 的第一行异步工作前建立，Provider、后续候选阶段与 cache 共用同一个绝对截止点。
- 无 baseline 路径没有调用 `rank_options`，所有返回项的 savings/score 保持 `None`。
- 语义身份不含采集元数据；不同航班即使 `option_id` 碰撞仍保留，同一航班跨 ID、观测时间、链接、来源和策略标签稳定合并。
- 未实现任务 8 或任务 9。

---

## 最后审查修复：消费已完成失败任务

### 根因与修复

- 原 `_settle_jobs()` 只收集尚未完成的任务。若一个 Provider job 已快速以 `RuntimeError` 结束、另一个 job 仍 pending，此时调用方取消 `find`，finally 只 await pending job，已失败 job 的异常无人取回，事件循环随后报告 `Task exception was never retrieved`。
- 新实现先收集全部 `job.task`；空集合直接安全返回；仅 cancel 未完成项，随后对全部任务执行 `asyncio.gather(..., return_exceptions=True)`。这样既消费已完成失败任务的异常，也等待所有 pending job 收束。
- `_settle_jobs()` 位于 `find` 的 finally 中，gather 的 `return_exceptions=True` 仅消费子 job 结果；finally 结束后，`find` 自身原有的 `CancelledError` 继续向调用方传播。

### RED / GREEN

- RED：测试构造 baseline Provider job 快速抛出 `RuntimeError`、隐藏城市 job 保持 pending，然后外部取消 `find`。Provider 活动任务虽被清理，但自定义 loop exception handler 捕获到未取回的 `RuntimeError`，`1 failed`。
- GREEN：settle helper 改为 gather 全部 job 后，同一测试确认 `provider.active == 0`，loop handler 未收到 `Task exception was never retrieved` 或未处理 `RuntimeError`；与原取消收束测试合计 `2 passed`。

### 最终验证

- 聚焦测试：`uv run pytest tests/test_search_service.py -q`
  - 结果：`26 passed in 0.89s`
- 全量测试：`uv run pytest -q`
  - 结果：`169 passed in 24.44s`
- Ruff：`uv run ruff check src tests`
  - 结果：`All checks passed!`
- 任务文件格式：`uv run ruff format --check src/flight_deals_mcp/services/search_service.py tests/test_search_service.py`
  - 结果：`2 files already formatted`
- Diff check：提交前运行 `git diff --cached --check`。
