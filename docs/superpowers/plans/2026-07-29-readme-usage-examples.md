# README Usage Examples Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Expand the README with copyable natural-language and MCP JSON examples while preserving portable path placeholders and the project's purchase-verification safety boundary.

**Architecture:** Keep all user-facing examples in the existing `README.md` “推荐使用方式” section. Extend the existing acceptance tests so every JSON fence remains parseable, the tool examples match the public MCP signatures, and machine-specific project paths cannot return.

**Tech Stack:** Markdown, JSON, Python 3.12, pytest, standard-library `json` and `tomllib`

## Global Constraints

- Use `<MCP存放路径>` for the local project directory; do not restore `D:\董鹏超\flight-deals-mcp`.
- Show both natural-language prompts and JSON parameter objects.
- JSON examples contain tool arguments only, not fabricated JSON-RPC envelopes.
- Use illustrative `search_id` and `option_id`; do not claim that example prices, inventory, or links are current.
- Keep the required sequence: `find_flight_options` first, then `verify_flight_option` before purchase.
- Preserve complete hidden-city risk guidance and state that hidden-city options are incompatible with checked baggage.
- Do not modify application code or MCP behavior.

---

### Task 1: Add portable, validated README usage examples

**Files:**
- Modify: `README.md:74-82`
- Modify: `README.md:216-230`
- Modify: `README.md:236-239`
- Modify: `tests/test_acceptance.py:94-116`

**Interfaces:**
- Consumes: `find_flight_options(origin_city, destination_city, departure_date, date_flex_days=0, checked_baggage=False, max_duration_hours=12, risk_preference="conservative")`
- Consumes: `verify_flight_option(search_id, option_id)`
- Produces: copyable Markdown prompts and valid JSON argument objects documenting those two interfaces

- [ ] **Step 1: Record the current portable-path acceptance failure**

Run:

```powershell
uv run pytest tests/test_acceptance.py::test_readme_has_valid_codex_toml_with_real_paths_and_safe_timeouts -q
```

Expected: FAIL because `README.md` now uses `<MCP存放路径>` while the old test still expects `D:\董鹏超\flight-deals-mcp`.

- [ ] **Step 2: Update the path and JSON-fence acceptance tests**

Replace the old path-specific README test with:

```python
def test_readme_has_valid_codex_toml_with_portable_paths_and_safe_timeouts():
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    blocks = _fenced_blocks(readme, "toml")

    assert len(blocks) == 1
    config = tomllib.loads(blocks[0])
    server = config["mcp_servers"]["flight-deals"]
    assert server["command"] == r"C:\Users\Administrator\.local\bin\uv.exe"
    assert server["cwd"] == "<MCP存放路径>"
    assert server["args"] == ["run", "flight-deals-mcp"]
    assert server["startup_timeout_sec"] > 60
    assert server["tool_timeout_sec"] > 60
    assert server["env"] == {"FLIGHT_PROVIDER_MODE": "official_cli"}
    assert r"D:\董鹏超\flight-deals-mcp" not in readme
```

Replace the generic JSON test with:

```python
def test_readme_json_examples_are_valid_and_generic_config_is_not_codex_config():
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    payloads = [json.loads(block) for block in _fenced_blocks(readme, "json")]
    generic_configs = [payload for payload in payloads if "mcpServers" in payload]

    assert len(generic_configs) == 1
    assert "Codex 不使用上述 JSON" in readme
```

Add a focused example-schema test:

```python
def test_readme_documents_search_and_verification_tool_arguments():
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")
    payloads = [json.loads(block) for block in _fenced_blocks(readme, "json")]
    search_fields = {
        "origin_city",
        "destination_city",
        "departure_date",
        "date_flex_days",
        "checked_baggage",
        "max_duration_hours",
        "risk_preference",
    }

    search_example = next(payload for payload in payloads if set(payload) == search_fields)
    verify_example = next(
        payload
        for payload in payloads
        if set(payload) == {"search_id", "option_id"}
    )

    assert search_example == {
        "origin_city": "北京",
        "destination_city": "广州",
        "departure_date": "2026-08-05",
        "date_flex_days": 0,
        "checked_baggage": False,
        "max_duration_hours": 12,
        "risk_preference": "balanced",
    }
    assert verify_example == {
        "search_id": "search_demo_20260805",
        "option_id": "option_demo_001",
    }
    assert "示意 ID" in readme
    assert "隐藏城市方案" in readme
    assert "不适合托运行李" in readme
```

