# GitHub Open-Source Readiness Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn `flight-deals-mcp` into a GitHub-ready MIT-licensed open-source repository without changing flight-search behavior or claiming production readiness.

**Architecture:** Treat open-source readiness as a repository-presentation layer around the existing Python package. Add governance, portable documentation, package metadata, GitHub contribution surfaces, and offline CI; limit code edits to the two already-observed quality failures.

**Tech Stack:** Python 3.12, uv, pytest, Ruff, Hatchling, GitHub Actions, Markdown, YAML

## Global Constraints

- Work only in `D:\董鹏超\flight-deals-mcp`.
- Use MIT License with `Copyright (c) 2026 flight-deals-mcp contributors`.
- Keep the README primarily Chinese with a short English introduction at the top.
- Do not change MCP tool signatures, providers, search, ranking, risk, cache, or verification behavior.
- Do not claim production readiness, complete market coverage, guaranteed lowest prices, or verified one-adult pricing.
- Do not add PyPI publishing, GitHub Releases, deployment, or production secrets.
- Do not invent a maintainer name, email address, organization, GitHub username, or repository URL.
- Because `git remote -v` is empty, omit absolute `project.urls` until a real GitHub URL exists.
- Preserve the pre-existing untracked file `docs/codex-timeout-troubleshooting.md`; do not stage or commit it.
- CI must remain offline with respect to FlyAI at test time and must not require repository secrets.
- Use current official action versions verified on 2026-07-28: `actions/checkout@v6`, `actions/setup-python@v6`, and `astral-sh/setup-uv` pinned to the `v8.1.0` commit (`08807647e7069bb48b6ef5acd8ec9567f424441b`).

---

## File Map

- `LICENSE`: authoritative MIT license text.
- `CONTRIBUTING.md`: contributor setup, workflow, tests, documentation, and sensitive-data rules.
- `SECURITY.md`: supported-version statement and private vulnerability reporting.
- `CODE_OF_CONDUCT.md`: Contributor Covenant 2.1 community behavior policy.
- `.github/ISSUE_TEMPLATE/bug_report.yml`: structured, secret-safe bug reports.
- `.github/ISSUE_TEMPLATE/feature_request.yml`: structured feature proposals.
- `.github/ISSUE_TEMPLATE/config.yml`: disables blank issues and points security reports to the policy.
- `.github/PULL_REQUEST_TEMPLATE.md`: contributor verification checklist.
- `.github/workflows/ci.yml`: Windows/Linux lint, test, and package build.
- `README.md`: public landing page and portable installation/configuration guide.
- `pyproject.toml`: public package metadata, license, keywords, and classifiers.
- `scripts/smoke_retry_baseline.py`: remove one unused import only.
- `docs/acceptance/manual-route-matrix.md`: restore the explicit pending-manual-acceptance phrase.
- `tests/test_acceptance.py`: repository-readiness contract tests.

---

### Task 1: Restore a Green Local Quality Baseline

**Files:**
- Modify: `scripts/smoke_retry_baseline.py:7`
- Modify: `docs/acceptance/manual-route-matrix.md:5-12`
- Test: `tests/test_acceptance.py:115-132`

**Interfaces:**
- Consumes: existing Ruff configuration and acceptance documentation assertions.
- Produces: a repository where the existing 250 tests and Ruff checks pass before open-source files are added.

- [ ] **Step 1: Re-run the two focused failures**

Run:

```powershell
uv run pytest tests/test_acceptance.py::test_docs_mark_manual_acceptance_pending_and_provider_paths_accurately -v
uv run ruff check scripts/smoke_retry_baseline.py
```

Expected: the acceptance test fails because `人工验收仍待执行` is absent; Ruff reports unused import `sys`.

- [ ] **Step 2: Fix the documentation contract**

In `docs/acceptance/manual-route-matrix.md`, add this exact sentence in the current-status section without changing the recorded 24/24 baseline smoke result:

```markdown
登录后购买页、单成人价格适用性与扩展策略的人工验收仍待执行。
```

