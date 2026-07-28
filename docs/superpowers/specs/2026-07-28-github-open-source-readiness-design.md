# GitHub 开源发布准备设计

## 目标

将 `flight-deals-mcp` 整理为可公开发布、可持续接受贡献的 GitHub 开源项目，同时保持
现有航班搜索业务逻辑、风险模型、缓存行为和 MCP 工具接口不变。

项目采用 MIT License。README 以中文为主，顶部提供简短英文简介，方便国际用户快速
理解项目用途。此次工作只面向 GitHub 开源发布，不包含 PyPI 自动发布。

## 当前基线

- 项目使用 Python 3.12、FastMCP、uv、pytest 和 Ruff。
- `uv build` 已成功生成 wheel 和 sdist。
- 测试当前为 249 项通过、1 项失败；失败原因是验收文档措辞与测试断言不一致。
- Ruff 当前有 1 个错误：`scripts/smoke_retry_baseline.py` 存在未使用的 `sys` 导入。
- 未发现真实 API Key；现有匹配项均为文档占位符或测试假值。
- 仓库缺少许可证、贡献指南、安全政策、行为准则、GitHub 模板和 CI。
- `pyproject.toml` 缺少面向公开分发的 README、许可证、关键词、分类器和项目链接。
- README 包含当前开发机器的绝对路径，不适合直接公开复用。
- `docs/codex-timeout-troubleshooting.md` 是已有未跟踪文件，实施时必须保留且不得误提交。

## 发布定位

项目公开定位为“中国大陆境内航班方案发现 MCP Server 的 MVP”。文档必须明确：

- 支持单程、1 名成人意图、经济舱和有限城市集合；
- 上游 CLI 不提供乘客人数参数，最终价格必须在购买页确认；
- 搜索结果不是订单、库存承诺或生产级票务服务；
- 购买前必须调用 `verify_flight_option`；
- 隐藏城市、自拼中转等策略存在明确风险；
- 当前尚未通过生产验收。

英文内容仅承担项目摘要和导航作用，不维护一份与中文 README 重复的完整英文文档，
避免双语内容长期漂移。

## 仓库治理文件

新增以下文件：

- `LICENSE`：标准 MIT License，版权年份使用 2026，版权主体使用项目贡献者的中性表述。
- `CONTRIBUTING.md`：说明开发环境、分支与提交要求、测试命令、文档要求和敏感信息规则。
- `SECURITY.md`：说明支持版本、安全问题报告方式和禁止公开披露凭据的要求；不虚构邮箱，
  使用 GitHub Security Advisory 作为首选私密报告渠道。
- `CODE_OF_CONDUCT.md`：采用 Contributor Covenant 2.1，并使用仓库维护者渠道处理问题，
  不填写未经确认的私人联系方式。
- `.github/ISSUE_TEMPLATE/bug_report.yml`：收集操作系统、Python/uv/Node/FlyAI CLI 版本、
  provider 模式、复现步骤和已脱敏日志。
- `.github/ISSUE_TEMPLATE/feature_request.yml`：收集使用场景、期望行为、风险影响与替代方案。
- `.github/ISSUE_TEMPLATE/config.yml`：关闭空白 Issue，并提供安全报告指引。
- `.github/PULL_REQUEST_TEMPLATE.md`：要求说明变更、测试、风险与文档影响。

模板不得诱导用户提交 API Key、缓存数据库、身份信息或未脱敏行程日志。

## README 与安装体验

README 保留当前详细风险说明，并进行以下整理：

1. 顶部增加英文一句话简介、状态提示和主要能力摘要。
2. 增加目录与快速开始，使首次使用者能在较短路径内完成安装。
3. 把 `D:\董鹏超\flight-deals-mcp`、`C:\Users\Administrator\...` 等本机路径替换为
   `<project-dir>`、`(Get-Command uv).Source` 或相对路径示例。
4. Codex 配置展示可移植写法，并明确 Windows MCP 子进程需要可解析
   `uv.exe`、`node.exe` 和 `flyai.cmd`。
5. 保留正式 Key 推荐路径、无 Key 体验限制、`direct_mcp` 实验状态、购买前核验、安全
   与隐私说明。
6. 增加许可证、贡献、安全报告和项目状态入口。

README 不添加未经验证的“生产可用”“全市场最低价”或“覆盖全部航线”等宣传。

## Python 包元数据

在 `pyproject.toml` 中增加：

- `readme = "README.md"`；
- `license = { file = "LICENSE" }`；
- 面向 MCP、航班搜索和中国国内航线的关键词；
- Python 3、MIT、操作系统无关和开发状态分类器；
- `project.urls` 中的 Homepage、Repository、Issues 和 Documentation。

项目 URL 必须在实施前从现有 Git remote 或用户确认的信息中取得；不得猜测 GitHub
用户名或仓库地址。若仍无 remote，则只加入能够使用相对仓库语义的文档内容，暂缓
无法确定的绝对 URL。

不添加未经确认的个人姓名、邮箱或组织归属。

## GitHub Actions

新增 `.github/workflows/ci.yml`：

- 触发条件：推送和 Pull Request；
- 系统矩阵：`ubuntu-latest`、`windows-latest`；
- Python：3.12；
- 使用官方 Python setup action 和 uv setup action；
- 安装锁定依赖；
- 运行 `uv run ruff check .`；
- 运行 `uv run pytest -q`；
- 运行 `uv build`；
- 不调用真实 FlyAI 服务，不需要任何 Secret；
- 不上传本地缓存数据库或真实搜索结果。

CI 不负责 PyPI 发布、GitHub Release 或生产部署。

## 质量修复

仅处理当前已确认的两项质量问题：

- 删除 `scripts/smoke_retry_baseline.py` 中未使用的 `sys` 导入；
- 统一 `docs/acceptance/manual-route-matrix.md` 与
  `tests/test_acceptance.py` 对“人工验收仍待执行”的表述。

不借机重构搜索、provider、排序、风险或缓存模块。

## 验证与验收

实施完成后必须满足：

1. `uv run pytest -q` 全部通过；
2. `uv run ruff check .` 无错误；
3. `uv build` 成功；
4. 检查 wheel 和 sdist 文件列表，确认不包含 `.local`、缓存数据库、密钥、个人配置、
   本机绝对路径文件或开发交接材料；
5. README 中不再把当前机器绝对路径作为可复制的默认安装路径；
6. GitHub Actions YAML 可解析，且不引用未配置的 Secret；
7. `git diff --check` 无空白错误；
8. 实施提交不得包含已有未跟踪文件 `docs/codex-timeout-troubleshooting.md`，除非用户之后
   明确要求纳入。

## 非目标

- 不修改 MCP 工具签名；
- 不改变搜索算法、风险偏好、排名和核验语义；
- 不提升或伪造生产验收状态；
- 不自动发布 PyPI；
- 不创建 GitHub 仓库、推送远端或发布 Release；
- 不引入外部运行时服务或新的生产依赖。