- [ ] **Step 3: Run the focused tests to verify the new example test fails**

Run:

```powershell
uv run pytest tests/test_acceptance.py -k "readme" -q
```

Expected: the portable TOML and generic JSON tests pass; `test_readme_documents_search_and_verification_tool_arguments` fails because the tool-argument JSON examples do not exist yet.

- [ ] **Step 4: Expand the README “推荐使用方式” section**

Replace the short existing example with these subsections:

````markdown
### 自然语言搜索示例

固定日期、不托运行李、最长 12 小时，使用平衡风险偏好：

> 用 flight-deals 搜 2026-08-05 北京到广州，日期不要浮动，不托运行李，
> 最长 12 小时，风险偏好 balanced。

允许日期前后浮动一天：

> 用 flight-deals 搜 2026-08-05 北京到广州，前后可浮动 1 天，不托运行李，
> 最长 12 小时，风险偏好 balanced。

需要托运行李：

> 用 flight-deals 搜 2026-08-05 北京到广州，日期不要浮动，需要托运行李，
> 最长 12 小时，风险偏好 conservative。

`conservative` 优先低风险基准方案，`balanced` 会在价格与风险间折中，
`exploratory` 才会考虑隐藏城市等高风险候选。隐藏城市方案不适合托运行李，
并且必须完整阅读结果中的风险提示。

### MCP 工具参数示例

调用 `find_flight_options` 时，参数对象示例如下：

```json
{
  "origin_city": "北京",
  "destination_city": "广州",
  "departure_date": "2026-08-05",
  "date_flex_days": 0,
  "checked_baggage": false,
  "max_duration_hours": 12,
  "risk_preference": "balanced"
}
```

结果中的 `search_id` 标识本次搜索，`option_id` 标识其中一个候选方案。
`coverage` 说明哪些策略已完成、失败或跳过，`warnings` 包含超时、数据范围和
风险提示。部分策略超时不一定表示整个搜索失败；应以已完成的覆盖范围和候选结果为准。

### 购买前核验示例

选定候选方案后，先明确要求客户端重新核验：

> 购买前用刚才的 search_id 和 option_id 重新核验价格、库存与航段。

调用 `verify_flight_option` 时，参数对象示例如下：

```json
{
  "search_id": "search_demo_20260805",
  "option_id": "option_demo_001"
}
```

以上两个值是示意 ID，实际调用必须使用 `find_flight_options` 返回的值。
核验会重新访问数据源，不会把缓存旧价当作实时价格。核验后仍需打开最新 HTTPS
购买链接，确认航班、日期、机场、经济舱、行李、退改规则和适用于 1 名成人的总价。
示例不代表当前价格、库存或链接有效。
````

- [ ] **Step 5: Run README acceptance tests**

Run:

```powershell
uv run pytest tests/test_acceptance.py -k "readme" -q
```

Expected: all selected README tests PASS.

- [ ] **Step 6: Run full verification**

Run:

```powershell
uv run pytest -q
uv run ruff check .
git diff --check
```

Expected: all tests pass, Ruff reports no errors, and `git diff --check` exits 0.

- [ ] **Step 7: Review scope and commit**

Run:

```powershell
git diff -- README.md tests/test_acceptance.py
git status --short
```

Confirm that `docs/codex-timeout-troubleshooting.md` remains untracked and unstaged. Then commit only the intended README and acceptance-test changes:

```powershell
git add -- README.md tests/test_acceptance.py
git commit -m "docs: add flight search usage examples"
```
