# Data Access Decision

- Selected provider: `official_cli`
- Package: `@fly-ai/flyai-cli@1.0.16`
- Tool: `search-flight`
- Current gate authentication: official CLI experience mode; no formal API Key was available.
- Production authentication: a formal API Key from the FlyAI console is required. The Python
  `Settings.from_env()` interface requires `FLYAI_API_KEY`, and production use of the official
  CLI must configure that key through the CLI.
- Probe route: 北京→杭州, 2026-08-12, economy (`经济舱`), price ascending
- Result: the CLI emitted one JSON object with `status: 0`, `message: "success"`, and structured
  `data.itemList`. The first result was direct flight JD5908 from 北京大兴国际机场 to 杭州萧山国际机场,
  departing 07:25 and priced at CNY 350.00.
- Direct-MCP reason: no formal API Key is available in this environment, so the standard Python
  MCP client's documented Bearer-token path was not verified.
- Windows process note: after writing the successful JSON, the CLI exited with code 1 and printed
  `Assertion failed: !(handle->flags & UV_HANDLE_CLOSING)`. This is recorded as observed evidence;
  no adapter tolerance is implemented in task 1.
- Constraint: no CLI-embedded secret, private signature, or undocumented request header is copied.
  Python will own all business logic; Node.js is only the official data-adapter runtime.