- [ ] **Step 3: Remove the unused import**

Delete only this line from `scripts/smoke_retry_baseline.py`:

```python
import sys
```

- [ ] **Step 4: Verify the focused fixes**

Run:

```powershell
uv run pytest tests/test_acceptance.py::test_docs_mark_manual_acceptance_pending_and_provider_paths_accurately -v
uv run ruff check scripts/smoke_retry_baseline.py
```

Expected: both commands pass.

- [ ] **Step 5: Verify the full pre-open-source baseline**

Run:

```powershell
uv run pytest -q
uv run ruff check .
```

Expected: 250 tests pass and Ruff reports no errors.

- [ ] **Step 6: Commit the baseline repair**

```powershell
git add -- scripts/smoke_retry_baseline.py docs/acceptance/manual-route-matrix.md
git commit -m "fix: restore green project quality baseline"
```

Confirm `docs/codex-timeout-troubleshooting.md` remains untracked.

---

### Task 2: Add the License and Community Policies

**Files:**
- Create: `LICENSE`
- Create: `CONTRIBUTING.md`
- Create: `SECURITY.md`
- Create: `CODE_OF_CONDUCT.md`
- Modify: `tests/test_acceptance.py`

**Interfaces:**
- Consumes: test/build commands documented in `README.md` and constraints in the approved design.
- Produces: public legal terms and contributor/security/community policies referenced by later README and GitHub templates.

- [ ] **Step 1: Add failing repository-governance tests**

Append a test to `tests/test_acceptance.py`:

```python
def test_open_source_governance_files_are_present_and_safe():
    license_text = (PROJECT_ROOT / "LICENSE").read_text(encoding="utf-8")
    contributing = (PROJECT_ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    security = (PROJECT_ROOT / "SECURITY.md").read_text(encoding="utf-8")
    conduct = (PROJECT_ROOT / "CODE_OF_CONDUCT.md").read_text(encoding="utf-8")

    assert "MIT License" in license_text
    assert "Copyright (c) 2026 flight-deals-mcp contributors" in license_text
    assert "uv run pytest -q" in contributing
    assert "uv run ruff check ." in contributing
    assert "GitHub Security Advisory" in security
    assert "不要在公开 Issue" in security
    assert "Contributor Covenant" in conduct
    assert "2.1" in conduct
```

- [ ] **Step 2: Run the new test and confirm it fails**

Run:

```powershell
uv run pytest tests/test_acceptance.py::test_open_source_governance_files_are_present_and_safe -v
```

Expected: FAIL because `LICENSE` does not exist.

- [ ] **Step 3: Add the MIT license**

Create `LICENSE` with the standard MIT License text, using:

```text
Copyright (c) 2026 flight-deals-mcp contributors
```

Do not add a personal name or organization.

- [ ] **Step 4: Add the contributor guide**

Create `CONTRIBUTING.md` with these exact sections:

```markdown
# 贡献指南

## 开始之前
## 开发环境
## 提交变更
## 测试与构建
## 文档与兼容性
## 安全与隐私
## Pull Request 检查清单
```

The guide must:

- require Python 3.12 and uv;
- use `uv sync --dev`, `uv run pytest -q`, `uv run ruff check .`, and `uv build`;
- state that live FlyAI smoke tests are opt-in and not part of ordinary CI;
- prohibit committing API keys, `.local`, caches, personal itinerary data, or unredacted logs;
- require behavior changes to include tests and user-facing changes to update README/docs;
- remind contributors not to weaken hidden-city and self-transfer warnings.

- [ ] **Step 5: Add the security policy**

Create `SECURITY.md` with these sections:

```markdown
# 安全政策

## 支持范围
## 报告安全问题
## 请勿提交的内容
## 响应范围
```

State that only the latest `0.x` revision is supported, reports should use a private GitHub Security Advisory, and users must not post credentials, cache databases, identity data, payment data, or unredacted itinerary logs in public issues. Do not promise a response SLA.

