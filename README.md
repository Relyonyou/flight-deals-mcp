# 国内低价航班路线发现 MCP

这是一个本地运行的 Python MCP Server，用来比较中国大陆境内航班方案。你可以让
支持 MCP 的 AI 客户端搜索低价路线，再在准备购买时重新核验价格和可售状态。

项目当前严格限定为：

- 中国大陆境内民航路线；
- 单程；
- 1 名成人；
- 经济舱。

它只提供两个 MCP 工具：

1. `find_flight_options`：查询直飞/官方联程基准，并尝试受约束的扩展策略；
2. `verify_flight_option`：在购买前重新查询所选方案，核对价格、可售状态、航段和链接。

本项目不会创建订单、收款、支付、出票、退改签，也不代替航空公司或售票平台的
最终页面。即使首次搜索刚完成，购买前也必须调用 `verify_flight_option`；只有外部
售票页当时显示的价格、库存和规则才是最终依据。

## 它会尝试哪些策略

- **直飞/官方联程**：低风险基准，以数据源返回的完整报价为准。
- **日期浮动**：可搜索原日期前后各 1 天。
- **同城机场**：比较同一城市不同机场的方案，注意地面交通时间和费用。
- **自拼中转**：两张彼此独立的机票，可能更便宜，但没有联程保护；前序延误、
  行李提取再托运和误机损失通常需要旅客自行承担。
- **隐藏城市**：仅在 `exploratory` 且不托运行李时显示，并固定标为高风险。航变
  可能绕过真实目的地，弃乘可能影响后续票联，航司可能重新计价，行李可能被运到
  票面终点。它不是默认推荐，也不保证更便宜或可实际使用。

任何扩展策略都只是候选。`coverage.completed`、`coverage.failed` 和
`coverage.skipped` 会说明实际完成、失败和跳过了哪些搜索；部分结果不等于覆盖了
整个市场。

## Windows PowerShell 安装

### 1. 准备环境

需要：

