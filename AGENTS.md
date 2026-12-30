# AGENTS.md — agent³ 仓库约束（人类和 agent 都必须遵守）

> 这个仓库里也会住着 **agent³ 自己**（通过 `execute` / `write_file` / A2A 自修改）。
> 下面的规则是硬门禁：**改完必须跑测试，测试不过不许提交**。

## 1. 动手前
- `git status` 必须干净（有未提交改动先说明/提交，不要混改）。
- 先读 `README.md`（功能与实测口径）和本文件。
- 运行基线测试，确认起点是绿的：
  ```bash
  env -u PYTHONPATH /data/envs/agent3/bin/python -m pytest -q tests
  ```
  （`tests/conftest.py` 已把 `src/` 与 `third_party/harness2` 加进 `sys.path`；`pip`/`python` 必须 `env -u PYTHONPATH`，否则会被宿主的 PYTHONPATH 污染。）

## 2. 改动流程（不许跳步）
1. 改 `src/agent3/` 或 `self/` 或 `scripts/`。
2. **新增或更新对应测试**（`tests/test_*.py`）。只改代码不补测试 = 不接受。
3. 跑全量测试：`pytest -q tests` 必须 **全绿**。
4. 跑静态检查：`python -m ruff check src tests`（venv 里已装 ruff）。
5. 提交：`gate(scope): 说明`，例如 `fix(cron): cron rm exit code`。
6. 推送前先 `git push origin HEAD` 和 `git push gitee HEAD`（双远端，远端 Head = 本地 Head 才算交付）。

## 3. 门禁（pre-commit hook）
`.githooks/pre-commit` 会在提交前自动跑：
- `pytest -q tests` —— 失败直接拒绝提交；
- `ruff check src tests` —— 有 lint 错误拒绝提交；
- 密钥扫描 —— staged diff 里出现 `sk-…`、`api_key = "…"`、`BEGIN … PRIVATE KEY` 等直接拒绝。

启用一次即可（每个 clone 一次）：
```bash
bash scripts/install-hooks.sh     # 等价于 git config core.hooksPath .githooks
```
**禁止**用 `--no-verify` 绕过 hook；**禁止**修改/删除 `.githooks/`、`.github/workflows/` 来让门禁变松（除非人类明确同意，并在提交信息里写明）。

## 4. 安全红线（altering these = 需人类批准）
- `src/agent3/security.py` 的 `DENY_SHELL` / `SYSTEM_DENY_SHELL` / `SYSTEM_ASK_SHELL` **只能加严，不能放宽**。
- 不要在仓库里写任何凭据、token、key、cookie、私钥；凭据只从 `config.yaml` / `~/.hermes/config.yaml` / 环境变量运行时读取（参考 `vision.py`、`imagegen.py` 的写法）。
- 不许加 `pytest.skip` / `xfail` 来糊弄失败测试；不许删已有测试来让套件变绿。
- 不许 `git push --force`、不许重写已推送的历史。
- 生产服务（`agent3-gateway.service` / `agent3-a2a.service`）的重启由人类触发，不要在自修改会话里重启自身进程树。
- 生产配置（`/root/.hermes/config.yaml`、`/root/.agent3/*`）不写进仓库；仓库里的 `gateway.example.yaml` 只是示例。

## 5. 结构地图（要找什么去哪里）
| 文件 | 作用 |
|---|---|
| `src/agent3/substrate.py` | deepagents 内核装配、工具注入、system prompt 拼装 |
| `src/agent3/turn_engine.py` | 单会话轮次引擎（建/热重载 agent、invoke、持久化、事件） |
| `src/agent3/config.py` / `http.py` / `store.py` / `obs.py` | 配置与路径 / HTTP 封装 / 会话存储 / 结构化事件 |
| `src/agent3/approval.py` / `media.py` | 审批协议 / 媒体收发 helpers |
| `src/agent3/security.py` | 四档安全策略（off/standard/strict/system）+ 审批 |
| `src/agent3/gateway.py` | octop-gateway 接入（QQ），会话管理、图片/媒体收发、聊天审批 |
| `src/agent3/a2a.py` | A2A **服务端**（被别人调用：Agent Card + SendMessage） |
| `src/agent3/a2aclient.py` | A2A **客户端**（调别的 agent，如 Hermes） |
| `src/agent3/browser.py` / `vision.py` / `tts.py` / `imagegen.py` | 浏览器 / 视觉 / 语音 / 生图工具 |
| `src/agent3/webtools.py` / `cron.py` / `sessions.py` / `memory.py` | 搜索抽取 / 定时任务 / 历史检索 / Hindsight 记忆 |
| `src/agent3/hooks.py` | 工作区 `hooks.json` 命令钩子 + `plugin/*.py` 插件（工具循环内生效） |
| `self/` | agent³ 可以自己改的 harness（systemprompt.md + skills + plugin/ + hooks.json） |
| `tests/` | 全部单测；`test_guardrails.py` 守本文件与门禁存在性 |

## 6. 自修改（agent³ 改自己）附加规则
- 改完源码后**必须自己跑** `python -m pytest -q tests` 并在回复里贴出结果（最后一行 `N passed`）。
- 一次只改一个点；不要顺手重排/格式化无关文件。
- 改 `security.py` / `.githooks/` / `.github/` / 删测试 —— 停止，交给人类。