- [ ] **Step 6: Add Contributor Covenant 2.1**

Create `CODE_OF_CONDUCT.md` from Contributor Covenant version 2.1. Keep its standard behavioral rules and enforcement ladder. In the enforcement contact section, direct users to repository maintainers through GitHub private reporting channels; do not insert an email address.

- [ ] **Step 7: Verify governance files**

Run:

```powershell
uv run pytest tests/test_acceptance.py::test_open_source_governance_files_are_present_and_safe -v
uv run ruff check .
```

Expected: both commands pass.

- [ ] **Step 8: Commit governance files**

```powershell
git add -- LICENSE CONTRIBUTING.md SECURITY.md CODE_OF_CONDUCT.md tests/test_acceptance.py
git commit -m "docs: add open-source governance policies"
```

---

### Task 3: Make the README and Package Metadata Portable

**Files:**
- Modify: `README.md`
- Modify: `pyproject.toml`
- Modify: `tests/test_acceptance.py`

**Interfaces:**
- Consumes: governance files from Task 2 and the existing installation/provider documentation.
- Produces: the GitHub landing page and metadata packaged into wheel/sdist.

- [ ] **Step 1: Add failing portability and metadata tests**

Append to `tests/test_acceptance.py`:

```python
def test_readme_is_portable_and_links_open_source_policies():
    readme = (PROJECT_ROOT / "README.md").read_text(encoding="utf-8")

    assert "A local MCP server for discovering" in readme
    assert "D:\\董鹏超\\flight-deals-mcp" not in readme
    assert "C:\\Users\\Administrator" not in readme
    assert "[MIT License](LICENSE)" in readme
    assert "[贡献指南](CONTRIBUTING.md)" in readme
    assert "[安全政策](SECURITY.md)" in readme


def test_pyproject_exposes_public_package_metadata():
    project = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]

    assert project["readme"] == "README.md"
    assert project["license"] == {"file": "LICENSE"}
    assert "mcp" in project["keywords"]
    assert "Programming Language :: Python :: 3.12" in project["classifiers"]
    assert "License :: OSI Approved :: MIT License" in project["classifiers"]
    assert "urls" not in project
```

- [ ] **Step 2: Run the new tests and confirm they fail**

Run:

```powershell
uv run pytest tests/test_acceptance.py::test_readme_is_portable_and_links_open_source_policies tests/test_acceptance.py::test_pyproject_exposes_public_package_metadata -v
```

Expected: FAIL because the English introduction and package metadata are absent.

- [ ] **Step 3: Restructure the README landing section**

At the top of `README.md`, retain the Chinese title and add:

```markdown
> A local MCP server for discovering and re-verifying domestic flight options in mainland China.

> [!WARNING]
> 本项目仍是 MVP，尚未通过生产验收。报价、库存、乘客适用性和票规必须在购买前重新核验。
```

Then add a compact navigation block linking to:

- 功能与限制
- 快速开始
- MCP 客户端配置
- 使用方式
- 测试与构建
- 安全与隐私
- 贡献与许可证

Keep the existing detailed limitations and strategy-risk text.

- [ ] **Step 4: Replace machine-specific setup paths**

Make these replacements throughout `README.md`:

- replace `Set-Location 'D:\董鹏超\flight-deals-mcp'` with `Set-Location '<project-dir>'`;
- replace hard-coded `uv.exe` paths with instructions to run `(Get-Command uv).Source`;
- use `args = ["--directory", '<project-dir>', "run", "flight-deals-mcp"]` in Codex examples;
- use `cwd = '<project-dir>'` in TOML;
- describe cache location as `<project-dir>\.local\flight-deals.db`;
- remove sentences presenting the current developer machine paths as copyable defaults.

Retain the warning that Windows MCP subprocesses must resolve `uv.exe`, `node.exe`, and `flyai.cmd`.

- [ ] **Step 5: Add contribution and license links**

Add a final section:

