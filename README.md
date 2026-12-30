# agent³

**agent³**（ASCII: `agent3`）是 Harness²（平方）× 一个 agent 的产物：用 Google 的递归 harness 优化器
去优化 LangChain **deepagents** 的内核 harness，再用自建评测集裁决它是否真的比 Hermes 更强。

```
agent³ = deepagents 0.7.x           内核（LangChain/LangGraph 栈）
       + Harness² 递归优化 harness    systemprompt / skills / subagents / scripts（文件树）
       + Hindsight                   长期记忆（hindsight-langgraph）
       + octop-gateway（后接）        多平台 IM（MIT，10+ 平台）
       + 自建评测集                   唯一"更强"的口径（manifest + ledger）
```

## 当前状态（阶段 0 已跑通，2026-12-30）
- `agent3 demo`：**零成本**端到端链路——确定性 proposer + `ScriptedHarnessModel`（不起真实模型）跑通
  Harness² 的 Propose–Probe–Compose 递归，执行层是真的 `deepagents.create_deep_agent` + `LocalShellBackend`。
- 实测一次 k=1 双模式（agg+seq）跑完：**3 tasks done / 0 failed**，21 次执行、24 次 editor 调用，3.19s。
- 对比：base harness 三个任务答案 `105.25 / 35.50 / 42.10`（`scripts/summarize.py` 只加正数 → 错），
  refined harness `85.15 / 20.25 / 34.00`（对）；`library/k1/*/ledger/harnesses/*/EXPERIENCE.md` 里
  留下经验条目（cue/lesson/evidence）。
- `pytest -q tests` → 2 passed（base 必须 fail、refined 必须 pass、trajectory 有 `[ACTION] execute`）。
- 详见 `PLAN.md`（路线、验收矩阵、Hindsight 选型、分阶段与预算）。

## 运行
```bash
export PYTHONPATH=/data/agent3/third_party/harness2:/data/agent3/src
python -m agent3.cli demo --output /data/agent3/demo_stage0 --k 1
```

## 目录
```
src/agent3/           agent³ 包（brand / surface / substrate / bench / proposer / cli）
third_party/harness2  vendored google-research/harness2 (Apache-2.0)
PLAN.md               路线、验收矩阵、分阶段
```
