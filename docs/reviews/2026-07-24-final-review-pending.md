# 最终全分支审查：进度

审查范围：`3bd5283..2586121`（原审查）  
代码修复提交：`be6483d`（2026-07-27）  
文档/烟雾更新：2026-07-28

原结论：**Ready: No**（Critical 0）  
当前代码债：**Important / Minor 已修复并提交**  
生产验收：**仍未通过**（人工矩阵未完成）

Critical：0

## Important（已修复并提交）

1. 隐藏城市严格两段语义 + 第一段耗时；核验复检不变量。
2. 自拼第二张票查原日与次日。
3. 自拼核验复用 150/240 分钟衔接规则。
4. 规范化 `request_key` 五分钟缓存命中；核验仍实时。
5. `CancelledError` 清理 CLI 进程树。
6. `DATE_FLEX` / `SAME_CITY_AIRPORT` → 中风险。
7. Top-10 按策略/风险组保留代表。
8. 核验语义一致性 + `still_worth_considering`。
9. Normalizer 由航段计算耗时并校验冲突。
10. Direct MCP Provider 构造期配置校验。
11. 瞬时错误最多重试一次。

## Minor（已修复并提交）

1. README 明确城市覆盖以 `airports.json` 为准。
2. CLI stderr / 用户错误脱敏。

## 人工验收进度（2026-07-28）

- 部分执行 **24 / 24**：全部完成基准搜索 + 核验 + HTTPS 短链可达。
- 仍缺：登录后单成人适用性人工确认、扩展策略（日期浮动/自拼/隐藏城市）覆盖。
- 生产验收：**未通过**。
- 上游短期高频查询可能触发 `MCP HTTP 403` 风控；宜降并发、间隔重试。

## 已确认的限制

- FlyAI CLI 1.0.16 没有乘客人数参数；单成人适用性必须在购买页确认。
- `direct_mcp` 已正确标为实验性、未实时验证。
- Windows 中文路径下 `test_cli_windows_batch_shim_preserves_unicode_and_metacharacters`
  仍可能失败，属环境已知问题。
