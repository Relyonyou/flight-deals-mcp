# Task 3 实现报告：Provider 协议与 FlyAI 适配器

## 实现内容

- 新增 `FlightProvider` 协议，统一 `search()`、`verify()` 与 `health_check()` 接口。
- 新增 `verify_via_search()`：官方/隐藏城市方案按航班号重新匹配；自拼票按每一张单航段票分别重查、汇总最新价格、购买链接与观测时间，任一票失效即返回 `None`。
- 新增 `FlyAICliProvider`：
  - 精确映射官方 `search-flight`、出发地、目的地、日期、经济舱、排序方式、直飞与指定中转参数。
  - 解析完整 UTF-8 JSON；同时兼容 CLI 在 JSON 前打印诊断、最后一行输出单行 JSON 的情况。
  - Windows 下若业务 JSON 为 `status: 0`，即使进程非零退出仍返回标准化结果，并以 warning 保留退出码与 stderr 诊断。
  - 非 JSON、业务失败与进程超时均抛出带 provider/进程上下文的 `RuntimeError`；超时后终止并回收子进程。
- 新增 `FlyAIMcpProvider`：
  - 仅使用 `Settings` 中的正式 endpoint 与 `Authorization: Bearer <key>`。
  - 通过官方 MCP Streamable HTTP 与 `ClientSession` 初始化、调用 `search_flight`。
  - 映射与 CLI 相同的业务查询参数；无效 JSON、工具错误与超时均保留 FlyAI MCP 上下文。
- 两个适配器均把成功业务载荷交给既有 `normalize_flyai()`，没有复制日期、金额、航段链、直飞、中转城市或换机场校验。
- 新增/扩充 17 个 provider 测试，复用完整真实成功响应 fixture；mock 仅隔离外部 CLI 进程与 MCP 网络边界。

## 文件列表

- `src/flight_deals_mcp/providers/__init__.py`
- `src/flight_deals_mcp/providers/base.py`
- `src/flight_deals_mcp/providers/flyai_cli.py`
- `src/flight_deals_mcp/providers/flyai_mcp.py`
- `tests/test_flyai_cli.py`
- `tests/test_flyai_mcp.py`
- `.superpowers/sdd/task-3-report.md`

## TDD 记录

### RED 1：Provider 模块尚未实现

命令：

```powershell
$env:UV_CACHE_DIR='D:\董鹏超\flight-deals-mcp\.uv-cache'
& 'C:\Users\Administrator\.local\bin\uv.exe' run pytest tests/test_flyai_cli.py tests/test_flyai_mcp.py -v
```

关键输出：

```text
collected 0 items / 2 errors
ModuleNotFoundError: No module named 'flight_deals_mcp.providers.base'
ModuleNotFoundError: No module named 'flight_deals_mcp.providers.flyai_mcp'
```

测试在收集阶段因目标模块缺失而按预期失败，没有 fixture 或测试语法错误。

### GREEN 1：协议、CLI 与 MCP 基础行为

新增最小实现后，同一聚焦命令输出：

```text
collected 16 items
16 passed in 2.82s
```

覆盖真实命令构造、完整 JSON 标准化、`status: 0` 加非零退出、非 JSON、业务失败、CLI 超时、自拼票逐票复验、MCP 参数、Bearer-only 认证、无效 MCP JSON、MCP 业务失败与超时。

### RED 2：已安装 MCP SDK 的真实签名

自审实际安装的 `mcp 1.27`：

```text
streamable_http_client(
    url: str,
    *,
    http_client: httpx.AsyncClient | None = None,
    terminate_on_close: bool = True,
)
```

该版本不接受简报示例中的 `headers=`。先把认证测试改为要求向真实 `http_client=` 注入 Bearer，修复前输出：

```text
FAILED test_mcp_call_uses_only_standard_bearer_authorization
TypeError: fake_http_client() got an unexpected keyword argument 'headers'
```

### GREEN 2：官方 SDK 兼容的 Bearer 注入

使用受 async context 管理的 `httpx.AsyncClient(headers=...)`，再以 `http_client=` 传给 Streamable HTTP。验证输出：

```text
1 passed in 2.69s
16 passed in 6.52s
All checks passed!
```

测试同时确认没有加入任何 `x-*` 私有请求头。

### RED 3：完整 stdout 的多行有效 JSON

新增 pretty-printed 完整成功响应测试后，旧的“只解析最后一行”实现按预期失败：

