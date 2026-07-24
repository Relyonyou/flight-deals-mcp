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