```markdown
## 贡献与许可证

欢迎通过 Issue 和 Pull Request 改进项目。提交前请阅读[贡献指南](CONTRIBUTING.md)；
安全问题请按[安全政策](SECURITY.md)私下报告，并遵守
[社区行为准则](CODE_OF_CONDUCT.md)。

本项目采用 [MIT License](LICENSE)。
```

- [ ] **Step 6: Add package metadata**

Under `[project]` in `pyproject.toml`, add:

```toml
readme = "README.md"
license = { file = "LICENSE" }
keywords = ["mcp", "flight-search", "travel", "china", "fastmcp"]
classifiers = [
  "Development Status :: 3 - Alpha",
  "License :: OSI Approved :: MIT License",
  "Operating System :: OS Independent",
  "Programming Language :: Python :: 3",
  "Programming Language :: Python :: 3.12",
  "Topic :: Internet",
]
```

Do not add `authors` or `[project.urls]` because no verified maintainer identity or Git remote exists.

- [ ] **Step 7: Verify README and metadata**

Run:

```powershell
uv run pytest tests/test_acceptance.py::test_readme_is_portable_and_links_open_source_policies tests/test_acceptance.py::test_pyproject_exposes_public_package_metadata -v
uv run ruff check .
uv build
```

Expected: tests and Ruff pass; wheel and sdist build successfully.

- [ ] **Step 8: Commit portable public documentation**

```powershell
git add -- README.md pyproject.toml tests/test_acceptance.py
git commit -m "docs: prepare portable public project metadata"
```

---

### Task 4: Add GitHub Issue and Pull Request Templates

**Files:**
- Create: `.github/ISSUE_TEMPLATE/bug_report.yml`
- Create: `.github/ISSUE_TEMPLATE/feature_request.yml`
- Create: `.github/ISSUE_TEMPLATE/config.yml`
- Create: `.github/PULL_REQUEST_TEMPLATE.md`
- Modify: `tests/test_acceptance.py`

**Interfaces:**
- Consumes: `SECURITY.md` and `CONTRIBUTING.md`.
- Produces: structured GitHub contribution entry points that do not solicit secrets.

- [ ] **Step 1: Add a failing template contract test**

Append:

```python
def test_github_templates_exist_and_warn_against_sensitive_data():
    bug = (
        PROJECT_ROOT / ".github" / "ISSUE_TEMPLATE" / "bug_report.yml"
    ).read_text(encoding="utf-8")
    feature = (
        PROJECT_ROOT / ".github" / "ISSUE_TEMPLATE" / "feature_request.yml"
    ).read_text(encoding="utf-8")
    config = (
        PROJECT_ROOT / ".github" / "ISSUE_TEMPLATE" / "config.yml"
    ).read_text(encoding="utf-8")
    pull_request = (
        PROJECT_ROOT / ".github" / "PULL_REQUEST_TEMPLATE.md"
    ).read_text(encoding="utf-8")

    assert "不要提交 API Key" in bug
    assert "provider" in bug
    assert "风险" in feature
    assert "blank_issues_enabled: false" in config
    assert "SECURITY.md" in config
    assert "uv run pytest -q" in pull_request
    assert "uv run ruff check ." in pull_request
```

- [ ] **Step 2: Run the test and confirm it fails**

Run:

```powershell
uv run pytest tests/test_acceptance.py::test_github_templates_exist_and_warn_against_sensitive_data -v
```

Expected: FAIL because the template files do not exist.

- [ ] **Step 3: Create the bug-report form**

Create `.github/ISSUE_TEMPLATE/bug_report.yml` with:

- `name: Bug report`;
- a description warning that the project is an MVP;
- required fields for problem summary, reproduction, expected behavior, OS, Python, uv, Node.js, FlyAI CLI, MCP client, and provider mode;
- an optional redacted-log field;
- a required checkbox containing the exact phrase `不要提交 API Key`;
- a second checkbox confirming `.local` databases, identity/payment data, and private itinerary data were removed.

- [ ] **Step 4: Create the feature-request form**

