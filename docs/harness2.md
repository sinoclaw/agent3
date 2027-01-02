# Harness² 闭环与评测

**Harness²** 递归地优化这个 agent 自己的 harness 文件（system prompt / skills / subagents /
scripts / guardrails）：提出改动（propose）→ 编辑（edit）→ 选择（select）→ 采纳（adopt）→ 落进 library。
agent³ 把 deepagents 的能力面映射成 `SurfaceSpec`（`core/surface.py`、`core/substrate.py`），
所以优化对象是一个真实可加载的 harness 目录。

## 阶段 0：零成本闭环（`agent3 demo`）

```bash
agent3 demo --k 1 --mode both
```

用确定性 proposer（`DeterministicProposer`）+ `ScriptedHarnessModel`，不调用任何模型 API。
产出：base harness、refined harness、`selection.json`（带 `experience{cue, lesson, evidence}`）、
以及 v0.73.3 起的**判分**——demo 会对自己产出的 base run 与选中 run 逐题打分并写入 `demo.json` 的
`score` 字段（历史实测：base 0/6 → refined 6/6，3 tasks / 0 failed）。

这是验证「propose→edit→select→adopt→library→判分」整条链路的最便宜方式（零 API 费用）。

## 阶段 1：真模型优化（`agent3 run`）

```bash
agent3 run --k 2            # 会真实调用模型，按 token 计费
```

同一套流程但 proposer 用真模型。历史实测 1 题约 ¥1.34；重跑前先报预算。

## 阶段 2：评测集（`agent3 eval` / `agent3 memory-eval`）

- `evals/tasks/<name>/`：`task.json` + `files/` + `check.py` + `reference`；`evals/verify_tasks.py`
  零成本断言「空工作区必不过 + reference 满分」。
- `agent3 eval`：在任务集上跑 base rollout 并自动判分（`deepseek-flash` 30 题全过 → 现在当回归集用）。
- `agent3 memory-eval`：记忆召回对照（无 bank / 有 bank 两臂同题；历史实测 0/3 → 3/3）。

历史读数与结论都记在 `PLAN.md` 的评测口径一节。

## 自改进复盘（self-review）

`core/self_review.py`：回合结束后（或 `/refine` `/learn` 按需触发）让模型输出**严格 JSON**
（`create` / `patch`，最多 3 条），校验技能名、frontmatter、description 长度、凭据扫描、路径不越界、
`old_string` 唯一，然后写进会话 workspace 与 `~/.agent3/skills`。

- 开关：`--self-review` / `--no-self-review` 或 `AGENT3_SELF_REVIEW`
- 结果：`self_review.jsonl` 记录每次复盘；tokens 计入本轮 usage；用户技能库 `.skill_ledger.jsonl` 记录 create/patch 事件
- 自动复盘护栏：create 前比较全部已有技能的名称/描述（同名与近似重复直接跳过并要求 patch）；每天新建配额 `AGENT3_SKILL_DAILY_CREATES`（默认 3）；行为/语气/通知类规则不建技能（写入 systemprompt/hooks）
- 通知：v0.73.0 起作为**独立消息**推送（后台线程执行，回复先到、复盘通知后到）

## 文件式扩展点

| 扩展 | 位置 | 说明 |
|---|---|---|
| 技能 | `skills/<name>/SKILL.md`（工作区）或 `skills/`（仓库内置源）、`~/.agent3/skills/` | frontmatter `name` + `description`；`agent3 skills search\|install` 可从 Hermes 技能库安装 |
| 子代理 | `sub_agents/<name>/AGENT.md` | 继承父 middleware / skills；另有内置 `general-purpose` |
| 钩子 | `hooks.json` | `PreToolUse` / `PostToolUse` / `UserPromptSubmit` 命令钩子 |
| 插件 | 工作区 `plugin/<name>.py`；内置 `src/agent3/builtin_plugins/*.py`；已安装 `$AGENT3_HOME/plugins/<name>/`（manifest + entry）；外部 entry point `agent3.plugins` | 四层 `builtin > workspace > installed > external`；只有工作区 `plugin/` 与 `hooks.json` 属于 Harness² editable surface，builtin/installed/external 冻结不可被 optimizer 改；installed 需 `AGENT3_INSTALLED_PLUGINS=1` + manifest `enabled`，manifest `permissions` 强制（tools/hooks/middleware/shell_backends/prompt）；middleware 支持 `after_security`/`after_budget`/`after_steering`/`innermost` 锚点，`budget`/`hooks`/`paths`/`outermost` 为 builtin 槽位（除这些槽位外都在 Security 内侧）；`plugins scaffold/install/update/validate/check` 管理。Harness² deepagents proposer 提示词已把 `plugin/<name>.py` 与 `hooks.json` 列为可选改动面（loop lever）；validator 额外要求 Python 插件定义顶层 `register(api)`，且 hooks/plugin 引用的 `scripts/*.py` 必须随提案提供；优化器提案验证阶段还会跑 agent3 的插件静态校验（anchor 合法性/保留槽位、hook 事件/schema），避免无效插件进入付费 rollout |
| 系统提示 | 工作区 `systemprompt.md` | 本 agent 的 harness 就是它的工作区；`agent3 prompt-check` 零成本校验必备段落/条款与技能表卫生 |

默认 harness 在仓库 `self/`：`systemprompt.md` + 内置技能（`cognition-planning`、`self-modify`、
`working-memory`、`staged-workflow` 等）。