```text
FAILED test_cli_accepts_pretty_printed_json_stdout
json.decoder.JSONDecodeError: Expecting value
RuntimeError: flyai CLI failed: Assertion failed during Node shutdown
```

### GREEN 3：完整 stdout 优先、末行兼容回退

先解析完整 stdout；若前置 CLI 诊断导致失败，再尝试最后一行。验证输出：

```text
1 passed in 0.11s
17 passed in 6.46s
All checks passed!
```

## 最终验证

命令：

```powershell
$env:UV_CACHE_DIR='D:\董鹏超\flight-deals-mcp\.uv-cache'
& 'C:\Users\Administrator\.local\bin\uv.exe' run pytest tests/test_flyai_cli.py tests/test_flyai_mcp.py -v
& 'C:\Users\Administrator\.local\bin\uv.exe' run pytest -v
& 'C:\Users\Administrator\.local\bin\uv.exe' run ruff check src tests
& 'C:\Users\Administrator\.cache\codex-runtimes\codex-primary-runtime\dependencies\native\git\cmd\git.exe' diff --check
```

关键输出：

```text
17 passed in 6.43s
54 passed in 6.55s
All checks passed!
```

`git diff --check` 退出码为 0；仅提示 Git 将来可能把一个测试文件的 LF 转为 CRLF，没有空白错误。

## 自审

- 与任务简报逐项核对：协议签名、CLI 命令名与参数、MCP 工具名与参数、复验行为均已实现。
- 当前生产数据路径决策 `official_cli` 未被改动；本任务只提供适配器，没有实现任务 4 以后的路线策略、缓存或 MCP 服务工具。
- 没有复制或猜测 CLI 内嵌密钥、私有签名、私有请求头；直连只使用正式 endpoint 与标准 Bearer。
- Python 负责全部 JSON 解析、业务状态判定、标准化与复验；CLI 仅作为数据访问进程。
- 成功 JSON 加非零退出不会丢失业务结果；退出码和 stderr 通过 warning 留作诊断。无效 JSON、业务失败与超时不会被误判为成功。
- 公共类/函数均有中文 docstring；Windows 非零退出兼容、CLI 输出回退、健康检查宽捕获等复杂分支均有中文注释。
- MCP 网络测试未进行真实联网；测试通过完整响应 fixture 和最小网络边界替身验证请求与解析。真实 SDK 签名已通过本地安装包反射核对。

## 审查修复

### 修复内容

- Bearer 安全边界：`_call()` 在读取 Key 或创建授权 `AsyncClient` 前，只接受
  `https://flyai.open.fliggy.com/mcp` 及其单个尾斜杠形式；其他 scheme、host、
  path、port、query 和重复斜杠均以安全配置错误拒绝。
- MCP 结果解析：同时收集 SDK `structuredContent` 与全部 TextContent 中可解析、
  含 `status` 的业务对象；唯一或重复相同载荷可用，互相冲突的载荷明确拒绝。
- MCP 生命周期：`httpx.AsyncClient` 显式采用
  `settings.search_timeout_seconds`，并由 async context 关闭；测试验证退出后
  `is_closed=True`。
- MCP 健康检查：仅 `status == 0` 返回健康；业务失败与预期 provider、MCP、
  HTTP、操作系统错误返回 `False` 并 warning。官方 endpoint 配置错误继续向上
  抛出，不被静默折叠。
- CLI 超时：Windows 使用异步
  `taskkill /PID <pid> /T /F` 终止 `.cmd -> node` 整个进程树；非 Windows 使用
  `kill()`。taskkill 与原 CLI 的后续 `communicate()` 都有有限清理超时。
- CLI stdout：使用 `JSONDecoder.raw_decode()` 从任意位置扫描完整 JSON 对象，
  支持诊断前缀、pretty JSON 与后置诊断。只采纳含 `status` 的业务 dict；重复
  相同载荷可用，多个冲突载荷拒绝，单个失败载荷进入既有业务失败诊断。
- CLI 健康检查：命令名通过 `shutil.which()`；带目录或绝对路径要求真实文件，
  Windows 要求可启动扩展名，其他平台要求执行权限。
- 复验身份：SELF_TRANSFER、OFFICIAL、HIDDEN_CITY 均至少匹配航班号、出发机场、
  到达机场、舱位与出发本地日期；允许同日时刻更新。每次必须唯一匹配，0 或多个
  候选均返回 `None`；序列方案逐段匹配。