Create `.github/ISSUE_TEMPLATE/feature_request.yml` with required fields for use case, proposed behavior, alternatives, compatibility impact, and risk impact. Explicitly ask whether the proposal affects hidden-city, self-transfer, verification, privacy, or upstream access controls.

- [ ] **Step 5: Configure issue routing**

Create `.github/ISSUE_TEMPLATE/config.yml`:

```yaml
blank_issues_enabled: false
contact_links:
  - name: 安全问题
    url: ../../security/advisories/new
    about: 请按 SECURITY.md 私下报告漏洞，不要创建公开 Issue。
```

- [ ] **Step 6: Create the PR template**

Create `.github/PULL_REQUEST_TEMPLATE.md` with:

- summary and motivation;
- change type;
- risk/compatibility section;
- tests run;
- documentation impact;
- checkboxes for `uv run pytest -q`, `uv run ruff check .`, no secrets/personal data, and preserved safety warnings.

- [ ] **Step 7: Verify and commit templates**

Run:

```powershell
uv run pytest tests/test_acceptance.py::test_github_templates_exist_and_warn_against_sensitive_data -v
git diff --check
```

Expected: test passes and no whitespace errors.

Commit:

```powershell
git add -- .github/ISSUE_TEMPLATE .github/PULL_REQUEST_TEMPLATE.md tests/test_acceptance.py
git commit -m "docs: add GitHub contribution templates"
```

---

### Task 5: Add Offline Cross-Platform GitHub Actions CI

**Files:**
- Create: `.github/workflows/ci.yml`
- Modify: `tests/test_acceptance.py`

**Interfaces:**
- Consumes: the locked uv environment and commands made green by Tasks 1–3.
- Produces: a no-secret Windows/Linux CI quality gate for pushes and pull requests.

- [ ] **Step 1: Add a failing workflow contract test**

Append:

```python
def test_ci_runs_cross_platform_checks_without_secrets():
    workflow = (PROJECT_ROOT / ".github" / "workflows" / "ci.yml").read_text(
        encoding="utf-8"
    )

    assert "ubuntu-latest" in workflow
    assert "windows-latest" in workflow
    assert "actions/checkout@v6" in workflow
    assert "actions/setup-python@v6" in workflow
    assert (
        "astral-sh/setup-uv@08807647e7069bb48b6ef5acd8ec9567f424441b"
        in workflow
    )
    assert 'python-version: "3.12"' in workflow
    assert "uv sync --locked --dev" in workflow
    assert "uv run ruff check ." in workflow
    assert "uv run pytest -q" in workflow
    assert "uv build" in workflow
    assert "secrets." not in workflow
    assert "FLYAI_API_KEY" not in workflow
```

- [ ] **Step 2: Run the test and confirm it fails**

Run:

```powershell
uv run pytest tests/test_acceptance.py::test_ci_runs_cross_platform_checks_without_secrets -v
```

Expected: FAIL because `.github/workflows/ci.yml` does not exist.

- [ ] **Step 3: Create the CI workflow**

Create `.github/workflows/ci.yml`:

```yaml
name: CI

on:
  push:
  pull_request:

permissions:
  contents: read

jobs:
  quality:
    name: ${{ matrix.os }} / Python 3.12
    runs-on: ${{ matrix.os }}
    strategy:
      fail-fast: false
      matrix:
        os:
          - ubuntu-latest
          - windows-latest
    steps:
      - name: Check out repository
        uses: actions/checkout@v6
      - name: Set up Python
        uses: actions/setup-python@v6
        with:
          python-version: "3.12"
      - name: Install uv
        uses: astral-sh/setup-uv@08807647e7069bb48b6ef5acd8ec9567f424441b # v8.1.0
        with:
          enable-cache: true
      - name: Install locked dependencies
        run: uv sync --locked --dev
      - name: Lint
        run: uv run ruff check .
      - name: Test
        run: uv run pytest -q
      - name: Build distributions
        run: uv build
```

- [ ] **Step 4: Verify workflow contract and local quality**

Run:

