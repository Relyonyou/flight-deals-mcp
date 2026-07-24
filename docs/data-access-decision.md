# Data Access Decision

- Selected provider: `official_cli`
- Package: `@fly-ai/flyai-cli@1.0.16`
- Tool: `search-flight`
- Current gate authentication: official CLI experience mode; no formal API Key was available.
- Current runtime behavior: `official_cli` is the default experience mode and
  `Settings.from_env()` does not require `FLYAI_API_KEY` for it. The official FlyAI CLI must
  still be installed and locally usable. Experience-mode capability, quota, coverage, and
  stability can be limited and are not a production guarantee.
- Preferred formal-Key path: keep `FLIGHT_PROVIDER_MODE=official_cli` and configure the Key
  through the supported official CLI flow:
  `flyai config set FLYAI_API_KEY <formal-key>`. FlyAI's official quick start recommends a
  formal Key for more calls and more stable service.
- Experimental direct path: `direct_mcp` requires a real `FLYAI_API_KEY` and uses the standard
  Bearer-token client implementation, but no formal Key was available to verify that path. It is
  not classified as the supported or production-accepted route.
- Passenger-count limitation: the `search_flight` schema bundled with
  `@fly-ai/flyai-cli@1.0.16` has route, date, journey, seat-class and related search fields, but
  no adult or passenger-count input. The project expresses a one-adult MVP intent and sends
  supported one-way/economy constraints; the upstream default quote's one-adult semantics still
  require purchase-page confirmation and have not been independently verified.
- Probe route: 北京→杭州, 2026-08-12, economy (`经济舱`), price ascending
- Result: the CLI emitted one JSON object with `status: 0`, `message: "success"`, and structured
  `data.itemList`. The first result was direct flight JD5908 from 北京大兴国际机场 to 杭州萧山国际机场,
  departing 07:25 and priced at CNY 350.00.
- Direct-MCP reason: no formal API Key is available in this environment, so the experimental
  standard Python MCP client's Bearer-token path was not verified.
- Windows process note: after writing the successful JSON, the CLI exited with code 1 and printed
  `Assertion failed: !(handle->flags & UV_HANDLE_CLOSING)`. This remains recorded probe evidence.
  The Task 3 adapter accepts a valid business JSON payload whose `status` is `0` even when the
  process then exits nonzero, and preserves the exit code and stderr as a warning. A nonzero
  business `status` still fails.
- End-to-end smoke evidence on 2026-07-24: an in-memory FastMCP client discovered exactly
  `find_flight_options` and `verify_flight_option`, searched 北京→杭州 for 2026-08-12 through
  the Python CLI adapter, and immediately verified the baseline. Both calls succeeded; JD5908
  was CNY 350.00 and remained available at CNY 350.00. The returned HTTPS short link produced
  a redirect chain containing the same route, date, and flight number, then required Taobao
  login. The authenticated purchase page and one-adult price applicability were not checked.
- Constraint: no CLI-embedded secret, private signature, or undocumented request header is copied.
  Python will own all business logic; Node.js is only the official data-adapter runtime.
- Acceptance status: automated MVP tests and packaging pass, and one route has partial live
  smoke evidence. The remaining 23 routes and the authenticated purchase-page checks are still
  pending. The project has not completed production acceptance.