- Python 3.12；
- [uv](https://docs.astral.sh/uv/)；
- 使用默认 `official_cli` 模式时，还需要 Node.js、npm 和官方 FlyAI CLI。

在 PowerShell 中确认命令可用：

```powershell
python --version
uv --version
node --version
npm --version
```

进入项目目录并创建环境：

```powershell
Set-Location 'D:\projects\flight-deals-mcp'
uv sync
```

`D:\projects\flight-deals-mcp` 是示例绝对路径，请替换成你自己的项目路径。

### 2. 选择数据接入模式

#### 默认：`official_cli` 体验模式

体验模式不要求 `FLYAI_API_KEY`，但必须安装官方 FlyAI CLI：

```powershell
npm install --global '@fly-ai/flyai-cli@1.0.16'
flyai --help
$env:FLIGHT_PROVIDER_MODE = 'official_cli'
```

这是开箱默认值，所以最后一行可以省略。免 Key 是本项目在本机探测中可用的体验路径，
不是官方稳定服务承诺；其能力、额度、稳定性和返回范围可能受限。FlyAI 官方快速开始
建议配置正式 Key，以获得更充足的调用次数和更稳定的服务。安装 CLI 后请重启 MCP
客户端，确保它能从 `PATH` 找到 `flyai`/`flyai.cmd`。

Windows 上官方 CLI 有时会先输出业务成功 JSON（`status: 0`），随后在 Node.js 退出
阶段返回退出码 1。本项目会接受该成功业务载荷，同时把非零退出信息保留为警告；若
业务 `status` 不是 0，仍会按失败处理。

#### 正式接入：`direct_mcp`

标准 MCP 直连必须使用从 FlyAI 官方控制台取得的正式 Key：

```powershell
$env:FLIGHT_PROVIDER_MODE = 'direct_mcp'
$env:FLYAI_API_KEY = '替换为你的正式 Key'
$env:FLYAI_MCP_URL = 'https://flyai.open.fliggy.com/mcp'
```

没有正式 `FLYAI_API_KEY` 时，`direct_mcp` 会拒绝启动。不要从 CLI 中提取或复制私有
签名、内置凭据或未公开请求头。

### 3. 在终端试启动

```powershell
uv run flight-deals-mcp
```

这是 `stdio` Server，启动后安静等待 MCP 客户端发送协议消息是正常现象。不要在同一
终端向它输入普通聊天文字；按 `Ctrl+C` 可停止。

## MCP 客户端 stdio 配置

下面是 Codex、Claude Desktop 等客户端常见的通用 `mcpServers` JSON 结构。它是完整、
有效的 JSON；只需把两个 Windows 绝对路径替换为本机实际路径，再将该对象合并到客户
端的 MCP 配置中。JSON 中的反斜杠必须写成 `\\`。

默认 `official_cli` 体验模式：

```json
{
  "mcpServers": {
    "flight-deals": {
      "command": "C:\\Users\\YOUR_NAME\\.local\\bin\\uv.exe",
      "args": [
        "--directory",
        "D:\\projects\\flight-deals-mcp",
        "run",
        "flight-deals-mcp"
      ],
      "env": {
        "FLIGHT_PROVIDER_MODE": "official_cli"
      }
    }
  }
}
```

正式 `direct_mcp` 模式：

```json
{
  "mcpServers": {
    "flight-deals": {
      "command": "C:\\Users\\YOUR_NAME\\.local\\bin\\uv.exe",
      "args": [
        "--directory",
        "D:\\projects\\flight-deals-mcp",
        "run",
        "flight-deals-mcp"
      ],
      "env": {
        "FLIGHT_PROVIDER_MODE": "direct_mcp",
        "FLYAI_API_KEY": "替换为你的正式 Key",
        "FLYAI_MCP_URL": "https://flyai.open.fliggy.com/mcp"
      }
    }
  }
}
```

用下面的命令取得 `uv.exe` 的实际绝对路径：

```powershell
(Get-Command uv).Source
```

保存配置后完全退出并重启 MCP 客户端。客户端应只发现
`find_flight_options` 和 `verify_flight_option` 两个工具。

## 推荐使用方式

先请 AI 调用搜索工具，例如：

> 搜索 2026-08-12 北京到杭州，前后可浮动 1 天，不托运行李，最长 10 小时，
> 风险偏好 balanced。

当你选中一个 `option_id` 后，再明确要求：

> 购买前用刚才的 `search_id` 和 `option_id` 重新核验。

核验会重新访问数据源，不会把缓存中的旧价格冒充实时价格。随后仍要自行打开最新
HTTPS 购买链接，确认乘机人适用条件、航班、日期、机场、行李、退改规则和总价，再
决定是否购买。

## 数据与缓存在哪里

- 机场与候选目的地静态数据随 Python 包发布，源码位于
  `src\flight_deals_mcp\data\airports.json` 和
  `src\flight_deals_mcp\data\onward_destinations.json`。
- 搜索快照使用 SQLite，默认写到**进程工作目录**下的
  `.local\flight-deals.db`。
- 上面的配置通过 `uv --directory D:\projects\flight-deals-mcp` 固定工作目录，因此
  示例缓存位置为
  `D:\projects\flight-deals-mcp\.local\flight-deals.db`。
- 普通搜索缓存默认有效 5 分钟；过期快照只用于购买前核验时定位旧方案和比较变化，
  当前报价仍会重新查询。

缓存包含搜索条件和航班报价。它不应包含姓名、身份证、手机号或支付数据，但路线和
日期仍可能反映个人出行意图，请不要上传、提交或随意共享 `.local` 目录。

## 常见问题

### 客户端提示找不到 `uv`

运行 `(Get-Command uv).Source`，把输出的绝对路径复制到 JSON 的 `command`。确认该
文件存在，保存后重启客户端。

### 提示 `flyai CLI is not installed`

默认模式需要官方 CLI。重新执行：

```powershell
npm install --global '@fly-ai/flyai-cli@1.0.16'
Get-Command flyai
```

若 PowerShell 能找到但客户端仍找不到，请完全退出并重启客户端；必要时确认客户端
进程的 `PATH` 包含 npm 全局命令目录。

### 提示 `FLYAI_API_KEY is required`

你选择了 `direct_mcp`。请配置正式 Key；若只是本地体验，把模式改回
`official_cli` 并安装官方 CLI。

### 没有结果、只有部分策略或发生超时

先看 `coverage` 和 `warnings`。体验模式可能有额度、能力或稳定性限制；上游无结果
只表示“当前数据源未发现”，不代表市场上不存在。可以缩小日期浮动、稍后重试，或在
有正式 Key 时改用 `direct_mcp`。

### 修改配置后仍使用旧环境变量

MCP 客户端通常只在启动 Server 时读取 `env`。保存 JSON 后彻底退出客户端，再重新
打开。不要只关闭一个聊天窗口。

### SQLite 被占用或缓存异常

先停止所有正在使用本项目的 MCP Server。缓存只是短时搜索快照；需要重置时，可先
备份再删除项目下的 `.local\flight-deals.db`，下次启动会自动重建。

## 测试与构建

在项目根目录运行：

```powershell
uv run pytest -v
uv run ruff check .
uv build
```

只运行产品验收层：

```powershell
uv run pytest tests/test_acceptance.py -v
```

构建产物会出现在 `dist`。人工路线核对模板与当前执行状态见
`docs\acceptance\manual-route-matrix.md`。

## 安全与隐私

- Key 只通过环境变量或本地安全配置注入，不写入源码、测试、日志或 MCP 输出。
- 含真实 Key 的客户端配置也属于秘密，不要提交到 Git 或发给他人。
- 服务不收集乘机人身份信息，不接收支付信息，也没有下单能力。
- 购买链接必须通过 HTTPS 模型校验，但 HTTPS 不等于页面一定可靠；仍需核对域名和
  页面内容。
- 不绕过验证码、登录、限流或平台访问控制。
- 默认只使用本地 `stdio`，不监听公网端口。
- 分享日志或缓存前先检查路线、日期、链接和上游错误信息是否会暴露个人行程或凭据。
