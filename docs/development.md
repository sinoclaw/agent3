# 开发与发布

## 本地环境

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[gateway,memory,openai,providers,browser,vision,tts,tui,acp,cognition]" \
  pytest pytest-cov ruff basedpyright
```

- Python ≥ 3.13（CI 用 3.14）
- 测试：`pytest -q`（CI 带 `--cov=agent3 --cov-fail-under=90`）
- Lint：`ruff check src tests`、`ruff format --check src tests`
- 类型：`basedpyright`（`pyproject.toml` 的 `[tool.basedpyright]`，standard 模式，0 errors 才过）
- 安全：`agent3 security scan --requirements requirements.lock.txt --fail-on high`

## 依赖锁

`requirements.lock.txt` 是全部第三方依赖的精确 pin（137 条），由 `scripts/update-lock.sh` 生成。
`tests/test_lockfile.py` 校验：pin 合法且唯一、`pyproject.toml` 的每个核心/extra 依赖都被锁且版本满足、头行版本号一致。

## pre-commit

```bash
git config core.hooksPath .githooks
```

`.githooks/pre-commit` 会跑测试、`ruff check` 与 secret scan（见脚本本身）。

## 版本号与发布

升版本要改三处（有测试兜底）：

1. `pyproject.toml` 的 `version`
2. `src/agent3/__init__.py` 的 `__version__`
3. `requirements.lock.txt` 的头行 `# agent3 x.y.z`

发版：推 tag `v*` → `.github/workflows/release.yml` 校验 `tag == pyproject == __version__` →
build sdist + wheel → 干净 venv 装 wheel 并断言 `harness2` 可导入、`agent3 --version` →
生成 `SHA256SUMS` → 建 GitHub Release。CI（`.github/workflows/ci.yml`）在每次 push 时跑
ruff / basedpyright / pytest（覆盖率门槛）/ OSV 扫描。

## 目录结构

```
src/agent3/
  core/      运行时：substrate、turn_engine、providers、security、coding_assist、lsp_client、delegate、memory…
  channels/  对外通道：gateway（IM）、chatops、control、approval、pairing、notices、web、serve、acp、a2a、tui、webhook
  tools/     工具实现：files/shell、processes、code_exec、web、browser、vision、tts、stt、video、mcp、cron、kanban、cognition
  infra/     地基：config、store、ledger、trace、convdb、obs
  cli/       子命令实现（agent/serve/bench/ops/model/skills/plugins/profile/doctor/pairing…）
  bench/     Harness² 流水线：bench、proposer、evals
tests/       单元测试（pytest）
self/        默认 harness（systemprompt.md + skills/）
evals/       评测任务集（tasks / tasks-memory）
third_party/harness2/  vendored Harness²
```

## 技术债与路线

- `TECH_DEBT.md`：刻意延后的工作（4 个 PLR0913 宽签名）
- `PLAN.md`：当前状态、验收读数、下一步候选
- `CHANGELOG.md`：逐版变更
