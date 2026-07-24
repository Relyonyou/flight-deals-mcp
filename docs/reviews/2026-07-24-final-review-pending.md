# 最终全分支审查：待修问题

审查范围：`3bd5283..2586121`  
结论：**Ready: No**  
Critical：0

## Important

1. **隐藏城市结构过宽**
   - 位置：`src/flight_deals_mcp/services/search_service.py:127`
   - 当前接受真实目的地出现在末段前任意位置的 3+ 段行程。
   - 应严格要求 `出发地 → 真实目的地 → 票面终点` 两段相连，并按第一段计算旅客
     实际到达真实目的地的耗时；核验时重复检查同一不变量。

2. **自拼中转漏掉次日凌晨第二张票**
   - 位置：`src/flight_deals_mcp/services/search_service.py:162`
   - 当前第二张票只查原出发日期。
   - 应同时查询原日期和次日，去重组合，并受总时长预算约束。

3. **自拼核验没有重新检查最短衔接时间**
   - 位置：`src/flight_deals_mcp/providers/base.py:107`
   - 当前只拒绝时间重叠；航变后小于 150/240 分钟仍可能显示可售。
   - 应复用 connection validator，并重新应用缓存请求约束和安全判断。

4. **普通搜索没有真正读取五分钟缓存**
   - 位置：`src/flight_deals_mcp/storage/cache.py:37`、
     `src/flight_deals_mcp/services/search_service.py:340`
   - 当前仅按新 `search_id` 写快照，没有按规范化请求读取新鲜结果。
   - 应新增包含全部过滤条件的规范化请求键；购买前核验仍必须实时查询。

5. **共享总超时取消可能遗留 CLI/Node 进程树**
   - 位置：`src/flight_deals_mcp/providers/flyai_cli.py:219`、
     `src/flight_deals_mcp/services/search_service.py:449`
   - `_run` 只处理自身 `TimeoutError`，外层 `CancelledError` 会绕过清理。
   - 应在 communicate 周围处理取消、终止并有界回收进程树，然后重新抛出取消。

6. **日期浮动和同城机场仍被标为低风险**
   - 位置：`src/flight_deals_mcp/services/search_service.py:97`、`:105`、`:499`
   - 规格要求日期/机场调整为中风险。
   - 应设置 `RiskLevel.MEDIUM` 并补日期调整、地面交通等风险原因。

7. **Top 10 可能把所有扩展方案挤掉**
   - 位置：`src/flight_deals_mcp/domain/ranking.py:85`、
     `src/flight_deals_mcp/services/search_service.py:522`
   - 先按风险分组再截断，10 个官方低风险报价会排除所有更便宜扩展。
   - 应先为每个符合条件的策略/风险组保留有界代表，再最终排序；隐藏城市仍不得成为
     默认最佳推荐。

8. **核验没有验证缓存请求与结果的语义一致性，输出缺少当前风险**
   - 位置：`src/flight_deals_mcp/services/verification_service.py:34`、
     `src/flight_deals_mcp/domain/models.py:170`
   - 已解析的 `SearchRequest` 被丢弃，只校验 `search_id`。
   - 应校验路线、日期浮动、行李和风险偏好与所选方案一致，重新应用风险规则，并返回
     当前风险、币种、库存状态和结构化“是否仍值得考虑”判断。

9. **Normalizer 独立信任上游 totalDuration**
   - 位置：`src/flight_deals_mcp/providers/normalizer.py:239`
   - 应由有序航段时间计算耗时，或拒绝与上游字段存在明显冲突的载荷。

10. **直接构造实验性 Direct MCP Provider 时空 Key 会 AttributeError**
    - 位置：`src/flight_deals_mcp/providers/flyai_mcp.py:74`
    - 构造器应验证模式、官方 endpoint 和非空 `SecretStr`，抛明确配置错误。

11. **缺少最多一次、受总时限约束的瞬时错误重试**
    - 位置：`src/flight_deals_mcp/providers/flyai_cli.py:260`、
      `src/flight_deals_mcp/providers/flyai_mcp.py:119`
    - 只应重试明确的瞬时网络错误；认证、权限、参数和额度错误不得重试。

## Minor

1. `candidate_generator.py:49` 用较小的机场表作为基准搜索硬门禁，README 的“大陆国内”
   范围比实际支持城市更宽。应扩充数据或明确支持城市子集。
2. `flyai_cli.py:272` 会记录并传播原始 CLI stderr。应在日志和用户错误中脱敏
   token、凭证和敏感查询信息。

## 已确认的限制

- FlyAI CLI 1.0.16 没有乘客人数参数；单成人适用性必须在购买页确认。
- `direct_mcp` 已正确标为实验性、未实时验证。
- 人工矩阵诚实记录为 1 条部分执行、23 条未执行，仍是生产验收阻塞项。