```powershell
uv run pytest tests/test_acceptance.py::test_ci_runs_cross_platform_checks_without_secrets -v
uv run pytest -q
uv run ruff check .
git diff --check
```

Expected: all commands pass. No live FlyAI request is made.

- [ ] **Step 5: Commit CI**

```powershell
git add -- .github/workflows/ci.yml tests/test_acceptance.py
git commit -m "ci: add cross-platform quality workflow"
```

---

### Task 6: Validate Distribution Contents and Public-Repository Hygiene

**Files:**
- Modify only if verification exposes a packaging leak: `.gitignore` or `pyproject.toml`
- Do not stage: `docs/codex-timeout-troubleshooting.md`

**Interfaces:**
- Consumes: every deliverable from Tasks 1–5.
- Produces: verified GitHub-ready source state and clean Python distributions.

- [ ] **Step 1: Run the complete quality gate**

```powershell
uv run pytest -q
uv run ruff check .
uv build
git diff --check
```

Expected: all commands pass.

- [ ] **Step 2: Inspect wheel contents**

Run:

```powershell
uv run python -c "import zipfile; p='dist/flight_deals_mcp-0.1.0-py3-none-any.whl'; names=zipfile.ZipFile(p).namelist(); print('\n'.join(names)); forbidden=[n for n in names if '.local' in n or n.endswith('.db') or 'HANDOFF' in n or 'codex-timeout' in n]; assert not forbidden, forbidden"
```

Expected: only package modules/data and distribution metadata; no forbidden entries.

- [ ] **Step 3: Inspect sdist contents**

Run:

```powershell
uv run python -c "import tarfile; p='dist/flight_deals_mcp-0.1.0.tar.gz'; names=tarfile.open(p).getnames(); print('\n'.join(names)); forbidden=[n for n in names if '/.local/' in n or n.endswith('.db') or n.endswith('/HANDOFF.md') or 'codex-timeout-troubleshooting' in n]; assert not forbidden, forbidden"
```

Expected: source/package metadata only; no caches, handoff file, or untracked timeout document.

- [ ] **Step 4: Scan tracked content for machine paths and credential-like values**

Run:

```powershell
git grep -n -E 'D:\\董鹏超\\flight-deals-mcp|C:\\Users\\Administrator' -- ':!docs/superpowers/**'
git grep -n -E 'Bearer [A-Za-z0-9._-]{12,}|FLYAI_API_KEY *= *[^<替换从"]' -- ':!uv.lock'
```

Expected: no machine-specific path outside historical Superpowers specs/plans; no real credential. Review any match manually rather than deleting safe placeholders blindly.

- [ ] **Step 5: Verify repository status and commit only necessary hygiene fixes**

Run:

```powershell
git status --short
```

Expected:

- all planned files are committed;
- `docs/codex-timeout-troubleshooting.md` remains the only pre-existing untracked file;
- `dist`, `.local`, caches, and virtual environments are ignored.

If Step 2–4 required `.gitignore` or packaging metadata corrections, commit only those exact files:

```powershell
git add -- .gitignore pyproject.toml
git commit -m "chore: harden public repository packaging"
```

If no correction was required, do not create an empty commit.

- [ ] **Step 6: Record the final evidence**

Capture for the handoff:

- total passing tests;
- Ruff result;
- build artifact names;
- wheel/sdist leak-check result;
- final `git status --short`;
- commit list created by this implementation.

Do not claim GitHub Actions itself passed until the repository is pushed and the hosted workflow runs.

---

## Plan Self-Review

- Every approved design requirement maps to Tasks 1–6.
- No task changes flight-search behavior or introduces a runtime dependency.
- Governance, README, package metadata, GitHub templates, CI, and package-content checks are independently reviewable.
- The plan contains no unknown repository URL, maintainer identity, email, PyPI publish step, or required secret.
- The pre-existing untracked timeout document is explicitly protected in every staging-sensitive phase.
- Each changed behavior has an acceptance test written before the file is created or modified.
