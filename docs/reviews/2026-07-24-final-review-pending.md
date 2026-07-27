# 最终全分支审查：待修问题

审查范围：`3bd5283..2586121`  
原结论：**Ready: No**  
更新：2026-07-27 — Important 1–11 已在工作区落地（尚未提交），待全量验收与人工矩阵。

Critical：0

## Important（已修复，待提交）

1. **隐藏城市结构过宽** — 已改为严格两段，旅客耗时按第一段计算；核验复检同一不变量。
2. **自拼中转漏掉次日凌晨第二张票** — 第二张票同时查原日与次日。
3. **自拼核验没有重新检查最短衔接时间** — 核验复用 150/240 分钟衔接规则。
4. **普通搜索没有真正读取五分钟缓存** — 规范化 `request_key` + `get_fresh_by_request_key`；核验仍实时查询。
5. **共享总超时取消可能遗留 CLI/Node 进程树** — `CancelledError` 路径清理进程树后重新抛出。
6. **日期浮动和同城机场仍被标为低风险** — `DATE_FLEX` / `SAME_CITY_AIRPORT` 标为中风险并补原因。
7. **Top 10 可能把所有扩展方案挤掉** — `_select_diverse_top_n` 按策略/风险组保留代表后再截断。
8. **核验没有验证缓存请求与结果的语义一致性** — 校验请求与方案一致，返回风险与 `still_worth_considering`。
9. **Normalizer 独立信任上游 totalDuration** — 由航段计算耗时，冲突超过 30 分钟则拒绝。
10. **Direct MCP Provider 空 Key AttributeError** — 构造时校验模式、endpoint 与非空 Key。
11. **缺少瞬时错误重试** — CLI/MCP 搜索对瞬时错误最多重试一次。

## Minor（已修复，待提交）

1. README 已明确 MVP 城市覆盖以 `airports.json` 为准，而非全部大陆城市。
2. `flyai_cli` 对 stderr/用户错误中的 Bearer、API Key、token 等做脱敏。

## 已确认的限制

- FlyAI CLI 1.0.16 没有乘客人数参数；单成人适用性必须在购买页确认。
- `direct_mcp` 已正确标为实验性、未实时验证。
- 人工矩阵诚实记录为 1 条部分执行、23 条未执行，仍是生产验收阻塞项。
- Windows 中文路径下 `test_cli_windows_batch_shim_preserves_unicode_and_metacharacters`
  仍失败，属环境已知问题。