- SELF_TRANSFER 明确执行 MVP“一张票等于一个直达航段”不变量：
  `ticket_count != len(segments)` 或空航段时在发起搜索前抛出明确错误。复验成功后
  更新航段、票面终点、票数、价格、总时长、换机场标记、购买链接与观测时间。

### RED 4：MCP 安全、结果与健康检查

命令：

```powershell
$env:UV_CACHE_DIR='D:\董鹏超\flight-deals-mcp\.uv-cache'
& 'C:\Users\Administrator\.local\bin\uv.exe' run pytest tests/test_flyai_mcp.py -v
```

关键输出：

```text
collected 22 items
15 failed, 7 passed
AssertionError: assert Timeout(timeout=5.0) == Timeout(timeout=37)
TypeError: 'ForbiddenAuthorizedClient' object does not support the asynchronous context manager protocol
RuntimeError: FlyAI MCP tool call failed
Failed: DID NOT RAISE <class 'RuntimeError'>
AssertionError: assert True is False
```

这些失败分别证明旧实现未配置 HTTP timeout、会先为非官方 endpoint 创建授权
client、忽略 structuredContent/后续文本、未拒绝冲突载荷，并把业务失败误报为健康。

### GREEN 4：MCP 修复

```text
22 passed in 16.46s
```

### RED 5：CLI 进程树、stdout 与健康检查

命令：

```powershell
& 'C:\Users\Administrator\.local\bin\uv.exe' run pytest tests/test_flyai_cli.py -v
```

关键输出：

```text
collected 16 items
6 failed, 10 passed
RuntimeError: flyai CLI failed: Assertion failed during Node shutdown
RuntimeError: flyai CLI failed: node assertion
AttributeError: FlyAICliProvider has no attribute '_cleanup_timeout_seconds'
AssertionError: assert True is False
```

平台测试修正为直接控制 `sys.platform` 后，非 Windows 既有 `kill()` 行为通过，
Windows 用例继续因没有进程树与有限清理实现而形成有效 RED。

### GREEN 5：CLI 修复

```text
16 passed in 0.17s
```

### RED 6：复验票边界、身份与聚合字段

聚焦命令关键输出：

```text
3 failed, 3 passed, 17 deselected
AssertionError: invalid ticket boundaries must fail before search
AssertionError: assert 390 == 420
AssertionError: wrong-cabin candidate is not None
```

补充身份/序列聚焦输出：

```text
3 failed, 20 deselected
wrong-airport SELF_TRANSFER candidate is not None
wrong-cabin OFFICIAL candidate is not None
wrong-second-airport sequence candidate is not None
```

### GREEN 6：复验修复

```text
23 passed in 0.19s
```

### 审查修复最终验证

命令：

```powershell
$env:UV_CACHE_DIR='D:\董鹏超\flight-deals-mcp\.uv-cache'
& 'C:\Users\Administrator\.local\bin\uv.exe' run pytest tests/test_flyai_cli.py tests/test_flyai_mcp.py -v
& 'C:\Users\Administrator\.local\bin\uv.exe' run pytest -v
& 'C:\Users\Administrator\.local\bin\uv.exe' run ruff check src tests
& 'C:\Users\Administrator\.cache\codex-runtimes\codex-primary-runtime\dependencies\native\git\cmd\git.exe' diff --check
```

关键输出：

```text
45 passed in 17.06s
82 passed in 16.47s
All checks passed!
```

`diff --check` 退出码为 0。

### 审查修复自审

- 逐项覆盖 1 个 Critical、7 个 Important 与 3 个 Minor finding；未修改 Task 4+
  的路线生成、缓存或 server。
- 非官方 endpoint 的参数化测试在 `AsyncClient` 构造器处设置计数哨兵，证明任何
  Bearer client 创建前即失败。
- 外部边界替身只隔离子进程与 MCP 网络；命令参数、JSON 扫描、normalizer、
  复验聚合和 httpx client 生命周期均运行真实生产逻辑。
- Windows 测试不杀真实进程，仅验证 `taskkill` 的真实参数映射和第二次
  `communicate()` 的有限等待。
- 所有身份匹配使用统一 helper，OFFICIAL 与 HIDDEN_CITY 共享相同序列唯一匹配
  路径；SELF_TRANSFER 额外施加一票一段约束。
