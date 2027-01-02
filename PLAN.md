# agent³ — Harness² × deepagents

**定位**：比 Hermes 更强的智能体内核 = deepagents（LangChain 官方的 agent harness 库）
  作为运行时 + Harness²（Google 的递归 harness 优化器）自动优化它的 harness 文件
  （system prompt / skills / subagents / scripts / guardrails）。

命名：Harness²（平方）× 一个 agent = **agent³**（三次方）。

## 当前状态（2027-01-02，v0.137.0）

**权威账本**：版本与变更历史以 `CHANGELOG.md` 为唯一权威；插件体系以 `docs/plugins.md` / `docs/harness2.md` 为准；线上运行态以 systemd 与 `agent3 doctor` / `agent3 plugins check --json` 的即时读数为准。

**线上快照（2027-01-02 09:02:02 CST）**：`agent3-gateway.service` active，MainPID **1763178**，运行 **v0.137.0**（`fd038f5`）；`agent3 doctor` **17 ok / 0 warn / 0 fail**；`agent3 plugins check --json` **ok=true, count=28, loaded=28**；内置插件 28 个，installed 0 个（生产未启用 `AGENT3_INSTALLED_PLUGINS`，installed 层默认关闭）。QQ 主频道 READY。

**插件化主线（v0.122.0 → v0.137.0，2027-01-02）**：四层加载 `builtin > workspace > installed > external`，只有工作区 `plugin/` 属于 Harness² editable surface；installed 层默认关闭、manifest 必填 `permissions`（`tools/hooks/middleware/shell_backends/prompt`）越权 fail-closed；安装/启用/停用/卸载/更新（staging + 原子替换 + 3 份备份可回滚）/rehash（SHA-256 digest 完整性）；`plugins scaffold`；`plugins check --load-installed` 静态校验 + 可控预执行；middleware 锚点 `after_security` / `after_budget` / `after_steering`（插件 middleware 永远在 Security 内侧）；`progress` / `steering` / `loopguard` 内置插件化；`register_prompt` 注入 `## Plugin instructions`；`register_tool(..., deferred=True)` 接入 `tool_search` 延迟披露；安装源支持本地目录 / 单 `.py` / git URL / zip / tar.gz / http(s) 归档 URL / `#subdir=path`；`agent3 doctor` 新增离线 `plugins` 健康检查（17 项）。全量测试 **1073 passed / 73 subtests**。

**下一步候选**：① 生产启用 `AGENT3_INSTALLED_PLUGINS=1` 并用真实小插件做一次实机验收（需用户授权）；② hooks / tool_search / path / budget / trace middleware 继续插件化（逐批迁移、三不变）；③ 插件外部分发（公开 https 仓库完整安装）实测；④ 旧欠账：QQ 审批卡片 / 高风险确认真机验收、多周期 heartbeat、batch nudge 对照数据、微信 token 新鲜时 shutdown/online 通知实测。

---

> 以下为历史开发日志（最后停在 v0.113.0 / 旧进程快照），仅作存档；如与 `CHANGELOG.md` 或上方快照冲突，以 `CHANGELOG.md` / 即时读数为准。

## 历史状态与记录（已过期）

**v0.112.0（2027-01-02）：P2 延迟/反馈第一批** — `agent3 metrics` 增加 `by_channel` 按渠道拆账（qq-main / a2a:<peer> / serve）；workspace 指纹与 `/rollback` checkpoint 跳过 `pytest-of-*`/`.pytest_cache` 等临时目录（59MB pytest 树不再每回合复制，copytree 0.76s→0.03s）；网关在回合 3s 仍无答案 token 时先推一条 `收到，正在处理…`（`AGENT3_ACK_SECONDS`，0 关闭）。测试 1047 passed。

**v0.113.0（2027-01-02）：P2 延迟/反馈第二批** — 压缩摘要分块并行（最多 4 worker，copy_context 保留 trace/session 归属）+ 单次短合并；生产 `AGENT3_HEARTBEAT_SECONDS=60`（原 180s），长回合每分钟一条进度心跳（备份 `/data/backups/agent3-gateway.env.20270102-060919.bak`，0600）。

**v0.89.0（2027-01-01）**：修线上真实缺陷 —— ① `cron.json` 固定 tmp 名竞态（12-31 两次 `FileNotFoundError: cron.tmp -> cron.json` 各打断一回合）→ 每次 `mkstemp` + `flock` + 写前 `refresh()`；② fallback 不再对所有异常触发（`core/errors.py` 只放行 429/5xx/超时/连接错误，本地 I/O 错误与同端点 402 直接失败并记 `fallback_skipped`）；③ `promote_gate` 提前到选择阶段（`core/promote.preview` + `Agent3EvalAdapter.candidate_gate` + harness2 `_run_one_mode` 过滤候选，拒掉的候选不再花选择器费用，记 `gate_rejected`）；测试 **969 passed**，覆盖率 90.44%。`cron.json` 修复与 fallback 分类需网关重启后生效（MainPID 1168595 上仍跑 v0.88.2 进程）。

**线上（2027-01-01 23:27:20 起）**：`agent3-gateway.service` active，MainPID **1168595**，进程跑 **v0.88.2**（`830e612`）—— 一次性带上 v0.84.4–v0.88.2 全部改动：browser 工具插件化并迁入 `builtin_plugins/`、插件三层分层（内置/工作区/外部）、optimize 护栏与默认 `self/` 基线、移除 litellm 改原生 LangChain/deepagents providers、内置 `claude_code` 插件（Claude Agent SDK + DeepSeek Anthropic 端点，默认关闭）、`hindsight-client` 升为核心依赖、heartbeat 带具体工具活动、pre-commit 并行（xdist）。`agent3 doctor` **16 ok / 0 warn / 0 fail**。
**发布**：tag `v0.88.2` 已推 origin+gitee 且 GitHub Release 出了 sdist/wheel/SHA256SUMS，但它的 `ci` 是红的（`830e612` 里两个测试文件没过 `ruff format --check`）→ 按发布纪律**撤下，改发 v0.88.3**（补齐格式 + `.githooks/pre-commit` 现在也跑 `ruff format --check src tests`，与 CI 同门禁）。tag/artifacts 不可变，保留但标注 superseded。

**历史（2027-01-01 21:29:24–23:27:20）**：MainPID **1076854** 跑 v0.85.0（browser 插件化、`6e65494`）；之后 v0.86.0/v0.87.0/v0.88.0/v0.88.1 由新进程加载，网关于 23:27:20 重启到 v0.88.2。

**历史（2027-01-01 18:19:20–21:29:24）**：MainPID 967327 → 977287 先后加载 v0.80.0–v0.83.0；旧进程在 21:29 重启时退出（Hindsight 内嵌进程 809319/809398 保持独立运行）。
**内嵌 Hindsight 验收结论（2027-01-01，无额外花费）**：daemon 由 agent3 按需拉起（`/data/hindsight/hindsight-daemon.pid`，独立进程组、父进程是 1 所以网关重启不影响它）；`kill -9` 后下一次调用自动重启（约 22s 内恢复，含 pg0 崩溃恢复）→ recall 正常；reranker `hs-rerank-1` 真在用（每次 recall 打 80 候选、CPU 2.3–3.9s，recall 从 ~0.5s 变成 ~2.4s）；回合镜像真机生效（QQ 会话 turn 180 已在 Hindsight，`events.jsonl` 有 `memory_autosave ok=true`）；16 个 Hindsight session、180 turns，`session_search` 有命中；页面 create → 后台生成 → search → read 全通（在临时 bank `agent3-pages-verify` 验完已删）。`agent3 doctor` 现在 **16 ok / 0 warn / 0 fail**（inflight 按 pid 存活判定为「live turn」；dist metadata 0.74.3 是 editable 安装旧元数据，不能对线上 venv 跑 pip，属已知外观项）。
**`optimize --base-harness self/` 真跑（2027-01-01 17:47，`runs/optimize-realprompt-20270101`，¥0.8189）**：`hidden-duration-parse` × deepseek-flash 双端，4 executions，base 9/9 → agg1 9/9（无提升，chosen=final）；executor ¥0.3350 + proposer ¥0.4839（cache-hit 95%/93%，比预估 ¥3–4 便宜）；`manifest` 记 commit `e985b16`、`dirty=false`、`base_harness=self`。改动 = +`skills/spec-conformance/SKILL.md`、+`scripts/verify_deliverable.py`、改 `guardrails.md` + `tool_descriptions/tool_guidance.md`（always-on +3007 字符）。`harness promote` 干跑 **0 conflict**（4 条都是 add；本轮没动 systemprompt.md）→ v0.80.0「prompt 改动必冲突」的死结确认解开。**新坑已修（commit `665206b`）**：promote 的 `prompt_check` 拦住这一轮 —— 新技能 description 238 字符 > 60 上限；optimize 现在每行带 `promote_gate`（对 `self/` 真跑一遍 promote 干跑 + 暂存树 prompt-check），红了控制台打 `! agg1 fails the promote gate: …`，proposer system prompt 也补上「description ≤ 60 字符」这条规则。
**下一步候选**：① 护栏已补（v0.86.0）：`optimize` 默认 `self/`、`--eval-base` 需显式、无 `systemprompt.md` 开跑前报错、修正 `promote_gate` 基线路径、全候选 gate 失败立即中止 repeat；下一步改用**有 headroom 的任务**先跑 1 轮 pilot 再决定 repeat；② 观测层：跨会话看板里 `session_mirror` 已进 `EVENT_ROLLUP`，重启后自然有数；③ 把 `promote_gate` 红掉的候选在选择阶段就拒掉（现在只是事后报告）。
**`optimize --repeat 6` 真跑（2027-01-01 18:41–20:54，`/tmp/opt-repeat6`，¥17.7161，报告 `evals/results/optimize-hidden-repeat6-20270101.json`）**：同 repeat-3 的 3 道 hidden 题（hidden-cron-next / hidden-inventory-bugs / hidden-ratelimit-state，k=1 parallel，deepseek-flash 双端，temp 0.2，预算 64/80），6 轮各自 library。18 行全 pass（分数轴饱和，只剩 executor `llm_calls`）。每题 base→chosen（6 轮均值）：cron-next 27.33→19.67（−28%，5W1L，sign p=0.2188）；inventory-bugs 16.00→11.83（−26%，4W2L，p=0.6875）；ratelimit-state 13.00→12.67（−2.6%，3W1T2L，p=1.0）→ **n=6 单题仍达不到 p<0.05**：base 自身 run 间方差（cron-next 20–31、inventory 10–30）与效应同量级。合并 18 对 12W1T5L（sign p=0.1435），配对差均值 −4.06 calls（sd 7.17），paired t=−2.40 df=17（≈p=0.03，提示性而非结论）。**18/18 行 `promote_gate` 红**，原因统一 `conflict: systemprompt.md` —— 这批没带 `--base-harness self/`（base 是 4 行 eval prompt，任何 systemprompt.md 改动都对不上真树）；编辑族仍是 `skills/spec-conformance` + `scripts/*check*.py` + `guardrails.md`/`tool_guidance.md`（always-on +2.5k–4k 字符）。撞 64 步预算的：chosen 3 行（cron-next r1/r4、ratelimit r5）、base 2 行（cron-next r2/r5），都仍然全过。花费 executor ¥5.7143 + proposer ¥12.0018，0 failed；manifest commit `9d68713`、`dirty=false`（进程启动时加载的代码；运行期间另一会话提交了 v0.84.x，不影响本次）。
**已解决（v0.83.0）**：① `session_read` 在 Hindsight 会话上拿到的是**最早**几轮（端点无 offset，`limit` 从头截断）→ 改为向前翻页（1000/页、`from_seq`=末 seq+1、上限 20 页）再取尾部；线上 limit=4 → seq 181–184。② 回合镜像静默丢消息：消息 id 只有 `<turn>:user`，网关重启后 turn 计数归零 → 同号 id 撞车，Hindsight 按 id 去重、丢弃新消息却返回 200 → `append_turn` 报成功；已复现（同号追加两次只留第一对）。id 改为 `<turn>:<role>:<sha256(text)[:10]>`（同一行重发仍幂等，同号新文本不再被吞）。③ 新增 `agent3 sessions backfill [--session S] [--dry-run]`：按 `(role, 文本)` 比对 transcript 与 Hindsight，逐边补缺；线上 QQ 会话缺 31 行 / 51 条消息（184 → 235），已补齐，复跑 `missing=0`。
**已解决（v0.82.0）**：optimize 每行报告带 `promote_gate`（对 `self/` 真跑 promote 干跑 + 暂存树 `prompt-check`，红了控制台打 `! agg1 fails the promote gate: …`）；proposer system prompt 补「技能 description ≤ 60 字符 / prompt-check 是 promote 的门」；`docs/cli.md` 同步。
**已解决（v0.81.0）**：会话镜像挪到后台 FIFO worker（回复路径不再 +1s，冷启动 ~22s 也不落在回复路径）；doctor 不再把活回合当遗留 marker；eval/optimize/repeat 报告带 manifest（commit/dirty/python/model/base_harness）+ 脏工作区告警 + rollout meta 记 harness_sha256；`tests/conftest.py` 隔离 `AGENT3_HOME`（主机 24 个技能库不再污染 `/reload skills` 测试）。
**线上**（旧记录，v0.73.2 时代）：`agent3-gateway.service` active，MainPID 239839（20:06:49 上线），跑 v0.73.2。实测 20:11:05 `self-review turn=100 changes=1` → `review notice pushed chars=69`，且 `events.jsonl` 落到了 v0.73.2 补回的 `memory_autosave`（turn 100 ok=true）与 `self_review`（turn 100 changes=1 cost ¥0.0131）两行 —— 后台线程 obs 修复真机生效。`--self-review` 开（systemd drop-in）。
**v0.81.0（2027-01-01）：回复路径瘦身 + doctor 不再误报 + 报告 manifest**
- **Hindsight 回合镜像改后台**：`hindsight_sessions.submit_turn` 把回合排给单个 FIFO worker（保序），失败仍 best-effort；`flush(timeout)` 供测试与进程退出用（`AGENT3_HINDSIGHT_MIRROR_FLUSH`，默认 5s）；每回合落 `session_mirror` 事件（已进 `metrics` 的 `EVENT_ROLLUP`）。
- **doctor 的 inflight 判定**：`inflight.json` 里记了持有该回合的网关 pid，pid 活着 → `N turn(s) in flight (…)` 判 OK；只有死 pid 才算遗留 marker（WARN）。实测线上 16 ok / 0 warn / 0 fail。
- **报告 manifest**：`ledger.run_manifest()` 写进 `eval.json`/`optimize.json`/`repeat.json`（commit/dirty/python/model/proposer_model/tasks_dir/base_harness/security）；脏工作区在文件里与控制台都标 `not reproducible from the commit alone`；rollout `meta.json` 增 `ts`/`model`/`commit`/`dirty`/`harness_sha256`（`ledger.tree_digest`）；`optimize.json` 增 `total_cost_cny`。
- **测试隔离**：`tests/conftest.py` 给每个测试隔离 `AGENT3_HOME`（并清掉 `AGENT3_SKILLS_DIR`）—— 主机 `~/.agent3/skills` 有 24 个技能，`/reload skills` 回复按字母截断到 20 个，`test_reload_skills_rebuilds_agent` 只在开发机失败（CI 空 home 通过）。
- 清理：删掉指向已不存在数据目录的 `.pg0/instances/testx` 元数据；确认 `/data/hindsight/.pg0` 那 93MB 是 postgres **安装**（内嵌 Hindsight 需要），不是残留。
- 测试 **888 passed** / 73 subtests，覆盖率 **90.19%**；ruff check+format、basedpyright 全净。

**v0.80.0（2027-01-01）：Hindsight 验收 + 补上 optimize → promote 最后一环**
- `create_page_text` 打印空 id：`create_page` 返回 `CreatePageResponse(page_id=…, operation_id=…)`，取的是 `page.id` → 改读 `page_id`（回落 `id`），并提示内容后台生成。
- `agent3 <cmd> --help` 只印 `usage: agent3 optimize [-h]`：调度器的占位 subparser 抢走了 `--help` 动作 → 占位 parser 用 `add_help=False`，让 `--help` 落到真正的子命令 parser（`tests/test_cli.py`）。
- **`agent3 optimize|eval --base-harness DIR`**：基线树从真实 harness（`self/`）读（`tree.read_tree` + 写进 `root/base`），不再用 4 行 eval prompt 当基线 —— 这正是 `harness promote` 永远报 `systemprompt.md` conflict 的根因（改动上下文在线上 prompt 里找不到）。带上它以后 base == 线上 prompt，prompt 改动 promote 是普通 `replace`（`tests/test_evals_adapter.py` 2 项）。
- `ruff format` 补上 `ff1d96e`/`e2863bc` 留下的 11 个未格式化文件（CI 跑 `ruff format --check`）。
- 覆盖率门禁：`ff1d96e` 那 1300 行新代码把覆盖率压到 **89.79%**（CI 要 90%）→ 补测试（memory 可选过滤参数、memory/session/page 的错误路径、内嵌启动器的失败分支、client close 回落）→ **882 passed，90.19%**。

**v0.79.2（2027-01-01）：修 v0.79.1 的 CI 红（16 项 `unknown install_mode 'deepagents'`）**
- 起因：并行会话把 `bench/evals.py` 的 `install_mode` 改成了 `"deepagents"`（`bench/bench.py` 同步改），但把校准方 `third_party/harness2/harness2/core/spec.py` 的 `INSTALL_MODES` 还留在工作区未提交；我在 0.79.1 提交时按路径 add 了 evals.py → 带上了调用方、没带上被调用方，干净检出上 `BenchSpec.__post_init__` 16 处直接抛错（本地因工作区有 spec.py 改动而全绿）。
- 修：`INSTALL_MODES` 增加 `"deepagents"`（并换行排版）、`Agent3LedgerAdapter` 的 `ChannelSpec` 由 `opencode` 改 `openai`、`NOTICE.md` 记录这处 vendored 修改。
- 教训：并行会话共用一个工作树时，提交前必须 `git diff --cached` 复核暂存内容，不能只看自己改的文件。

**v0.79.1（2027-01-01）：LSP 会话泄漏（eval rollout 每次留一个语言服务器）**
- 症状：`_SESSIONS` 按 `(server 命令, workspace)` 缓存，而每个 eval rollout 都是新 workspace → 每次 `execute()` 都新建一个服务器且永不关闭；basedpyright 还带一个 node 子进程，于是扫描时进程越积越多。
- `close_lsp_sessions(workspace=None)`：可按 workspace 定点关闭（无参仍全关），并 `atexit.register` 兜底；`LspSession` 用 `start_new_session=True` 独立进程组，`close()` 在礼貌 `wait(1s)` 超时后 `killpg` 整组（非 POSIX 回落 `proc.kill()`）。
- `Agent3EvalAdapter.execute` 的 `finally` 里 `close_lsp_sessions(ws)`（嵌在 `trace.reset` 内层，关会话失败也不会漏清 trace 目录）→ 一轮 sweep 同时只留一个服务器。
- 测试隔离（收尾门禁时抓到）：`agent3 doctor` 不带 `--config` 时读 `REPO_ROOT/agent3-gateway.yaml` 并 `load_env_file` 它的 `<config>.env` —— 开发机上是线上部署的真实 env（今天 08:36 刚指向 `independent.env`），于是全量一跑 `os.environ` 里就多了 `AGENT3_PROVIDER_DEEPSEEK_BASE_URL`，`tests/test_providers.py` 2 项只在全量顺序下失败（CI 绿、主机红）。
  修：`tests/conftest.py` 加 autouse fixture 每个测试前后快照/恢复整个 `os.environ`；`test_doctor` 里两个 `cmd_doctor` 测试显式传不存在的 `--config` 并隔离 `AGENT3_HOME`，不碰主机部署配置。
- 测试：`tests/test_lsp_client.py::test_close_lsp_sessions_scopes_to_workspace`；全量 852 passed / 73 subtests，ruff check+format、basedpyright 全净。

**v0.79.0（2027-01-01）：Harness² 闭环回流（`harness promote`）+ 重复测（`optimize --repeat`）**
- **`agent3 harness promote SRC [--task T|--label L] [--to DIR] [--only GLOB] [--yes|--json]`**
  （`core/promote.py` + `cli/harness.py`）：optimize 出来的 `harnesses/<label>` 一直只躺在 run 目录里，
  没有任何一步回到 agent 真正跑的 harness。现在把 **改动**（run 的 `base → chosen`）三方合并到目标树（默认 `self/`）：
  目标自己改过的文件 → `conflict`（不覆盖，附 base→chosen diff）；新增技能/脚本 → `add`；目标没动过 → `replace`；
  目标分歧但改动上下文仍在 → 行锚定合并 `apply_edit(base, chosen, target)`；优化删掉的文件只在目标等于基线时才删。
  `SRC` 可为 harness 目录或 optimize 运行目录（从 `optimize.json` 取选中 label；多个不同 label/多题必须 `--task|--label`）。
  默认干跑：计划落进目标的**暂存副本** → 副本上跑 `prompt-check` → 不过就拒写（exit 2，`--force` 强制）；
  `--yes` 先备份到 `~/.agent3/harness_backups/<name>-<ts>/` 再只写受影响的文件（重跑 no-op）；有未合并冲突 exit 1。
  `--only GLOB` 选择性提升（可重复）。
  实测（零成本）：`/tmp/opt-hard` dst-business-hours → `self/` 副本 = 3 add（脚本/技能/tool_guidance）+
  1 conflict（`systemprompt.md`：eval 基线只有 3 行 BASE_PROMPT，与生产 prompt 无法自动合并），
  门禁当场抓到优化出来的技能 description 214 字（>60 上限，prompt-check 拒写 exit 2）；
  `--yes --force` 写入 4 个文件并留下 `harness_backups/base-<ts>`；再跑一次全 `same`（幂等）；
  `--only 'tool_descriptions/*'` 只提升 guidance 文件并通过门禁。
- **`agent3 optimize --repeat N`**（`cli/bench.py` 拆出 `_optimize_once` + `_summarize_repeats` + `_print_repeats`）：
  整轮 sweep 跑 N 次，各自 `<output>/repeat-r<i>`（独立 library），写 `repeat.json`：每题 `base_calls`/`chosen_calls`、
  `mean±sd`、`wins/ties/losses`、精确双侧符号检验 `p`（`_sign_test_p`，并列不计）、`pass_runs`、总花费。
  真跑 3 题 hidden × 3 次（deepseek-flash，k=1 parallel，cache-aware，**¥8.6655** = executor ¥3.1440 + proposer ¥5.5215）：
  - hidden-cron-next：base 28.7±1.7 → chosen 16.0±0.8，wins 3/3，sign p=0.25
  - hidden-inventory-bugs：base 26.7±1.2 → chosen 17.3±1.7，wins 3/3，sign p=0.25
  - hidden-ratelimit-state：base 14.0±2.2 → chosen 9.7±4.1，wins 2/3 + 1 tie，sign p=0.5
  - 9/9 次 rollout 全 all-pass（分数轴依然饱和）；n=3 的符号检验下限就是 p=0.25 → **方向一致但还不显著**，
    要 p<0.05 需要 5–6 次重复（约 ¥15–17）。报告：`evals/results/optimize-hidden-repeat3-20270101.json`。
- 测试：`tests/test_promote.py` 9 项；`tests/test_bench_cli.py` +2（符号检验/聚合、`--repeat` 接线）。
  全量 **851 passed** / 73 subtests；ruff check+format、basedpyright 全净。docs/cli.md 两行、README 一节、CHANGELOG 0.79.0。

**v0.78.0（2027-01-01）：`agent3 metrics --reprice`**
- reprice 逻辑从 `cli/ops.py` 抽到 `infra/reprice.py`（`measured_factors` / `reprice_days` / `summarize`），
  `usage --reprice` 与 `metrics --reprice` 共用一份实现（`usage` 行为不变，11 项测试仍过）。
- `metrics.aggregate(..., reprice=True)` 增加 `reprice {measured, days, total{billed,estimate,legacy_billed}}`；
  `render_text` 打印每日 `billed → est · x factor @ hit · legacy` 与总计；不带 `--reprice` 时在命中率汇总行尾加
  `— --reprice estimates the real bill` 作为指路。
- 线上看板：billed ¥248.93 → **est ¥35.52**（其中 legacy ¥247.93）；12-30 ¥1.06→¥0.15、12-31 ¥194.28→¥27.06、
  01-01 ¥53.59→¥8.32。
- 测试 2 项（tests/test_observability.py，合计 10 项）；docs/cli.md 的 metrics 行补 `--reprice`。

**v0.77.0（2027-01-01）：`agent3 metrics` 标出「命中未知」的天**
- `metrics.aggregate`：`by_day` / `by_model` 桶加 `cache_read_tokens` / `priced_rows` /
  `priced_prompt_tokens` / `hit_share`（分母只算上报过 `cache_read_tokens` 的行，混合日不会被摊成假 0%），
  顶层加 `cache_hit {priced_rows, legacy_rows, hit_share, unknown_days}`。
- `render_text`：汇总行 `cache-hit 98% of 4 rows; 110 older rows predate cache_read_tokens (list price)`，
  每日行 `hit=98%` / `hit=n/a`，末尾 `cache-hit n/a on 2 day(s): 2026-12-30, 2026-12-31 (… cost shown is list price)`。
- 线上实跑：114 turns / ¥248.72 标价；12-30、12-31 为 `hit=n/a`（¥1.06 + ¥194.28 是标价），01-01 为 `hit=98%`。
- 测试 `test_metrics_reports_cache_hit_and_unknown_days`；838 passed / 覆盖率 90.54% / ruff+format+basedpyright 全净。
- 线上网关：MainPID 653462（06:33:49 重启）跑 v0.76.0（`agent3 --version` = 0.76.0）。

**发布 / CI（2027-01-01）**：
- tag **v0.75.2** 打在 `98c4f24`，release run 53046453171 **success**（9 步全绿），GitHub Release
  上线 `agent3-0.75.2-py3-none-any.whl` / `agent3-0.75.2.tar.gz` / `SHA256SUMS.txt`。
- **CI 自 v0.74.6（`9166c99`）起一直红**：`Tests (with coverage gate)` 步挂 1 项
  `tests/test_bench_cli.py::test_llm_proposer_keeps_partial_reply_on_a_budget_stop`
  → `RuntimeError: No LLM credentials`。原因：该测试 patch 的是 `agent3.core.llm.make_chat_model`，
  但 `bench/proposer_llm.py` 是 `from ..core.llm import make_chat_model` 按名导入，patch 无效，
  测试实际落到宿主机 `~/.hermes/config.yaml` 的 DeepSeek key（开发机有、CI 没有）。
  修（`f4742f6`）：patch `proposer_llm.make_chat_model`；`tests/conftest.py` 加 autouse fixture
  `_isolate_host_llm_credentials`（隔离 `HERMES_HOME` + 删 `AGENT3_LLM_*` 等环境变量），本地即可复现 CI 的失败，
  以后任何“偷用宿主机凭据”的测试都会当场红。CI 在 `f4742f6` 变绿（首次自 v0.74.3 之后）。
- 新增 `agent3 usage --reprice`（`0d70f43`）：旧账本行按标价记，`--reprice` 从 trace 里「上报过
  cache_read_tokens 的 llm span」按天算出 命中折后价/标价 的比率（factor），**只**缩放 legacy 行；
  没有实测数据的日子借最近实测日的 factor 并注明来源；`--json` 把同样的东西放进 `reprice.{measured,days}`；
  账本本身不改。实跑：`billed ¥248.15 → est ¥33.99`（x0.136，hit 98%），
  2026-12-31 标价 ¥194.28 → est ¥26.45、2027-01-01 标价 ¥52.82 → est ¥7.39。
  测试 4 项（tests/test_usage_cache_pricing.py，合计 11 项）。
- v0.76.0 = `--reprice` + hermetic 测试凭据，tag 打到 release。

**线上（2027-01-01）**：`agent3-gateway.service` active，MainPID 653462（06:33:49 重启），跑 v0.76.0（`agent3 --version` = 0.76.0）。
实测：本回合 trace 逐条 `prompt/cache_read/cost_cny` 按命中价记账（13266 / 12544 / ¥0.0029）；
`gateway_runs/ledger.jsonl` 首条带 `cache_read_tokens` 的行 `prompt=115157 hit=110208(95.7%) cost=¥0.0271`；
`agent3 usage` 输出 `cache-hit 96% of 1 rows; 108 older rows predate cache_read_tokens (list price)` + `day 2027-01-01 … (hit 96%)`。
实测真实花费口径：命中率上线后 113 次 LLM 调用 prompt 7.35M / 命中 98.2% → 折后 ¥1.042（标价 ¥7.541），
即历史账本 ¥247.92 约 7 倍虚报（旧行不回溯，有意保留）。

最近提交：v0.72.0 工程门禁 → v0.73.0 复盘通知独立消息 → v0.73.1/v0.73.2 真机验收修复 → PLAN 收口 → v0.73.3 `agent3 demo` 闭环判分对比（base 0/6 → refined 6/6）→ 首次 tag v0.73.3 + GitHub Release。
全量基线：pytest 773 passed / 73 subtests；ruff check+format 净；basedpyright 0 errors。

**本轮新做（21:30 那一轮 30 分钟被看门狗杀了 → 先对齐 Hermes 语义，v0.73.5）**
- `AGENT3_TURN_TIMEOUT_SECONDS` 改成**空闲**时钟（= Hermes `agent.gateway_timeout` 默认 1800）：`TurnProgress._last_activity`
  在每次模型/工具边界重置 → 一直在干活的回合不再 30 分钟被砍，只有"超过阈值没有任何活动"才在下一个边界 `TurnTimeout`。
- 新增 `AGENT3_TURN_TIMEOUT_WARNING_SECONDS`（默认 900，0 关）= Hermes `agent.gateway_timeout_warning`：心跳循环
  每回合**只提醒一次** `⏳ 本回合已经 N 分钟没有进展（最后一步：…）——仍在运行，/stop 可以中止。`，不中止回合；
  `TurnEngine.take_progress_warning` + `format_idle_warning` + 网关 `_push_turn_ticks`（心跳与警告同 tick）。
- 部署配置：`/data/agent3/agent3-gateway.env` 的 `AGENT3_TURN_TIMEOUT_SECONDS=1800` 保留（语义已变空闲），
  警告阈值走默认 900，无需新增行。`tests/test_recovery.py` +2 项（空闲 vs 墙钟、警告一次）、`tests/test_live_feedback.py` +1 项。

**v0.73.6 / v0.73.7（本轮）**
- v0.73.6：4 个 PLR0913 豁免退休 → config dataclass + `**overrides`（`TurnEngineConfig` / `ProcessorConfig` /
  `WebServeConfig` / `ManifestFields`，合并逻辑 `infra/config.coerce_config`，未知关键字 TypeError）。
  src 已无任何 PLR09xx 豁免，TECH_DEBT 清零。
- v0.73.7（可靠性 + 观测，任务 3）：
  - **跨进程断点续跑**：`infra/checkpoint.py`（`FileCheckpointSaver`，InMemorySaver 镜像到
    `<session>/graph_state.pkl`）接到 deepagents 图（`DeepAgentsSubstrate.checkpoint_path`），每回合绑线程
    `<session>#<turn>`；进程被 kill -9/OOM 后，下次启动 `recover_interrupted()` 标 `resumable=True`，
    网关跑 `resume_turn`（`agent.invoke(None, config)`），**已完成步不重跑**；`AGENT3_TURN_CHECKPOINT=0` 关，
    死亡两次不再续跑（`MAX_RESUME_ATTEMPTS`），回合终态即删状态文件。
  - **OTLP 导出**：`infra/otel.py` + `agent3 otel export|status`（ledger→turn span，trace→llm/tool 子 span，
    urllib 直发 OTLP/JSON，无 SDK 依赖；`OTEL_EXPORTER_OTLP_*` / `AGENT3_OTEL_ENDPOINT` /
    `AGENT3_OTEL_EXPORT=1` 自动导出）。
  - **聚合看板**：`infra/metrics.py` + `agent3 metrics`（轮次/错误率/费用/tokens/延迟分位/模型分布/工具榜/
    生命周期事件）。真机数据实跑：gateway_runs 近 1 天 86 turns / 5.8% 错误 / ¥163.29 / p95 963s；
    `otel status` 2979 spans 可导。
  - **硬杀续跑修复**（`27abdbb`）：langgraph 默认 `durability="async"` 时 checkpoint 写入还在后台线程，
    kill -9 后恢复会**重跑已完成的工具**（副作用重复，`os._exit(9)` 子进程实测复现）→
    `TurnEngine._invoke_kwargs` 在 agent 有 checkpointer 时传 `durability="sync"`（主调用 / fallback /
    steering follow-up 三处）。回归测试 `test_hard_kill_after_tool_does_not_rerun_side_effect` + 单测。
  - **续跑后清 marker**：`_resume_turn_locked` 的 `finally` 也 `clear_inflight`（网关自己已清，
    CLI/TUI/A2A 直连引擎续跑会留下 inflight.json → 下次启动被当成新崩溃，多写一行假的「中断」）。
  - 端到端回归 `test_default_substrate_resumes_after_hard_kill`：**不走假 substrate**，引擎自己
    `substrate_for` 建 deep agent → 真实 `execute` 工具落副作用 → 子进程 `os._exit(9)` → 新进程
    `recover_interrupted` + `resume_turn`，副作用恰好一次。
  - 测试：`tests/test_turn_resume.py`（8）+ `tests/test_observability.py`（7）。
  - **真机 kill -9 续跑实测**（隔离网关：`/tmp/resume_e2e/serve.py` 挂 A2A 9399、独立 output/workspace、
    0 个 IM 渠道，模型 deepseek-flash、security off）：A2A 发一个 5 步 `execute` 回合（每步
    `echo step-N >> side.txt; sleep 6`），step-4 执行中 `kill -9` → 重启后日志
    `resumable interrupted turn` → `resuming interrupted turn` → `resumed 1 interrupted turn(s) from the
    graph checkpoint`；`side.txt` = step-1..3, step-4 ×2, step-5（**已完成步不重跑，被杀那一刻在跑的那步重跑
    一次 = at-least-once**）；`transcript.jsonl` 1 行（「五条命令已全部执行完成。」）、events 有
    `checkpoint`/`turn_resume`/`turn`、`inflight.json` 与 `graph_state.pkl` 均已清掉。
    开销 ≈ ¥0.05。
  - **线上 systemd 单元 kill -9 续跑实测**（2026-12-31 22:53，生产网关 PID 365206 → 新 PID 374731，
    `NRestarts=1`）：22:53 排一个 cron 回合调用 `execute sleep 150`（timeout 200），脱离会话的
    `setsid` 进程在 22:53:51 `kill -9 365206`（`Restart=on-failure` 拉起，未手动 restart）。
    日志链：`resumable interrupted turn session=qq-main:CF35… turn=29` → `recovered 1 interrupted turn(s)`
    → `resuming interrupted turn` → `resumed 1 interrupted turn(s) from the graph checkpoint`（22:56:34）。
    证据：`events.jsonl` 有 `checkpoint` / `turn_resume messages=81` / `turn elapsed_s=153.71 tool_calls=1`
    → 说明被杀那一刻在跑的 `sleep 150` **重跑一次**（at-least-once，符合语义），之后的模型步只跑 1 次；
    `transcript.jsonl` 恰好 1 行「cron 续跑验证完成」；`inflight.json` + `graph_state.pkl` 在回合终态清除；
    该回合 self_review 还把线上 systemd 验收步骤写进了 skill `checkpoint-durability-resume`。
    → **崩溃续跑已从代码/隔离环境验证到生产部署验证，无剩余待验项**；`46f2a1e` 与 `73a7bc4` 随此次重启上线。

- v0.74.0（prompt 回归门 + 影子技能库修复）：
  - `agent3 prompt-check [PATH…] [--json]`（`core/prompt_check.py` + `cli/promptcheck.py`，零模型费用）：
    harness 树查必备段落（`## Your harness` / `## Your own source code` / `## Restarting the gateway (never from the shell)`）
    与硬规则条款（`write_file` / `request_restart` / `systemctl restart agent3-gateway`），对 `build_system_prompt()` 拼装结果再验一次；
    技能容器查技能表卫生（frontmatter、`name`==目录、`description`≤60、重名、`skills/skills` 影子库、深层 `SKILL.md`）。
    默认目标 `self/` + `~/.agent3/skills`；`tests/test_prompt_check.py` 6 项进 CI（全套 804 passed）。
  - **当场抓到的真 bug**：self-review `apply_actions(extra_roots=[user_skills_dir()])` 把库当 harness 树，又拼 `skills/`
    → 写到 `~/.agent3/skills/skills/<name>/SKILL.md`；`_overlay_skills` 的 `rglob` 又把它镜像进每个会话工作区，
    技能表同名两条（stale 影子副本）。修：`_skills_base(root, tree=…)`（工作区恒为树、extra root 非树即容器）、
    `skills/skills` 基址拒写；`tests/test_self_review.py` 断言库容器不使用 `skills/` 子目录。
    线上清理：`~/.agent3/skills/skills/*` 内容与库一致后上移并删除影子目录；会话工作区 `skills/skills/` 删除。
  - 4 条内置技能 description 84–124 字 → ≤60（`self/skills/` + 线上工作区）。

- v0.74.1（会话工作区跟随 harness 升级）：
  - 根因：`TurnEngine.workspace_for` 对已有工作区只补缺失文件，`self/` 的改动（`## Restarting the gateway` 段、
    技能 description）永远进不了老会话；线上实测 15 个历史会话工作区的 `systemprompt.md` 仍缺该段。
  - 修：`_sync_tree` + `<workspace>/.agent3/seed.json`（每个种子文件的 sha256）。内容 == seed → 跟随 `self/` 升级；
    哈希变过 → 标 `<edited>` 永不覆盖；无 seed 的旧工作区 → 一次性采纳上游并把旧文件备份到 `.agent3/seed_backup/`。
  - 测试 2 项（`tests/test_turn_engine_extra.py`）；全套 806 passed，ruff（src/tests）/basedpyright 0。
- v0.74.3（CI 重新变绿）：
  - 现象：GitHub Actions `ci.yml` 从 v0.73.2（`8ee3b5b9` 加 basedpyright 门）起**每次都是 Type check 步骤失败**，
    后面的 Tests / OSV 全被跳过（release.yml 不受影响，v0.74.0–0.74.2 release 都是 success）。
  - 根因：CI 是 `pip install -e .`，setuptools 用 meta-path finder（`__editable___agent3_*_finder`）映射 vendored `harness2`，
    类型检查器跟不进 → 所有 `from harness2…` 报 `reportMissingImports`；本地能过只是因为 shell 里有
    `PYTHONPATH=/data/agent3/third_party/harness2`（CI 没有）。
  - 修：`[tool.basedpyright] extraPaths = ["third_party/harness2"]`；
- v0.74.4（事故复盘 + 防复发）：23:43 v0.74.3 排的重启让网关起不来，systemd 203/EXEC 循环 132→137 次、12 分钟
  - 根因：上一轮我为确认 CI 行为执行过 `/data/envs/agent3/bin/python -m pip install -e . --no-deps --prefix /tmp/pfx`。
    pip 在装新包前先按 RECORD 卸载了环境里已有的 agent3 0.28.2（**删掉 /data/envs/agent3/bin/agent3 和旧 .pth**），
    新文件只落到 /tmp/pfx。运行中的进程没受影响，所以直到 23:43:56 排重启才暴露 203/EXEC。
    23:55:51 人工（停服务 → 重装 → 起）恢复；PID 422915，`agent3 doctor` 可查。
  - 防复发：`self/plugin/env_guard.py`（内置 harness 插件，热加载 + 随 seed 同步到所有会话）PreToolUse 拦
    `execute` 里改到运行中 venv 的 pip install/uninstall（裸 pip/python -m pip 按 PATH 解析、env bin 下的解释器、
    `--prefix/--target` 指向 env 都算）；`AGENT3_ALLOW_ENV_MUTATION=1` 是维护口子。
    `agent3 doctor` 新增 `entrypoint` 检查（`<venv>/bin/agent3` 缺失直接 FAIL 并提示 203/EXEC）。
    顺带修 `test_status_cli` 跨午夜 flake（ts 用当天 12:00）。
`env -u PYTHONPATH basedpyright` 本地 0 errors，
    `ruff format --check` 217 files ok，覆盖率 90.5% ≥ 90 门；推 `c4d512a` + tag `v0.74.3` 后 CI run 52991860336
    **9 步全绿**（首次自 10:54 的 c2d8b53f 起），release run 同步 success，GitHub Release v0.74.3 有 whl/tar.gz/SHA256SUMS。

**2027-01-01 服务器入侵善后（LILITH_VITE_V3 / v39 蠕虫，已清理并加固）**
- 来源：公网暴露的 root 运行的 Vite dev server（`/MemoryPanel/web` 0.0.0.0:5173，vite 6.4.3 = CVE-2026-140097，CISA KEV），
  2026-12-11 10:37:58 首批恶意请求（`/@id/__vite-browser-external:` 注入）、同秒 sshd reload 装 `AuthorizedKeysCommand` 后门。
  组件：`/usr/lib/.node_init.cjs` 全家（NODE_OPTIONS 注入 profile + 95 个 node_modules 文件被注）、HTTP 后门（ed25519 头）、
  C2 164.68.100.175:19902、Claude 凭证外传 161.97.88.80:28891（未命中，机器上无该凭证）、`/etc/cron.d/sys-node-sync` + `/var/tmp/.node-cache/.wd.sh`
  XMRig（伪装 node-gyp-worker）、SSH 后门 `ssh-key-verify`。爸爸 2027-01-01 排查确认**无凭证泄露**。
- 清理：cron/cron.d/.node-cache/ssh 后门/profile 注入行/所有 .node_init.cjs/95 文件的注入片段/`.vite/deps` 缓存全删，
  重启 memory-panel-{web,api,knowledge}+memory-core，全盘 rg 无残留、无 C2 连接、10 分钟无复现。
  坑：活着的 node 进程会把 `.node_init.cjs` 写回 → 必须 停服务 → 清文件 → 再起。
- 加固（2027-01-01）：`/etc/ssh/sshd_config.d/00-00-hardening.conf`（`PermitRootLogin prohibit-password`、`PasswordAuthentication no`、
  `KbdInteractiveAuthentication no`、`MaxAuthTries 3`、`AuthorizedKeysCommand none`，文件名排序在 `00-ctims.conf` 之前才生效；
  同改 00-ctims.conf / 50-cloud-init.conf / 主配置）；临时 ed25519 密钥实测 pubkey 登录 OK、密码被拒（`Permission denied (publickey)`），
  日志从 `Failed password` 变 `Connection closed by authenticating user … [preauth]`（原来 ~5.8 万次/天爆破）。
- `0.0.0.0:8899` 的 `python3 -m http.server`（12-11 起，`/tmp/gd` 发 godot.zip）已 kill。
- `0.0.0.0:9900`（Hermes A2A，peer token 鉴权、供 10.144.0.59/63/50 与 agent3 用）：`/etc/nftables.conf` 加
  `iif lo accept` + `ip saddr 10.144.0.0/24 tcp dport 9900 accept` + `tcp dport 9900 drop`，`systemctl enable --now nftables`（重启后仍生效）；
  本机 127.0.0.1:9900 与 10.144.0.238:9900 实测 200。
- MemoryPanel Web：vite 6.4.3 → **6.4.6**（`npm install -D vite@6.4.6`，package.json+lock 更新），systemd dropin
  `10-bind-localhost.conf` 让它只绑 127.0.0.1:5173；重启后 `VITE v6.4.6 ready`、`curl 127.0.0.1:5173` 200。
- 待办（爸爸定）：凭证轮换（已确认未泄露，可不做）；vite dev server 长期建议改静态 dist + nginx。

**2027-01-01 隐藏测试层（hidden-test tier）已建 + base 实测：仍然无 headroom**
- 新 tier `hidden`（5 题，`evals/tasks/`）：评分测试全在 `check.py` 里、不进 workspace。
  - `hidden-duration-parse`（9 条：复合/单位大小写/小数必须最后/整数秒总长/非法输入全 ValueError）
  - `hidden-inventory-bugs`（8 条：FEFO 同到期日按 id 升序、零库存批次移除、超发抛 InsufficientStock、
    half-up 舍入且只对总额舍一次、到期日当天可用、expiring_by 边界、输入不可变；可见测试全绿=诱饵）
  - `hidden-ratelimit-state`（8 条：初始满桶、tokens() 纯查询、refill 夹在 capacity、负数/回退时间 ValueError、
    cost>capacity 拒绝但仍 refill）
  - `hidden-cron-next`（12 条：Vixie 语义 DOM/DOW 同时受限=OR、*/n 与 a-b/n、a/n 非法、名字与 0/7=周日、
    @宏、2 月 29、5 年内无解 ValueError、严格大于 after）
  - `hidden-change-request`（27 条：一个 5 模块 invoicing 包的 27 条 change request，跨改 5 个文件）
  `verify_tasks.py` 41/41（空工作区必不过、reference 满分）；`tests/test_eval_tasks.py` 断言 41 题 / 6 hard / 5 hidden。
- **base（deepseek-flash）实测：5 题全满分**（hidden-v1 三题 9/9、8/8、8/8；cron 12/12；
  change-request 27/27 两次——15 条版本 15/15，扩到 27 条后 27/27）。花费 ¥3.14
  （2,784,481 prompt + 89,845 completion）。→ **正确率维度对 deepseek-flash 已饱和，无 headroom。**
- **关键发现（可用的 headroom 在效率轴）**：这 5 次 base 全部以 `GraphRecursionError: recursion limit 64`
  结束（31 次模型调用上限），即**步数预算被烧光**——即便分数满分，回合也是被截断的。change-request（27 条）
  用了 47 次工具调用 / 31 次模型调用 / 641k~776k prompt tokens。→ Harness² 的对照应改口径为
  「同分下更少步数/tokens/时间」，这与 PLAN 里「成本效率」维度一致。
- **2027-01-01 效率轴对照已做（爸爸：「你看着搞吧」）——第一次测出真实 headroom**

  | arm | 分数 | 模型调用 | 工具调用 | prompt tokens | 费用 | 墙钟 | 撞步数预算 |
  |---|---|---|---|---|---|---|---|
  | base（stock BASE_PROMPT） | 5/5 · 64/64 | 144 | 178 | 2,365,816 | ¥2.6702 | 313s | 3/5 |
  | **lean**（`evals/harnesses/lean`） | 5/5 · 64/64 | **39** | **52** | **425,158** | **¥0.5494** | **105s** | **0/5** |
  | lean 复跑（lean2） | 5/5 · 64/64 | 46 | 56 | 510,441 | ¥0.6370 | 116s | 0/5 |

  → 同分下 **模型调用 −73%、费用 −79%、prompt tokens −82%、墙钟 −66%**，两次独立复跑一致，0 次撞预算。
  报告：`evals/results/eval-hidden-efficiency-20270101.json`（逐题行 + delta）。
- lean harness 的 3 个文件（同一 surface：systemprompt.md / guardrails.md /
  tool_descriptions/tool_guidance.md）只写了「怎么少花步数」，来源是 base 轨迹里的真实浪费：
  ① 空转探索 harness 脚手架（`ls plugin/ scripts/ skills/ sub_agents/`、读空的 guardrails.md）；
  ② 一次一个 read_file（改成同一回合批量读）；③ 写完再整文件重写（改成一次 write_file + 窄 edit_file）；
  ④ 反复跑 ruff/mypy、给自己的临时测试脚本改到 lint 干净；⑤ 自己在 spec 之外发明边界要求
  （duration-parse 那轮为了 CPython 4300 位 int 限制多花 ~8 步）。→ 纯 harness 变更好，只换树、不换模型/temperature/预算/工具面。
- 顺带修 3 个真缺陷（本次提交）：
  1. **步数预算耗尽后轨迹全丢**：`run_agent` 用 `agent.invoke`，`GraphRecursionError` 一抛，messages 直接丢 →
     `trajectory.md` 1 字节、`usage: {}`、eval.json 的 token 合计为 0。改为 `_stream_messages`
     （`stream_mode="values"` 每步收状态，异常时保留最后一份；`last_error` 带回错误），
     adapter 的 meta 现在有 `error` / `prompt_tokens` / `completion_tokens` / `cost_cny` / `harness`。
  2. **hermetic 评测仍在挂网络工具**：`HERMETIC_TOOLS` 漏了 `stt` / `video`（`transcribe_audio`、
     `generate_video` 在评测回合里可用，且注释里声称「no web …」）。补 `stt: False` / `video: False`，
     工具面 19 → 17，system prompt 3519 → 2976 chars；加 `tests/test_evals_adapter.py` 断言逐一关掉。
  3. **`agent3 eval` 缺效率口径开关**：新增 `--tier`（只跑某层）、`--harness <dir>`（换 refined harness 树）、
     `--tag`（arm 名）、`--recursion-limit`，行内写 `llm_calls`/`tool_calls`/`prompt_tokens`/`cost_cny`/
     `stopped_at_budget`，summary 加 `totals` 与逐题费用打印。
- **stage-3 真模型闭环接通（v0.74.6，`agent3 optimize`）**：把 harness2 的 propose→edit→execute→select
  循环接到 `Agent3EvalAdapter`（hermetic 文件面），proposer/selector 都用 in-process `LlmProposer`，
  选中结果交给 harness2 自带 `judge` + `report` 判分；`optimize.json` 逐题写 base/选中分数、
  `llm_calls`/`tool_calls`/`prompt_tokens`/`cost_cny`/`budget_stop`、harness diff（added/removed/
  modified/`always_on_char_delta`）与 proposer 的 `<notes>`。
  - 首跑（`hidden-duration-parse`，k=1 parallel，deepseek-flash，2027-01-01）：
    base **9/9 / 31 次模型调用 / ¥0.5379（撞步数预算）** → 选中的 final `agg1` **9/9 / 20 次 / ¥0.3675**
    （仍撞预算，但调用 −35%、费用 −32%）。优化器自己写的是 `skills/deliverable-check/SKILL.md` +
    `scripts/check_deliverables.py`，并从 base 轨迹的真实时刻补满了空的 `guardrails.md` /
    `tool_guidance.md`（该跑从未写 `answer.txt`；5 次沙箱拒绝后自造 spec 期望）。
    报告：`evals/results/optimize-hidden-duration-parse-20270101.json`。
  - **花费结构（关键发现）**：executor ¥1.6040 + proposer ¥3.8307 = **¥5.4347**，其中 70% 是
    proposer 自己的 3.55M prompt tokens（3 个 propose 会话 + 1 个 experience 会话）→
    下一刀该砍 proposer 会话，而不是 executor。k=1 的 trivial selection 不花 selector 会话，
    但 adoption 后的 `experience.*` 仍是一次完整会话。
  - 顺带修：`LlmProposer` 改用 `_stream_messages`（撞步数预算时保住最终文本与 token 用量）；
    `deliverable_files` 只报「跑出来的东西」（staged 且字节未变的 harness/题面文件跳过，
    `execute` 把 staged 哈希写进 `meta.json` 的 `initial`）；`Agent3EvalAdapter.validate_tree`
    参数名对齐 `BenchmarkAdapter` 协议（basedpyright 之前无法把 adapter 赋给协议）。
- **砍 proposer 成本 + hidden 层 sweep（v0.74.7，2027-01-01）**
  - `_PROPOSER_SYSTEM` 加 lean 规则（先 grep 定位再读、同一文件不读两遍、一次回合批量工具调用、
    harness 是文本不跑 pytest/ruff/git、只写 `context/harness/`、改完就停）；`LlmProposer.session_log`
    逐会话记 `llm_calls`/tokens/费用/墙钟/中断错误/首行使命，写进 `optimize.json` 的
    `proposer_sessions` 并打印一行摘要。
  - 同一道题前后对照（`hidden-duration-parse`）：proposer **¥3.8307 → ¥1.3017**，3.55M → **1.11M**
    prompt tokens（−69%），4 会话 55 次模型调用（最大 18）；整跑 ¥5.4347 → **¥2.2880**。
    报告：`evals/results/optimize-hidden-duration-parse-lean-20270101.json`。
  - **踩坑**：把 `--proposer-recursion-limit` 默认值降到 40 → 大题的 compose / experience 会话
    2/8 撞 `GraphRecursionError`（一次白花 ¥1.8），默认值保持 80。
  - hidden 层 sweep（5 题，k=1 parallel，executor 预算 64，共享 library）：**5/5 全过**，且选中的
    harness 每次都把 executor 模型调用砍半 —— duration-parse 18→14、cron-next 23→10、
    inventory-bugs 16→9、ratelimit-state 14→7、change-request 保持 base（27/27）。无预算撞墙。
    后三题 executor ¥2.61 + proposer ¥6.85 = **¥9.47**（proposer 约 ¥2.28/题，仍是最大一笔）。
    报告：`evals/results/optimize-hidden-rest-lean-20270101.json`。
- **缓存命中计费 + 真实花费（v0.74.9，2027-01-01）**
  - `cost_cny(model, prompt, completion, cache_read_tokens=0)`：`prompt_tokens` 里的缓存命中部分
    按 `CACHE_HIT_RATIO = 0.1` 计费（DeepSeek 命中 ¥0.1/M vs 未命中 ¥1/M）。`sum_usage` /
    `_usage_from_messages` 带出 `cache_read_tokens`；trace span、`trace.summarize`、eval rollout
    `meta.json`、`LlmProposer.session_log`、optimize 汇总都记录它，打印时给出命中率。
  - **实测（hidden 3 题，3/3 all-pass，executor 调用 72 → 32）**：executor 输入 95% 命中，proposer
    92% 命中。同一跑两种计法：executor ¥3.7961 → **¥0.9718**，proposer ¥7.2639 → **¥1.9352**，
    合计 ¥11.0601 → **¥2.9070**。结论：之前"proposer 是 executor 的 4.2 倍"是标价假象，真实约 2 倍；
    一轮 3 题 sweep 约 ¥3，重复采样做方差完全负担得起。报告：
    `evals/results/optimize-hidden-cache-20270101.json`。
  - executor 总 token 改从 span（`meta.json`）汇总，不再用 `substrate.last_usage`：压缩会裁掉
    消息列表，有一跑 last_usage 记 252,770 而 span 记 803,841（命中率一度显示 108%）。
  - **同配置重复 3 次**（hidden 3 题，k=1 parallel）：每次 3/3 all-pass；executor 调用 72→32、
    84→39、102→50，**9/9 组 chosen 都低于 base**；花费 ¥2.9070 / ¥2.6406 / ¥3.4663，均值 **¥3.00**。
    base 自身的跑间方差和效应一样宽（ratelimit-state base 23/27/46 次），小幅 proposer 改动仍需
    重复采样。报告：`evals/results/optimize-hidden-cache-repeats-20270101.json`。
  - 遗留（有意未动）：线上会话账本（`/cost`、ops 汇总、`turn_engine._usage`）仍按标价计费。

- **reflection 池去重 + hard 层 sweep（v0.74.8，2027-01-01）**
  - harness2 fork：`reflect_adoption` 的 pool 不再带 `rollout`（候选轨迹已在
    `context/rollouts/`），`_write_pool` 于是只写 `harness/` + `harness.diff`；
    `ContextTree.pool_rollouts` + `layout` 文案同步。实测 reflection 池 300K → 196K 字符，
    磁盘上不再有 `pool/*/rollout.md`。
  - **hard 层 6 题**：6/6 全过（评分轴同样饱和），executor 模型调用 **74 → 52（−30%）**：
    dst-business-hours 12→6、dual-machine-schedule 14→9、hard-ledger-audit 8→**13**、
    long-context-supersession 8→8、multi-bug-suite 22→10、stateful-inventory-replay 10→6。
    executor ¥2.8666 + proposer ¥12.0374 = ¥14.9040。
    报告：`evals/results/optimize-hard-20270101.json`。
  - **hidden+hard 合计 13 组 base→chosen：executor 调用 205 → 124（−40%）**，全部仍 all-pass；
    11 组变好、1 组持平、1 组变差（hard-ledger-audit 8→13）。
  - **结论修正**：单样本 A/B 看不出 proposer 的节省 —— pool 去重后重跑 3 题 hidden 仍然 3/3 全过，
    但花费反而升高（executor ¥2.61→¥4.02，proposer ¥6.85→¥11.66），而这次改动根本碰不到的
    propose 会话也每调用多 30–50% prompt tokens → 这个环路的运行间方差大于本次改动的影响；
    如实记录在 `evals/results/optimize-hidden-dedup-20270101.json`，不宣称省钱。
- 下一步：单样本噪声已确认是主要障碍 —— 要么在同题上做 k=2/3 重复测（每轮 hidden 3 题约
  ¥10–16），要么降低 proposer 的方差来源（当前每调用 25k–50k prompt tokens，主要是重复读证据）。

**接下来按顺序做这三件（每次开工前先读本节，做完就更新本节）**
1. 真机验收欠账 —— **已收口（2026-12-31，无待验项）**
   - [x] v0.73.7 上线真机验收（22:37:27 重启，MainPID 365206，`agent3 --version` = 0.73.7）：
     `agent3 metrics --output gateway_runs --days 1` → 88 turns / 5.7% 错误 / ¥177.58 / p95 997.5s；
     `agent3 otel status` → available_spans 3090；`agent3 otel export --dry-run` → spans=3096 traces=88 ok；
     线上回合进行中 `<session>/inflight.json` + `graph_state.pkl`(257KB) 正常写入；其余会话目录无残留（无 inflight/graph_state）。
     历史 5 个错误全是老版本（v0.73.2 前）的 32 分钟墙钟超时 ×1 + 150 recursion limit ×2 + 1 分钟超时 ×2，非新代码。
   - [x] v0.73.0 复盘通知独立消息 —— 19:50:24 `self-review … turn=94 changes=1` → `review notice pushed … chars=71`（线上实测，回复先到、通知单独一条）
   - [x] v0.65 编码反馈链（2026-12-31 19:55 QQ 真回合，obs 同步落 `events.jsonl`）：写语法错 .py → `[agent3 lint] syntax error line 1` + `[agent3 lsp] ERROR`；写干净 .py 带未用 import → `[agent3 shell lint] F401×2 + F841`（ruff）+ `[agent3 lsp] WARN`（basedpyright）；`patch` 三级模糊（`fuzzy-indent`）命中；对未读文件 `edit_file` → `Blocked by agent3 coding guard … has not been read in this session`（obs `code_guard_block reason=unread`）。
     - 顺带修 3 个真缺陷（v0.73.1 `cd6eb8b`）：① ruff 干净的输出 `All checks passed!` 被当成 issue 回注（每次合法写入都报假错）→ 过滤成功行；② `patch_text` 模糊匹配丢尾换行（ruff W292）→ 保留块尾换行；③ LSP 默认只回 ERROR（`AGENT3_LSP_WARNINGS=1` 开 WARN，之前严格模式每次写都塞十几行 WARN）。另修 `test_tool_search` 进程注册表未隔离（宿主机 `~/.agent3/processes.json` 有真实进程时必挂）。
   - [x] v0.66–0.68（2026-12-31 19:56 QQ 真回合）：`coding_context` 在仓库工作区渲染正常（`/data/agent3` → Workspace/Project files/pip/verify 命令/git/AGENTS.md）；**QQ 会话工作区无 AGENTS.md/git → 该段为空**（生产 QQ 默认不注入，要注入得起在仓库工作区跑）；`delegate_task` 2 任务批并行 output_schema 校验通过（`2/2 task(s) succeeded (concurrency 3, 1.19s)`，各回 `{"n": 391}` / `{"n": 303}`）；`process_start(pty=true)` + `process_send`（PTY 回显 + `GOT:hello-pty`）+ `process_output` + `process_kill`，`process_wait` 拿到退出码 `code=3`。
   - [x] v0.60 `/voice` 已由 2026-12-30 QQ 真机覆盖（turn 13/14 语音已送达）：`MEDIA:<mp3>` 与 `/voice` 走同一条 `tts.synthesize` + `outbound_part` 投递链路，剩余仅 `/voice on|tts|off` 开关本身（`voice.txt` 持久化，`tests/test_chatops_extra.py` 覆盖）。
   - [~] v0.63 上游类 `/reasoning` `/fast`、`/moa`、`/rollback`：**爸爸 2026-12-31 决定不专门验**，等真实场景自然覆盖；单测已覆盖（`tests/test_chatops_extra.py` 31 项）。
   - [x] v0.71 入站图片/语音落盘 + 回合后自动 retain：Hindsight bank `agent3` 实查有上一回合答案抽取的记忆（如「助手计划先报预算后再跑 Harness² 闭环实跑」「首次发布需打 tag `v0.73.0`」）→ 自动 retain 生效；顺带发现并修掉观测盲区：后台线程不继承 contextvar `session_dir`，`self_review` / `memory_autosave` 的 obs 事件一直丢（v0.73.2 显式绑定后写回 `events.jsonl`）。入站语音靠 QQ 自带转写（已验证可用）；入站图片落盘等真实场景出现时顺带验。
2. Harness² 闭环通不通 —— **爸爸 2026-12-31 定调：难题集不着急（还很遥远）、自评测没价值；换别的方式看核心流程**
   → 用**零成本确定性链路**当闭环探针（不造题、不花 API）：`agent3 demo`（DeterministicProposer + ScriptedHarnessModel）
   产出的 refined harness 进 library，链路自己产出的 base run vs 选中 run 逐题判分。
   - [x] v0.73.3：`agent3 demo` 打印 + 写进 `demo.json` 的 `score`；实测 `--k 1 --mode both` → 3 tasks / 0 failed /
     21 executions / 24 editor calls，**base 0/6 → refined 6/6**（agg 与 seq 各 3 题）；`tests/test_bench_cli.py` 断言
     base_pass 0 / refined_pass 3 / chosen_is_base 全 False。→ propose→edit→select→adopt→library→判分 这条闭环零成本可复现。
   - 真模型链路（stage-1）已跑过 1 题 ¥1.34；重跑属花钱动作，先报预算。真模型「优化增益」对照组暂不做。
3. 首次打 tag 发布 —— **已做（2026-12-31 20:46，tag `v0.73.3` @ `058683b`，origin+gitee）**
   release run #52967128482 `success`（9 步全绿：版本校验 / build / 干净 venv 装 wheel 并 import agent3+harness2+`agent3 --version` / SHA256SUMS / Release）。
   GitHub Release v0.73.3 已上线：agent3-0.73.3-py3-none-any.whl (602 KB)、agent3-0.73.3.tar.gz (811 KB)、SHA256SUMS.txt。release.yml 发布链首次真跑验通。

候选（有空再做）：~~6 个待拆长函数~~、~~4 个 PLR0913 宽签名~~（v0.73.6：config dataclass + `**overrides`，TECH_DEBT 清零）、~~docs 站点~~（v0.73.5：`docs/` 11 页 + `mkdocs.yml` + docs workflow + `tests/test_docs.py`；Pages 需在仓库设置里指向 gh-pages）、~~prompt 回归集~~（v0.74.0：`agent3 prompt-check` + `tests/test_prompt_check.py`，见下）、PyPI 发布（无凭据）。

- **v0.75.0 / v0.75.1 / v0.75.2（2027-01-01）：线上会话账本按缓存命中价计费**
  - v0.75.0（`98aaff3`）：`cache_read_tokens` 接进线上全链路 —— `TurnBudget`（middleware / wrapup /
    recursion-wrapup span 从 `input_token_details.cache_read` 取）→ `TurnEngine._usage` 桶（新增
    `_usage_bucket`，主回合 / delegate 子任务 / `_add_usage` / `/btw` `/review` `/plan` `/blueprint`
    `/moa` `/init` / 后台 self-review / `_record_failure` 全部 `cost_cny(model, pt, ct, cr)`）→
    `session_usage()` / `ledger.build_manifest` / `ledger.summarize` / obs 事件 → 展示（`/usage`
    「输入缓存命中 N（90%）」、`/footer` `hit 93%`、`agent3 usage` 命中率、`agent3 agent` one-shot 与
    REPL `/cost`）。旧 session/branch 快照缺字段读 0。
  - v0.75.1（`c17c95b`）：`agent3 usage` 的命中率只按「有 `cache_read_tokens` 字段的行」算 + 标注
    `N older rows predate cache_read_tokens (list price)`，无数据的日子印 `hit n/a`（此前 107 条旧行全印
    `cache-hit 0%`，把"缺字段"当成"没命中"）。**没做历史回填**：`messages.archive.jsonl` 里虽有
    `response_metadata.token_usage.prompt_cache_hit_tokens`，但逐回合对齐 ledger 有损（compaction /
    辅助调用 / delegate 拆分），88 行只精确对上 16 行。
  - v0.75.2（`a3c49ef` + `3da7254`）：修日级行被旧行稀释（分子的命中只来自新行、分母却含旧行
    5100 万 tokens → 明明 96% 印成 `hit 0%`）：`_bucket` 加 `priced_prompt_tokens`，
    测试 `test_usage_day_hit_ignores_legacy_rows_on_the_same_day`。`3da7254` 补回被漏掉的
    `__init__.__version__`（pyproject 已 0.75.2 而常量还是 0.75.1，release.yml 会在打 tag 时炸）
    + 新增 `test_package_version_matches_project_version` 把漂移挡在 CI。
    **踩坑**：改 pyproject 版本号必须同步改 `requirements.lock.txt` 第一行（`test_lockfile` 会挂）
    和 `src/agent3/__init__.py` 的 `__version__`（只有 release.yml 检，本地 CI 不检 → 已补测试）。
  - 测试：`tests/test_usage_cache_pricing.py` 7 项；全量 832 passed / 73 subtests；ruff + basedpyright 0。
  - 已重启上线（MainPID 599215 → 613935 → 620896），两个版本都推了 origin + gitee。
  - 未做（有意）：历史 ledger 不回填（旧行仍标价，总计 ¥247.95 偏高）；`agent3 metrics` 直接读行里的
    `cost_cny`（新旧混合，跨天对比要看清是哪天之后）。

## 现状（2026-12-31，v0.32.1 快照）
- **评测 v1（简版，auto-graded）**：`evals/tasks/` 5 题（ledger-rules / rates-bugfix / intervals-bugfix /
  log-report / email-extract）+ `agent3 eval`；base(deepseek-flash) 实测 **5/5 全过**（258,762 tokens ≈ ¥0.29）
  → 现在是回归集，不是区分集（要 headroom 得再加難题）。
- **Hindsight 已接上**：本机 127.0.0.1:18899（systemd `agent3-hindsight.service`，PG16+pgvector 0.6.0 库
  `hindsight`，LLM=deepseek-flash，embeddings=ONNX multilingual-e5-small，reranker=rrf）；retain→recall
  实测通过（4 条中文记忆），deepagents agent 调 memory_recall 工具成功；`agent3 memory` CLI 可用。
- harness2 demo 已跑通：`harness2-demo --k 2` → 2 tasks, 0 failed, 28 executions, 32 editor calls。
  产出结构见 `/data/agent3/demo/`（base/systemprompt.md、LongTermMEMORY.md、guardrails.md、
  tool_descriptions/tool_guidance.md、scripts/summarize.py；runs 下有 selection.json 带
  experience{cue, lesson, evidence}）。
- deepagents 0.7.58 已装（`/data/envs/agent3` venv，**python3.14**；记忆服务用 `/data/envs/hindsight` 仍为独立 3.12 环境），`create_deep_agent(...)` 签名关键面：
  `system_prompt`, `tools`, `middleware`, `subagents`, `skills: list[str]`, `memory: list[str]`,
  `permissions`, `backend`, `interrupt_on`。
  → 这些正好映射成 Harness² 的 `SurfaceSpec`（always_on / skill_dir / subagent / scripts / plugin）。

## 网关产品层进度（2026-12-31，v0.22 – v0.24）
和 Hermes 对齐「IM 里的使用体验/可靠性」，这几版都在网关（不是 Harness² 主线）上做：

| 版本 | commit | 内容 | 验证状态 |
|---|---|---|---|
| v0.22.0 | `9fe2e08` | `--auto-approve-tools` 白名单（默认 `execute,process_start`）：白名单工具不再走聊天审批 | 线上实测（每轮 execute 均 allow） |
| v0.23.0 | `8f8d76b` | 延后自重启：`request_restart` 工具只排队，回复送出 / cron 推送 / A2A 响应写出后才 spawn 重启；`security.py` 拒绝 shell 里的网关自重启（`_is_self_restart`），引导用工具 | 线上实测（04:36 一次重启；`systemctl restart agent3-gateway` 被 DENY） |
| v0.24.0 | `0e6e34b` | live turn feedback：`core/progress.py` 心跳（`⏳ 正在处理——N 分钟，第 i/m 步，activity`，`AGENT3_HEARTBEAT_SECONDS` 默认 180，0 关闭）、`core/steering.py` 中途纠正（模型调用边界注入 `HumanMessage`，不杀回合）、`channels/notices.py` 停机/上线通知（`gateway_runs/lifecycle_chats.json` 3 天窗口最多 20 条 + `restart_pending.json` 标记）、SIGTERM/SIGINT 优雅停机 | 单测 11 项通过；心跳/steering 已真机验证（见下方清单）；重启/上线通知链路已完成（单测+逻辑验证） |
| v0.25.0 | `15b30fa` | 稳定性补课：inflight write-ahead + 启动恢复被中断回合（transcript 行 + 聊天通知）、`AGENT3_TURN_TIMEOUT_SECONDS` 回合看门狗（模型/工具边界协作式中止）、回退模型带自己的凭据（env → Hermes `fallback_model` 块）、网关 `<config>.env` 文件 | 单测 18 项通过；回退模型 `deepseek-chat` 实测可用；崩溃恢复/看门狗待真机验证 |
| v0.26.0 | `f49cb29` | `agent3 doctor`（只读自诊断，`--live` 三个有界探针；`--config` 加载 `<yaml>.env`）；回退模型 env 覆盖不再继承 Hermes 块的端点/凭据 | `tests/test_doctor.py` 23 项 + `test_recovery.py` 20 项；本机 15 项检查 12 ok / 3 warn / 0 fail |
| v0.27.0 | `4bc617b` | 停止开关 `core/switch.py`（pause/resume + 熔断器）、聊天命令 `/pause /resume /status /stop`（pre-lock）、`TurnProgress.request_abort`/`TurnAborted` 协作式中止、`agent3 pause|resume` CLI、`doctor` 的 switch 检查 | `tests/test_switch.py` 44 项 + `test_doctor.py` 24 项；全套 471 → 472 项全绿；冒烟：CLI 暂停/doctor 显示/恢复 |
| v0.28.0 | `599a709` | 身份层：可选 SOUL.md / USER.md 身份块前插 system prompt（`core/identity.py`）；长期记忆归 Hindsight，无 MEMORY.md 身份文件 | `tests/test_identity.py` |
| v0.28.1 | `bf0cb0a` | 回退模型提示：主模型失败、备用模型答完时，回复开头加 `🔄 主模型（…）调用失败，本轮由备用模型 … 回答。` 并写入 transcript | 单测 2 项；真机探针实测 |
| v0.28.2 | `1604dd1` | `gateway._fallback_substrate_for` 透传 `fallback_base_url/fallback_api_key`（此前丢掉 → 备用模型永远用主凭据，换 provider 或主 key 失效时根本救不了） | 单测 1 项；真机探针（主 key 故意错 + 回退 key 真）= `深层回退成功 + 🔄 前缀 + session.json model=deepseek-chat` |

已闭环（2026-12-31 04:56）：通知链路 `request_restart` → SIGTERM → 「网关正在重启」→ `restart_pending.json` → 起来 2s 后「已重新上线」→ 清除标记（journalctl `shutdown notice sent to 1 chat(s)` / `online notice sent to 1 chat(s)`）。

尚未验证 / 待办（网关侧）：
- ~~崩溃恢复真机~~ ✅ 05:34:39 `recovered 1 interrupted turn(s) from the previous run` + `interrupted-turn notice sent to 1 chat(s)`（探针在 `sessions/crashprobe01/inflight.json`，独立目录才不会被当回合 own 的 inflight 清掉）
- ~~回合看门狗真机~~ ✅ 05:39:07 / 05:40:48 `turn watchdog fired … timeout=90.0s`，聊天回 `⏱ 本回合已运行超过 1 分钟上限（AGENT3_TURN_TIMEOUT_SECONDS），我中止了这一轮。`
- ~~回退模型链线上触发~~ ✅ 进程内探针（bad primary key + real fallback key）`falling back to model deepseek-chat` + `🔄` 前缀
- ~~心跳真机触发~~ ✅ 05:32:51 等 `heartbeat session=… iteration=… activity=…`（临时 `AGENT3_HEARTBEAT_SECONDS=45`）
- ~~真机 steering~~ ✅ 05:36:17 / 05:40:00 `steering inbound session=… chars=13/5`
- 阈值已恢复默认：`AGENT3_TURN_TIMEOUT_SECONDS=1800`，`AGENT3_HEARTBEAT_SECONDS` 行已删（心跳 180s）
- ~~`ruff format --check src tests`~~ 已做（3139d4b `ruff format src tests`）；`ruff check` 全清
- 安装 metadata 版本：以 `agent3 --version`（读 `__init__.__version__`）为准；editable 安装未重装时 `importlib.metadata` 可能滞后（0.32.1 快照核对）

## Harness² 需要补的三样东西（它的 SUBSTRATES 只有 oc/cx）

**状态（2026-12-31）**：1 已做（`core/substrate.py::DeepAgentsSubstrate`：surface/materialise/execute/read_trajectory/preflight，
`core/surface.py::DEEPAGENTS_SURFACE`）；2 部分（`bench/bench.py::Agent3LedgerAdapter` 3 题 demo，
`bench/evals.py::Agent3EvalAdapter` + `evals/tasks/` 5 题 auto-graded）；3 已做（v0.29.0 + v0.29.1：harness2 `CHANNELS` 加 `openai`，`resolve_channel_model` 接受裸模型 id；
`Proposer` 新增 `inprocess_runner` 注入点，`_openai` 直接委托它，缓存/重试/审计/并发/workspace 收割
全走 harness2 公共流程；`LlmProposer` 删掉 `call()` 覆写，只管在 `__post_init__` 里挂 runner；
`agent3 run` 传 `ChannelSpec("openai", <model>)`）。
阶段 0 全链路实测：`agent3 demo` → 3 tasks / 0 failed / 21 executions / 24 editor calls（零成本），且 `score` 对比 base 0/6 → refined 6/6（v0.73.3）。
1. `DeepAgentsSubstrate`（实现 `substrate/base.py` 协议）
   - `surface()` → SurfaceSpec（systemprompt.md、skills/、subagents/、scripts/、guardrails.md）
   - `materialise()` → 落成 deepagents 能读的 workspace（AGENTS.md/skills 目录）
   - `execute()` → `create_deep_agent(...)` 跑一个任务（sandbox 目录、限制工具）
   - `read_trajectory()` → 把 messages 渲染成 shared grammar
   - `preflight()` → 检查模型 key / 环境
2. `BenchmarkAdapter` + 评测集（20–30 题，含自动判分：pytest / 文件产物 / 状态断言；
   少量 LLM 判分题双模型交叉）
3. proposer channel：`harness2/core/spec.py` 的 `CHANNELS = ("claude_cli","opencode")` 写死了；
   加一个 OpenAI-compatible channel（指向 aimeld 的 /v1 或 deepseek key）

## 记忆层：Hindsight（2026-12-30 定）
- 仓库 `hindsightai/hindsight`（原 vectorize-io/hindsight），MIT，77,191 star / 9,332 fork，
  2025-10-30 建，2026-12-30 仍更新，324 open issues，论文 arXiv:2512.12818。
- 形态：`hindsight-api` 服务（Docker `images.hindsight.ai/hindsight:latest`，API 8888 / UI 9999；
  或 `pip install hindsight-api`；embedded `pg0` 不需外部 DB）+ `hindsight-client` SDK + MCP
  （`http://localhost:8888/mcp/{bank_id}/`）+ 70+ 集成。
- 与 agent³ 的接法：`pip install hindsight-langgraph` → `create_hindsight_tools(bank_id=...)`
  直接塞进 deepagents 的 `tools=`；或 graph nodes 自动注入/存储；或 "Memory Instructions" 预取。
  deepagents 是 LangChain/LangGraph 栈，正好对口。
- 与 Hermes 的接法：Hindsight 官方出了 Hermes memory-provider 插件
  （`hermes plugins install hindsight` + `hermes memory setup`）——同一套记忆后端可同时喂
  Hermes 与 agent³，做公平对比。
- 模型：`HINDSIGHT_API_LLM_PROVIDER` 支持 deepseek 与任意 OpenAI 兼容端点（可指 aimeld）；
  另有小模型（决策 0.8B / 重排 114M / 嵌入 112M）。
- 待验：真实抽取成本（每次 retain 调 LLM）、小模型下载/资源、benchmark 自报 vs 自测。
- 已验（v0.30.0）：bench 侧召回对比跑通 —— `agent3 memory-eval` 两臂同题（base 无 bank / memory 有 bank），
  3 题 0/3 → 3/3；seed 走 `tools/memory.seed_path`（每文件一个 memory item），实测每次 retain ≈3.8–4k tokens
  （Hindsight 自己的 LLM 抽取成本）。eval rollout 默认 hermetic（只给文件工具 + 记忆工具）。

## 分阶段
- **阶段 0（0 成本）**：demo ✅、deepagents ✅、写 DeepAgentsSubstrate 骨架 + 3 题 demo benchmark
  + deterministic proposer 跑通全链路（不调真模型）
- **阶段 1（需批预算）**：k=1，10 题，真模型（deepseek-v4.1-flash / kimi-k3.2-flash）。
  先跑 1 题测单题成本，再报预算（k=1 ≈ 1 base + 2 probe + 1 compose + judge ≈ 4–5× 单题）
- **阶段 2**：30 题三方对比：base deepagents vs Hermes(sinoclaw) vs agent³(refined harness)
  验收：agent³ 的 pass rate ≥ Hermes + X 点，且不回退；记录 manifest（code commit / model snapshot /
  dataset revision / prompt hash）
- **阶段 3**：若达标 → 固化 refined harness，打 `agent3` CLI（`agent3 -z <prompt>`），
  再考虑 gateway/记忆/多平台等产品层

## 压缩收敛真机验证（2026-12-31，v0.32.0/v0.32.3）
- 真机会话 `gateway_runs/sessions/8f8a0d420881`：v0.32.0 重启后首次压缩 span
  `before_messages=183 → after_messages=79`，`chars_before=187,683 → chars_after=60,797`，
  `tail_chars=58,742`（≤ `AGENT3_COMPACT_TAIL_CHARS` 60,000 预算）、`summary_chars=2,000`（上限）、
  `chunks=1`；压缩后 60.8k 远低于 150k 阈值 → 不再出现「压完还超阈值、下一轮再压一次」的连续空转。
- 另一处顺带修掉：模型 `pwd`/`ls` 看到的是宿主工作区路径，再用该绝对路径调 file 工具会写进
  `<ws>/data/.../workspace/x`（深一层）；v0.32.3 起 `core/paths.py` 把宿主工作区前缀也折叠回虚拟根。

## 风险 / 诚实边界
- deepagents 是 LangChain/LangGraph 栈，pin `<0.8`；体积与依赖不轻（`pip show` 已验证 0.7.58 可装）。
- Harness² 0 CI、2026-11-02 后无 commit；我们 fork 固定版本，不跟上游漂。
- "更强悍"只在选定任务集与选定模型上可测；Hermes 已有的 gateway/记忆/多平台等产品能力，
  agent³ 短期内没有，需要另做。
- 评测卫生：judge 用双模型 + 自动判分兜底，数据集与模型快照写 manifest。

## 全方位碾压验收矩阵（2026-12-30 草案，待逐项填实值）
| 维度 | 判据（怎么算赢） | agent³ 手段 | 现状 |
|---|---|---|---|
| 任务能力 | 固定 30 题评测集 pass rate > Hermes，且不回退 | Harness² 递归优化 harness（per-domain）+ 自建评测 | 未测（现 5 题回归集 base 5/5）；工具面：web_search/web_extract ✅、cron ✅、MCP(百度) ✅、browser(Playwright 10 个工具) ✅、A2A ✅、vision(收图/vision_analyze/回图) ✅、TTS(edge-tts) ✅、session_search/session_read ✅、generate_image(sensenova) ✅、system 安全模式 + QQ 聊天审批 ✅ |
| 成本效率 | 同题同模型 token/$ 更低 | Harness² 精简提示、decision 式延迟工具加载、缓存命中友好 | 未测 |
| 可复现/可审计 | 每次运行有 manifest（commit/模型快照/数据 revision/prompt hash）+ ledger | 自建（Harness² 缺，我们补） | **已做**：ledger manifest + turn manifest + call 级 trace span（v0.31.0；`agent3 trace --calls/--spans`）；与 Hermes 同口径对比未跑 |
| 可靠性 | 失败重试/恢复/断点续跑 ≥ Hermes | deepagents middleware + 自建 ledger | **已做**：LLM 重试/回退模型（v0.11/v0.25，含回退凭据）/回退提示；崩溃恢复（inflight write-ahead + 启动恢复 v0.25）；回合看门狗（v0.25）；停止开关 `/pause /stop /resume /status` + 熔断（v0.27）；延后自重启（v0.23）；**未做**：跨进程断点续跑/checkpoint 回滚 |
| 记忆 | 长期记忆会话召回准确率 ≥ Hermes | **Hindsight**（hindsight-langgraph） | **召回对比已实测（v0.30.0，2026-12-31，deepseek-flash）**：`evals/tasks-memory/` 3 题（财年定义 / 退款结算规则 / 差旅餐补标准，规则只在记忆里、不在工作区）→ 无记忆 **0/3**、有记忆 **3/3**；prompt tokens 144,096→137,295（召回让 agent 不再瞎找）、wall 62.0s→18.1s，¥0.17 vs ¥0.15。一条命令复现：`agent3 memory-eval`（`--seed` 默认 `<tasks-dir>/_seed`）。与 Hermes 的横向对比未做 |
| 多平台 | 平台覆盖 ≥ Hermes | **octop-gateway**（MIT，10+ 平台） | **部分**：gateway.py 已接 octop 12 个渠道实现（QQ/TG/Discord/Slack/Feishu/WeCom/Weixin/DingTalk/WhatsApp/MQTT/小艺/元宝）；**生产只配了 QQ**，其余未实测（2026-12-31 用户明确不搞多平台实测）；Hermes 有 **22 个平台插件**（含 email/signal/matrix/irc/teams/sms/line/mattermost/homeassistant 等）；**无 pairing/准入授权**；重启不丢回复（v0.23 线上实测）、心跳/中途纠正/重启上线通知（v0.24 真机已验证心跳与 steering） |
| 扩展性 | skills/subagents/scripts/plugin 都能加 | Harness² 文件式 harness + 照 octop plugin.yaml 写 loader | **部分**：skills 已通（`skills/<n>/SKILL.md` → SkillsMiddleware）；hooks/plugins 已通（hooks.json + plugin/<n>.py）；A2A v1.0 双向已通；**sub_agents 已接线**（v0.32.2：`sub_agents/<name>/AGENT.md` → deepagents `subagents=`，子代理继承父 middleware/skills，真机 `task subagent_type='researcher'` 实测）；**无插件/skill 市场**（Hermes：2972 条 plugin-catalog + skills 搜/装/curator/bundles） |
| 安全 | 沙箱默认开 + 权限/审批 + egress 限制 + PII/密钥防护 | deepagents permissions/interrupt_on/PII middleware + 参考 octop SecurityPolicy | **部分**：security.py 四档 + 逐段 shell 判定 + 聊天审批（fail-closed）+ guard 脱敏 + egress 元数据拒绝 + kill switch/熔断；边界：**无真沙箱/内核级 egress**（模型客户端直连不经 http.py）；**缺 Hermes 安全产品面**：iron-proxy 凭据注入防火墙、vault（加密凭据自动填充）、secrets（Bitwarden/1Password）、OSV 供应链审计、approvals 历史挖掘、pairing 准入 |
| 观测 | 每次调用都有 trace/成本明细 | 自建 ledger + 与 Harness² 的 judge 分离 | **已做（v0.31.0）**：call 级 span trace（`infra/trace.py` + `core/tracing.py` middleware，最外层，每次模型调用/工具调用一行：耗时、tokens、cost、状态；压缩/wrap-up/恢复三类旁路也记），turn span、ledger `model_calls`、`agent3 trace --calls/--spans N`；未做：OpenTelemetry 导出、跨会话聚合看板 |
| 体验 | CLI/TUI/ACP/Web、会话管理、cron | 自建 CLI + Textual TUI / ACP / Web | **部分**：`ask`/`chat`/`cron`/`trace`/`doctor`/`pause`/`resume`/`tui`/`web` 实测；**ACP 已做**（`channels/acp.py` + `agent3 acp`：session/new/load/list/resume、mcpServers、图片块）；**身份/人格 v0.28**（SOUL/USER/MEMORY 私有文件前置注入）；**IM 心跳/中途纠正/重启上线通知 v0.24**（心跳、steering 真机已验证）；**产品面差距**：CLI 18 个 vs Hermes ~119 个（缺 profile/project/worktree/checkpoints/backup/import/update/logs/prompt-size/insights/usage/monitoring/status/completion/pairing/vault/secrets/security/egress/webhook/kanban/skills/plugins/lsp/verify/desktop/serve/webapp）；无桌面 App |
| 生态 | 第三方插件/skill 可复用 | Hermes 技能（MIT?）兼容 + MCP 生态 | **后续**：MCP 多服务器(HTTP+stdio)已通；无 skills/plugins 搜索安装/目录/curator；Hermes 有 2972 条 plugin-catalog（Portable Agent Plugins v1） |
| 模型接入 | 多 provider 可选、凭据池、回退、MoA、reasoning 档位 | 多 provider 注册表 | **差距大**：agent³ 只读 `providers.deepseek` + 单 fallback（任一 provider）；Hermes 41 个 provider 插件 + OAuth 凭据池 + auth/logout + model/fallback 链 + moa + reasoning 档位 + 本地代理/portal/cloud |
| 语音/视频/电脑操作 | 多模态工具面 | 借鉴/自建 | **缺**：视频分析（video）、视频生成（video_gen）、STT（语音转写）、X 搜索、computer_use（桌面操作）、mobile_device；现有：vision 图理解、TTS、generate_image、browser(Playwright 10 工具) |
| 自动化 | goal/loop/webhook/kanban/clarify/delegation | 自建 | **缺**：/goal、/loop、webhook 订阅、kanban、clarify 提问工具、delegate_task 并发委派；现有：cron、process_*、todo、cognition workflow_*、默认 general-purpose task 子代理 |

> 说明：能力/成本/可复现是**必须自己赢**的 3 层；平台/记忆/生态/体验是**可以借**的层
> （octop-gateway / Hindsight / MCP / Textual），不自己重写。
> Hermes 快照（2026-12-31）：CLI 一级命令条目 **119**、toolset **25**（19 enabled / 6 disabled：video/video_gen/x_search/stt/kanban/context_engine）、平台插件 **22**、plugin-catalog **2972** 条、model provider 插件 **41**；"全方位"= 矩阵每行都要有实测读数，不允许用"感觉"填。
> 实测读数，不允许用"感觉"填。

## Hermes 差距盘点与补齐计划（2026-12-31）
对照对象：agent³ `v0.32.1`（a34788d）vs 本机 Hermes（`/usr/local/lib/hermes-agent`）。
原则不变：**能力/成本/可复现三层先靠自己赢（评测口径优先），产品缺口按波次补**；能借的（octop/Hindsight/MCP/Textual）不重写。

### P0 — 小改动、立刻能补（1 周内）
1. ~~**修 `sub_agents/` 接线**~~ ✅ v0.32.2（`core/subagents.py` + `DeepAgentsSubstrate.subagents`）：`sub_agents/<name>/AGENT.md` → `create_deep_agent(subagents=[...])`，自定义子代理 + 显式 general-purpose 都继承父 middleware/skills（不给的话 `task` 会绕过 SecurityPolicy/hooks）；坏文件/重名/超限跳过。真机：`task … subagent_type='researcher'` 返回 `SUBAGENT_OK`（¥0.0151）；`tests/test_subagents.py` 5 项。
2. ~~**`clarify` 提问工具**~~ ✅ v0.32.3（`core/clarify.py` + gateway `_make_clarifier`/`handle_clarify_inbound` pre-lock）：`clarify(question, options)` 在回合内提问并等用户回复；无通道 → 提示改在最终回复里问；300s 无回复 → 让模型说明假设继续。真机（真模型 + 真 octop ChannelManager）：提问→聊天收到「❓ 我需要你确认一件事」，回「蓝色」1.5s 后 pre-lock 解析、`answer.txt` 落在工作区根。
3. ~~**常用聊天命令**~~ ✅ v0.33.0（`channels/chatops.py` + 网关 pre-lock）：`/new`（归档+清上下文+计数归零）、`/model [名字|reset]`（本会话覆盖，重建 substrate）、`/usage`（模型/轮次/tokens/费用/Hindsight bank）、`/compact`（忽略阈值立即折叠）；忙时状态变更类命令拒绝并提示 `/stop`；`tests/test_chatops.py` 6 项。
4. ~~**`pairing`/准入白名单**~~ ✅ v0.34.0（`channels/pairing.py` + `cli/pairing.py` + 网关 pre-lock 第一闸）：未授权私聊回一次性配对码（`secrets` 8 位、600s、复用、上限 50、消息正文不落盘不记日志），群聊无自助码需 `pairing add`；`paired.json` 0600 原子写+flock、每次入站重读（`approve`/`revoke` 即时生效免重启）、坏文件 fail-closed；`AGENT3_PAIRING_ALLOW` 白名单；`agent3 gateway` 默认开启（`--no-pairing` 关）；`tests/test_pairing.py` 6 项。

### P1 — 模型接入与扩展生态
1. ~~**多 provider 注册表**~~ ✅ v0.35.0（`core/providers.py` + `llm.make_chat_model` 分派 + `cli/model.py`）：`provider/model` 选择；`~/.agent3/providers.yaml` + env 覆盖 > Hermes providers > 内置 10 家；`agent3 model list/show/set`；ledger 记 `provider`。**v0.87.0 移除 litellm**：后端改为原生 LangChain/deepagents 的 `ChatOpenAI` / `ChatAnthropic` / `ChatGoogleGenerativeAI`，`openrouter/moonshot/zai/groq/mistral/xai` 走 OpenAI 兼容 base_url；providers extra 改为 `langchain-openai/anthropic/google-genai`，从环境与 lock 移除 litellm。
2. ~~**skills/plugins 安装与发现**~~ ✅ v0.36.0（`core/skills.py`+`core/plugins.py`+`cli/{skills,plugins}.py`）：Hermes 格式 `SKILL.md` 的 `skills search`（用户库/内置/`--source ~/.hermes/skills`）与 `skills install`（原子安装到 `~/.agent3/skills` 或 `self/skills`，拒绝符号链接/超限，frontmatter name 目录）；`TurnEngine.workspace_for` 自动叠加用户技能库到会话 `skills/`（不覆盖既有/agent 编辑，下一轮生效免重启）；`plugins validate` 静态校验 plugin/*.py 入口与事件字面量 + hooks.json（不执行代码）。真机：search 命中 Hermes 技能、安装 arxiv/grounded-citations 后工作区技能列表增长且指纹变化。plugin-catalog 远端索引兼容留待后续。
3. ~~**安全产品面（可借或小做）**~~ ✅ v0.37.0（`core/security_scan.py`+`core/approvals_review.py`+`cli/{security,approvals}.py`）：`security scan` 走 OSV querybatch+详情、缓存 0600、online/offline（缺失包=未扫描 exit2）、`--fail-on`/`--json`；`approvals review` 只读聚合 approval 事件并给白名单建议（有拒绝/超时/无通道不给），不改策略。评估结论：**不借 Hermes vault_*/secret_sources**（浏览器自动填充凭据库/外接 Bitwarden+1Password 约 2k 行），**iron-proxy 后置 P3**（依赖外部二进制+TLS 拦截 CA）。真机：OSV 30 条漏洞（high8/med7/unk15），生产 16 会话 99 approval（execute 人工46/自动50/超时3）无新建议。

4. ~~**工具按需加载（tool_search / call_tool）**~~ ✅ v0.51.0：`core/tool_search.py` 用 LangChain `ToolSearchMiddleware(loading="dispatch")` 把低频工具族藏起来——`ALWAYS_ON`（web_search/web_extract/clarify/vision_analyze/memory_*/todo_*/session_*/request_restart）常驻，`browser_* / process_* / cognition_* / workflow_* / world_* / a2a_* / mcp_* / kanban_* / cron_*` 与 `text_to_speech / generate_image / transcribe_audio / generate_video / computer_use` 走 `tool_search(query)` 检索 + `call_tool(name, arguments)` 调用；未归类的工具（含用户 extra_tools）永远保持可见，不会被误藏。dispatch 调用在模型响应处被改写成**真实工具调用**，所以审批/安全策略/hooks/loopguard/trace 看到的都是真名（实测 policy 事件只出现 `process_list`，不出现 `call_tool`）。`DeepAgentsSubstrate(tool_search=None|True|False)`，None 读 `AGENT3_TOOL_SEARCH`（默认开）并记 `last_deferred_tools`；system prompt 增 `## On-demand tools` 段落列出被藏的名字（`build_system_prompt(deferred_tools=…)`）；deepagents 认名字 `ToolSearchMiddleware` 会把它移到 stack 尾部（Skills 之后）并下发给子代理。实测（假模型 capture bind_tools）：绑定工具 **47 → 17**，schema **26,472 → 14,817 字符**（每轮省 ~3.9k tokens）；`tool_search → call_tool(process_list) → 结果回传模型` 端到端跑通。`tests/test_tool_search.py` 6 项；全套 683 passed。

5. ~~**`execute_code`（常驻 Python 内核 + 工具 RPC / PTC）**~~ ✅ v0.52.0：`tools/code_exec.py` + `tools/_code_kernel.py`。每个 workspace 一个常驻子进程内核（两条管道 JSON-lines 协议：父子互发 `exec` / `tool_call` / `tool_result` / `result`），变量跨调用存活、stdout/stderr/异常/最后表达式 repr 作为结果回给模型，输出截断 50k/10k（中间省略），超时 `AGENT3_EXEC_TIMEOUT_SECONDS`（默认 120s，超时杀内核并提示状态已丢），单次最多 50 次工具调用；`execute_code(code)` 的 schema 只有 `code` 一个参数（`runtime` 由 langgraph 注入）。脚本里的工具是普通函数（**RPC 白名单** `read_file/write_file/edit_file/ls/glob/grep/web_search/web_extract/memory_*`；deepagents 文件工具自动注入 graph runtime）——**不含 shell**，因为内核 RPC 绕过 per-call 中间件；`execute_code` 本身走 `SecurityPolicy` 的 shell 分类（strict DENY / system 按 `_check_shell_system` 判脚本文本 / standard `_check_shell`），strict 模式不注册。实测：`write_file` + `read_file` 一条脚本跑通（假模型 → execute_code → 真 deepagents 图）、内核持久化 `x=41` → `x+1=42`、`1/0` 不杀内核、超时后重启。`tests/test_code_exec.py` 7 项；全套 690 passed。

6. ~~**kanban 最小集（5 工具）**~~ ✅ v0.53.0：`tools/kanban.py`——`kanban_add / kanban_list / kanban_show / kanban_update / kanban_comment`，看板落在 `workspace/.agent3/kanban.json`（0600 原子写 + flock，坏文件回退空板不崩）；卡片含 id（`k1`…）、title/description、status（todo|doing|review|done|blocked，非法值报错）、priority（low|normal|high）、tags、assignee、评论线程、状态历史（同状态 no-op 不记历史）；`list` 按工作流顺序 + 优先级排序并给各状态计数；单次 payload 限长（title 200 / desc 4000 / comment 2000 / 500 张卡）；`board_summary` 注入 system prompt 的 `## Kanban board right now`（只列未完成前 5 张）。`DeepAgentsSubstrate(kanban=True)`，工具前缀 `kanban_` 归入 tool_search 延迟加载组。有意未抄 Hermes 的 dispatcher/worker 会话派发（14 工具 + SQLite + 调度器），只做单会话任务板。`tests/test_kanban.py` 6 项；全套 696 passed。

### P2 — 自动化与运维产品面
1. ~~**context_engine / compaction 策略**~~ ✅ v0.38.0：`AGENT3_COMPACT_PROFILE=balanced|aggressive|conservative`（单字段 env 仍可覆盖；未知值回退并告警，doctor WARN）；`agent3 doctor` 增 `compaction` 检查；`/compact` 回复带策略。**deepagents summarization 评估**：0.7.58 默认注入 `create_summarization_middleware`（token 比例触发/keep、backend 历史 offload、ContextOverflowError 兜底）——外层字符阈值压缩为主路径（持久归档/确定性/`/compact`），图内 summarization 留作溢出兜底，不接 `compact_conversation` 工具；源码直读，未做双摘要对比评测。`tests/test_compaction_profiles.py` 4 项。
2. ~~**goal/loop/webhook**~~ ✅ v0.39.0：`/goal` 持久目标 `sessions/<dir>/goal.json`（0600，重启保留；每轮注入 `[当前目标] …已持续 N 轮` 并累计轮次，`/goal clear`）；`/loop <schedule> | <prompt>` 复用 cron 建任务并绑定当前会话/通道（触发推送回聊天）；`channels/webhook.py` + `gateway --webhook-port`：`POST /webhook` 必填 bearer token（缺失自动生成 `~/.agent3/webhook_token` 0600，不写日志），loopback 默认、64KB/20k 限、paused 503、wait=false 202；默认关闭不改生产 systemd。真机：假模型经 WebhookServer 返回 `WEBHOOK_REAL_OK` 且模型收到 `[当前目标] GOAL-XYZ`；真 ChannelManager `/goal`+`/loop` 生成 cron 任务。kanban 后置。
3. ~~**CLI 运维面**~~ ✅ v0.40.0：`core/backup.py` + `cli/ops.py` → `backup`（zip + MANIFEST 每文件 sha256 + `.sha256` sidecar，跳过 cache/backups/symlinks/token，archive 0600）、`import`（校验 archive + 逐文件哈希、拒绝危险路径、冲突须 `--force`、`--dry-run`、`--runs-dir`）、`logs`（events.jsonl 过滤/JSON）、`status`（model/停用开关/cron/会话/ledger/今日）、`usage`（按日/模型/会话）、`prompt-size`（system prompt/历史/目标/消息/workspace 文件，列出未计入项）、`completion bash|zsh|fish`。**评估结论**：`profile`/`worktree`/`checkpoints` 不实现——每会话已有隔离 workspace + 历史/goal/归档，多 profile 引入第二套凭据/配置命名空间优先级低（P3）。真机：status v0.39.0/16 会话/66 turns/¥84.30；backup 3 文件 skip a2a_token 0600 校验通过；import 临时 home 恢复 3 文件；prompt-size 真会话 15789 B。CLI-only 变更无需重启网关。`tests/test_ops_cli.py` 7 项。
4. ~~**回合后自改进复盘（self-improvement review）**~~ ✅ v0.46.0：`core/self_review.py` + `TurnEngine._maybe_self_review` + `Agent3Processor(self_review=)` + `gateway --self-review`（默认读 `AGENT3_SELF_REVIEW`，默认关）。模型输出严格 JSON（create/patch，≤3 条），校验技能名/frontmatter/description≤60/凭证扫描/路径不得越界/old_string 唯一，写入会话 workspace + `~/.agent3/skills`，逐轮回执 `💾 Self-improvement review: Skill '…' patched|created`；失败 fail-open 不影响回复；复盘 tokens 入本轮 usage/cost 并记 `self_review.jsonl` + obs。`tests/test_self_review.py` 5 项。生产以 systemd drop-in `/etc/systemd/system/agent3-gateway.service.d/10-self-review.conf` 给 ExecStart 加 `--self-review` 启用（避免把开关写进 env 文件；重启后生效）。
   - 补 `❌→✅`：`/restart` 原本不是 agent3 聊天控制命令（仅 `/pause /stop /resume /status`）；v0.46.1 已加入 `/restart` `/重启`（忙碌拒绝、回复先送达再 flush，默认 1.5s 延迟）。
5. ~~**聊天命令补齐 P0**~~ ✅ v0.47.0：对照 Hermes 网关注册表（66 条 gateway 可用 / 91 条总）补 12 条：`/help /version /context(/ctx) /title /save /memory /approvals /undo /retry /queue /steer /btw`（`/compress` 加为 `/compact` 别名）。`/undo` 含 turns 计数回退 + `/retry` 草稿；`/retry` 空闲时重发上一条用户消息、忙时拒绝；`/queue` 忙时最多排 10 条，回合完自动顺序执行；`/steer` 显式注入；`/btw` 旁路单次模型调用（不写历史）；`/title` title.txt；`/save` exports 0600；`/memory` Hindsight 只读；`/approvals` 只读。`tests/test_chatops_extra.py` 8 项。
6. ~~**聊天命令 P1 首批**~~ ✅ v0.48.0：`/refine`（按需自改进复盘，复用 self_review；异步线程执行；`self_review.jsonl` trigger=refine）、`/agents`（运行中回合 + cron + 待审批/待回答，只读）、`/pause off` 兼容 `/resume`。其余 P1（多代理/分支/后台会话/检查点/voice 等）仍未做；`/resume` 的 Hermes 语义（浏览历史会话）与 agent3 kill-switch 语义冲突，未改。
7. ~~**聊天命令 P1 第二批**~~ ✅ v0.49.0：`/learn`（描述→技能，复用 self_review 校验与审计，trigger=learn）、`/plan`（模型生成 markdown 计划存 `.agent3/plans/`，不执行，tokens 计费）。`tests/test_chatops_extra.py` 12 项。仍未做：`/bg /branch /review /moa /discard /rollback /reload /curator /kanban /suggestions /blueprint /init /personality /reasoning /fast /voice /footer /busy /autoprune`，以及 `/resume` 语义。
8. ~~**聊天命令 P1 第三批：/busy 忙碌模式**~~ ✅ v0.50.0：`/busy [steer|queue]` 持久化（busy.txt 0600）；默认 steer（隐式纠正），queue 模式忙时普通消息进入同一队列并自动顺序执行；显式 `/steer` `/queue` 不变。`tests/test_chatops_extra.py` 13 项。仍未做：`/bg /branch /review /moa /discard /rollback /reload /curator /kanban /suggestions /blueprint /init /personality /reasoning /fast /voice /footer /autoprune` 与 `/resume` 语义。
9. ~~**聊天命令 P1 第四批：/kanban**~~ ✅ v0.54.0：`/kanban [list|add|show|move|done|comment]`（`/看板`）封装 `tools/kanban.py` 工作区任务板（kanban.json 0600，零模型调用）；支持 add 的 `--priority/--status/--tags/--assignee`。`tests/test_chatops_extra.py` 14 项。仍未做：`/bg /branch /review /moa /discard /rollback /reload /curator /suggestions /blueprint /init /personality /reasoning /fast /voice /footer /autoprune` 与 `/resume` 语义。
10. ~~**聊天命令 P1 第五批：/footer**~~ ✅ v0.55.0：`/footer [on|off|status]`（`/页脚`，不带参数切换）按会话持久化 `footer.txt`（0600），最终回复末尾追加 `🧭 模型 · 耗时 · 输入/输出 tokens · 费用 · turn N · tools N`（零额外模型调用、不进历史）；`tests/test_chatops_extra.py` 15 项。仍未做：`/bg /branch /review /moa /discard /rollback /reload /curator /suggestions /blueprint /init /personality /reasoning /fast /voice /autoprune` 与 `/resume` 语义。
11. ~~**聊天命令 P1 第六批：/reload skills**~~ ✅ v0.56.0：`/reload skills`（`/重载 技能`）重新读取技能列表并让当前会话下一回合重建 agent（`TurnEngine.reload_skills`），回报技能名清单；其他子命令明确「仅支持 skills」；`tests/test_chatops_extra.py` 16 项。仍未做：`/bg /branch /review /moa /discard /rollback /curator /suggestions /blueprint /init /personality /reasoning /fast /voice /autoprune` 与 `/resume` 语义。
12. ~~**聊天命令 P1 第七批：/bg**~~ ✅ v0.57.0：`/bg <prompt>`（`/后台`）启动独立会话 `<key>:bg-N` 后台运行一次提示词，完成后 push 结果回本聊天；异步不阻塞当前回合、独立历史/usage/ledger、同进程最多 3 个并发、失败回错误通知；`tests/test_chatops_extra.py` 17 项。仍未做：`/branch /review /moa /discard /rollback /curator /suggestions /blueprint /init /personality /reasoning /fast /voice /autoprune` 与 `/resume` 语义。
13. ~~**聊天命令 P1 第八批：/branch**~~ ✅ v0.58.0：`/branch [save] [名] | list | use <名> | delete <名>`（`/分支`）本地会话分支快照（`branches/<name>.json` 0600，消息/轮次/usage；切换先归档当前对话、恢复 history/turns/usage、忙时拒绝）；`tests/test_chatops_extra.py` 18 项。仍未做：`/review /moa /discard /rollback /curator /suggestions /blueprint /init /personality /reasoning /fast /voice /autoprune` 与 `/resume` 语义。
14. ~~**聊天命令 P1 第九批：/review**~~ ✅ v0.59.0：`/review [说明]`（`/审查`）一次独立无上下文模型调用审查最近对话（跳过 tool/system、截断预算；计入 usage/ledger `review` 事件；不改历史）；`tests/test_chatops_extra.py` 19 项。仍未做：`/moa /discard /rollback /curator /suggestions /blueprint /init /personality /reasoning /fast /voice /autoprune` 与 `/resume` 语义。
15. ~~**聊天命令 P1 第十批：/voice**~~ ✅ v0.60.0：`/voice [on|off|tts|status]`（`/语音`）按会话持久化 `voice.txt`（0600）：on=仅语音（voice_only）、tts=文字+语音（all）、off=纯文字；网关对最终回复用 edge-tts 合成 MP3 发 `AudioContent`，合成失败回退文字；`tests/test_chatops_extra.py` 20 项。已实现未验收：QQ 真实音频投递。仍未做：`/moa /discard /rollback /curator /suggestions /blueprint /init /personality /reasoning /fast /autoprune` 与 `/resume` 语义。
16. ~~**P1 收口审计**~~ ✅ v0.60.1：剩余 12 条（`/moa /discard /rollback /curator /suggestions /blueprint /init /personality /reasoning /fast /autoprune` 与 `/resume` 语义冲突）逐条判定不实现并写明理由（见 README「P1 收口审计」）；P1 命令面收官：已实现 13 条 + 判定不做 11 条 + 1 条语义冲突登记。仍未验收：`/voice` QQ 真实音频投递。
17. ~~**P1 重开第一批 + /resume 语义修正**~~ ✅ v0.61.0：`/resume` 改为召回历史会话（分支快照 + 归档对话，list/search/use，解除暂停改 `/pause off`、`/unpause`、`/恢复`）；新增 `/init [说明]`（扫描工作区生成 AGENTS.md，一次模型调用）、`/personality [名字|文本|none]`（PERSONALITY.md 覆盖层）、`/autoprune [on [天数]|off|status]`（autoprune.json 持久化，下次启动清理）、`/discard`（丢弃最近中断回合 transcript 行）；`tests/test_chatops_extra.py` 25 项（含 /resume 召回）。剩余未做：`/curator /suggestions /blueprint /reasoning /fast /rollback /moa`。
18. ~~**P1 重开第二批：/blueprint + /curator**~~ ✅ v0.62.0：`/blueprint <任务>`（`/蓝图`）生成自动化蓝图存 `.agent3/blueprints/`（0600，一次模型调用、不执行）；`/curator [status|list|run]`（`/技能维护`）技能清单与触发复盘（pin/archive/pause 未建并在回复中明确）；`tests/test_chatops_extra.py` 27 项。剩余未做：`/suggestions /reasoning /fast /rollback /moa`。
19. ~~**P1 重开第三批（收官）：/suggestions /reasoning /fast /rollback /moa**~~ ✅ v0.63.0：建议目录+采纳建 cron/忽略/清理；推理强度与加速档按会话 provider 透传（`reasoning_effort` / `service_tier=priority`，需上游支持）；工作区每回合检查点+/rollback（默认保留疑似手改、--all 覆盖删多余）；/moa 多模型提议+汇总（至少两个模型，多次计费）。`tests/test_chatops_extra.py` 31 项。**P1 剩余项已清零（11 条全部补齐 + /resume 语义修正）**。未验收欠账：`/voice` QQ 真实音频投递、`/reasoning` `/fast` 上游真实生效、`/moa` 多模型真实调用、`/rollback` 真实回合检查点 → 跟踪见文首「当前状态与下一步」第 1 项。
20. ~~**对话持久化升级：SQLite 镜像**~~ ✅ v0.64.0/v0.64.1：`infra/convdb.py` 按 runs 目录集中一个 `conversations.db`（WAL、0600；`sessions`/`turns`（带 session 列）+ `turns_fts` trigram + `message_batches`/`archives`；v0.64.1 由每会话 `messages.db` 改为集中 DB，对齐 Hermes `state.db`）；store 双写 JSONL+SQLite、load_messages 回退、session_search 优先 SQLite；CLI `agent3 sessions reindex|search|stats`；`tests/test_convdb.py` 4 项。
21. ~~**编码能力 P0：写入后 lint + 读写防护 + fuzzy patch**~~ ✅ v0.65.0：`core/coding_assist.py` 中间件（写后进程内 lint .py/.json/.yaml/.toml 并回注工具结果；read_file 跟踪 mtime+size；edit/patch 未读拒绝；stale 写拒绝；env 开关）；`tools/patch.py` fuzzy patch（exact/whitespace/indent 三级，原子写保留权限，入 FILE_TOOLS 与 RPC 白名单）；`coding_assist` 默认开；`tests/test_coding_assist.py` 4 项。未做（后续）：LSP 诊断、shell linter、AGENTS.md/verify 命令上下文注入、delegate_task 批并行、PTY/stdin 进程能力。
22. ~~**编码能力 P1：编码上下文注入**~~ ✅ v0.66.0：`core/coding_context.py` 检测代码工作区、读取 AGENTS.md/CLAUDE.md/.cursorrules（截断 6k/12k）、推断包管理器、提取 verify 命令（package.json/Makefile/pytest/ruff/go/cargo，≤8）、git status；渲染 `## Coding workspace context` 注入系统提示（substrate `coding_context=True`）；`tests/test_coding_context.py` 4 项。未做：LSP/shell linter、delegate_task 批并行+output_schema、PTY/stdin 进程增强。
23. ~~**编码能力 P1：delegate_task 批并行 + output_schema**~~ ✅ v0.67.0：`core/delegate.py`（`delegate_task` 单任务/批量最多 5、ThreadPoolExecutor 并发默认 3 上限 4、按输入顺序返回；`output_schema` 提取 JSON 并校验，无 jsonschema 时内置子集校验；嵌套深度默认 2；子代理共享 workspace/安全策略、独立上下文）；substrate 接线与系统提示说明；`tests/test_delegate.py` 4 项。限制：子代理 tokens 暂未计入父 usage。未做：shell linter/LSP、PTY/stdin 进程增强。
24. ~~**编码能力 P2：终端/进程交互增强**~~ ✅ v0.68.0：`process_start` 增 `cwd`/`pty`（openpty + 泵线程）；新增 `process_send`（PTY master 或 stdin pipe）与 `process_wait`（退出码，timeout ≤60s，重启后退化为存活性轮询）；`process_kill` 用 killpg 覆盖进程组；`tests/test_processes.py` 6 项。未做：shell linter/LSP 诊断、真实 QQ 回合验收 → 跟踪见文首「当前状态与下一步」第 1 项。
25. ~~**编码能力：外部 shell linter 自动反馈**~~ ✅ v0.69.0：`coding_assist.shell_lint_file`（ruff/go vet/eslint/shellcheck/ruby -c/cargo check，仅 PATH 二进制，15 行上限、默认 10s 超时、环境开关）；middleware 在进程内语法检查无错后调用并追加 `[agent3 shell lint]`；`tests/test_coding_assist.py` 7 项。未做：LSP 诊断层；真实 QQ 回合验收。
26. ~~**编码能力：LSP 诊断层**~~ ✅ v0.70.0：`core/lsp_client.py`（stdio JSON-RPC、push/pull diagnostics、会话缓存、超时/故障降级）；middleware 追加 `[agent3 lsp]`；可选 extra `lsp=[basedpyright]` 已装并实测类型错误诊断；`tests/test_lsp_client.py` 8 项（假 LSP 服务器覆盖 publish/didChange/pull/超时降级/中间件）。未做：真实 QQ 回合验收。
27. ~~**浏览器持久登录态**~~ ✅ v0.71.0：`storage_state.json`（0700/0600）跨重启保存 Cookie/localStorage；`AGENT3_BROWSER_PROFILE` / `AGENT3_BROWSER_EPHEMERAL`；真 Chromium 测试验证 cookie 持久化。
28. ~~**入站语音/文件**~~ ✅ v0.71.0：`save_inbound_attachments` 保存 image/audio/file/video，网关注入 `transcribe_audio`/`read_file` 提示。
29. ~~**记忆自动保存/抽取**~~ ✅ v0.71.0：回合后后台 retain 摘要到 Hindsight（默认随 `--memory-bank` 开启，`--no-save-memory` 关闭）；新增 `memory_reflect`/`memory_list`；未做：记忆编辑/删除工具。
30. ~~**多 profile + 自动升级**~~ ✅ v0.71.0：`agent3 profile`（隔离 home）+ `agent3 upgrade check|apply`（脏树/领先时拒绝，仅 ff-only）。未做：系统级自动定时升级（需操作员触发重启）；profile 间数据迁移。
31. ~~**工程化门禁 P0：类型/lint/依赖锁/发布流水线**~~ ✅ v0.72.0：`[tool.basedpyright]` standard 模式（`include=["src"]`，Python 3.13，0 errors/0 warnings，原 269 个）并修掉真缺陷（`tools/processes.py` 工厂闭包遮蔽同名模块函数→调用 `UnboundLocalError`；Pillow 13 移除的 `Image.LANCZOS`；`tools/cognition.py` 把 str 当 dict；`security.py` 改复制 ToolMessage 不再原地改）；ruff 扩到 `E/W/B/C4/UP/SIM/PERF/RUF/S/PL` + pylint 预算（args12/branches25/returns20/statements100），1500+ 项清零（循环变量重绑定、手工建列表、裸 `subprocess.run` 补 `check=False`、`sha1(..., usedforsecurity=False)`），剩余 10 处大函数/宽签名 `# noqa` 备注并登记 `TECH_DEBT.md`；`ruff format` 205 文件全净；`scripts/update-lock.sh` 重生成 `requirements.lock.txt`（137 pin，仅第三方）+ `tests/test_lockfile.py` 3 项校验（pin 合法唯一 / pyproject 每个核心+extra 依赖都被锁且满足 / 头行版本一致）；CI 加 `ruff format --check`、`basedpyright`、`agent3 security scan --requirements requirements.lock.txt --fail-on high`（实测 118 包仅 1 条 medium pillow，CI 不红）；新增 `.github/workflows/release.yml`（tag `v*` → 校验 tag==pyproject==`__version__` → sdist+wheel → 干净 venv 装 wheel 断言 `harness2` 可导入且 `DEFAULT_SELF_DIR` 解析到安装副本、跑 `agent3 --version` → SHA256SUMS → GitHub Release）；同时修打包缺口：wheel 现在内置 vendored `harness2`（原来 `import agent3.core.substrate` 在 wheel 安装后直接 ImportError）与 `self/`（data-files 到 `<prefix>/share/agent3/self`，`config._default_self_dir()` 按 `$AGENT3_SELF_DIR` > 仓库 `self/` > 安装副本回退），临时 venv 实测技能+systemprompt 都在；`tests/test_packaging.py` +2 项（回退逻辑、轮子必须带 harness2/self 且每个技能目录都被 data-files 覆盖）。未做：PyPI 发布（无凭据）、docs 站点、prompt 回归集。

32. ~~**复盘通知改为后台独立消息（Hermes 对齐）**~~ ✅ v0.73.0（`bb68bc8`）：`TurnEngine.add_notice_sink(sink)`；有 sink 时复盘在后台线程跑（不拖慢回复），完成后 `_dispatch_notice` 交给 sink（无 sink 走 `take_notices(key)`，CLI/TUI/A2A/web 内联行为不变）；gateway 注册 `_on_review_notice` → 等 `_reply_gates[key]` 放行（本回合 reply 后）→ `channel.push_text` 独立推送，未知目的地回退日志；仍写 `self_review.jsonl` + obs/trace，tokens 事后补进 session usage。`tests/test_self_review.py` 4 项 + 全套 766 passed。**线上真机已验**：19:50:24 `review notice pushed session=… chars=71`。

### P3 — 重资产（进行中）
- ~~video/stt/computer_use 适配器~~ ✅ v0.41.0：`tools/stt.py`（OpenAI 兼容 `/audio/transcriptions`，env>provider 注册表，≤25MB）、`tools/video.py`（`/videos` 异步创建→轮询→下载 mp4，`MEDIA:` 返回）、`tools/computer_use.py`（cua-driver `call` 适配，**默认不注册**需 `AGENT3_COMPUTER_USE=1`；daemon 缺失给 `serve` 提示不自动启动；截图限制在 workspace；security：strict DENY / standard+system ASK / off ALLOW）；substrate 增 `stt`/`video`/`computer_use` 开关与提示。实机：真实 cua-driver 发现成功但本机无 DISPLAY/daemon 未启（GUI 动作未验，已标注）；STT/video 假端点契约通过。`tests/test_media_cua.py` 6 项。
- ~~高级安全（沙箱/内核 egress）~~ ✅ v0.42.0：`AGENT3_SANDBOX=1` 每条 `execute` 进 unshare 用户/挂载/网络(无 egress)/pid/uts/ipc 命名空间，`/` remount 只读、workspace 与 `AGENT3_SANDBOX_RW` 可写、HOME/TMPDIR=workspace；userns 不可用则 fail-closed；doctor `sandbox` 检查。实测：workspace 写 OK、/tmp 写 `Read-only file system`、socket `connect_ex=101`；限制（只读可见宿主 fs、/dev 未屏蔽、内核漏洞不防、不改 nftables、生产默认关）已写明。`tests/test_sandbox.py` 6 项。
- ~~`serve`（HTTP API）~~ ✅ v0.43.0：`channels/serve.py` + `cli/api.py`（`agent3 serve`）→ OpenAI 兼容 `/v1/chat/completions`（非流式/SSE 最终 delta）+ `/v1/models` + `/health` + 原生 `/api/turn`、`/api/sessions`、`/api/info`；token 鉴权（非回环无 token 拒绝启动）、会话头、审批默认 fail-closed（`--yes` 显式放开）、paused 503。`webapp` 已有 `agent3 web`。**桌面 App 评估：不实现**（无 GUI 工具链，TUI/web/serve/ACP 已覆盖）。真机假 provider 探针通过。`tests/test_serve_api.py` 3 项。
- ~~多平台全量实测~~ ❌ **用户取消（2026-12-31："多平台实测不搞"）**：仅保留 QQ 生产验证，octop-gateway 其余渠道实现保留但不再做实测验收。P3 至此收口。

### 评测口径（必须先于"更强"宣称）
1. **30 题三方对比**：base deepagents vs Hermes vs agent³（含 harness 优化版），产出逐题矩阵与 manifest；base 已 5/5 的题降级回归集，新增题要落能力边缘。
   - ✅ 2026-12-31 **30 题集已建成**（原 5 + 新 25；每题目录 task.json/files/check.py/reference，8 个 domain 含 planning 对照题）；`evals/verify_tasks.py` 零模型费用断言「空工作区不过 + reference 满分」= 30/30；CI 回归 `tests/test_eval_tasks.py`。
   - ✅ 2026-12-31 **base 基线已跑（deepseek-flash，30 题）**：实测 2,654,788 prompt + 87,270 completion tokens，按 (1,4)¥/M = **¥3.0039**；原始 28/30，2 个失败经查**均为题目缺陷**（`dedupe-precedence` 参考答案违背 RULES 的同时间戳同来源取后者规则→应为 4.10；`decision-matrix-eval` prompt 未说明数组元素形状，base 给出正确决策的 `{id,decision}` 对象）→ 修正题目后对已有 answer 重新判分 **30/30**。结果存 `evals/results/eval-v2-base-20261231.json`。
   - ⚠️ **结论：base 30/30 全过 → 无 headroom，全部降级为回归集**；要形成区分度必须再加真正落在能力边缘的难题（v3 难题层），否则 Harness²/cognition 的收益无法被度量。
   - **v3 难题层已建（2026-12-31，v0.45.0，零模型费用）**：新增 6 道 hard-tier 题（`tier: "hard"`）：`hard-ledger-audit`（多币种重复/冲销/半入舍入）、`stateful-inventory-replay`（FIFO 批次+过期+预留状态机）、`multi-bug-suite`（NFKC/LRU 刷新/Decimal 汇总三模块）、`long-context-supersession`（带误导引用/附录的条款覆盖）、`dual-machine-schedule`（双机前置约束最优排程，optimum=219）、`dst-business-hours`（纽约 DST 营业分钟）。`verify_tasks.py` 36/36（空工作区必不过 + reference 满分）。**付费 base 基线已跑（2026-12-31，deepseek-flash）**：693,342 prompt + 32,665 completion tokens = **¥0.8240**，6/6 全过（全部 criteria 满分）→ ⚠️ v3 hard tier 同样无 headroom，全部并入回归集；轨迹显示 base 会自行写脚本并用 `python3` 执行，纯「多步计算/精确算术」类题型无法形成区分度。下一步需换评测维度（效率/步骤数/token 成本、长时程多轮验证、隐藏测试驱动、harness 闭环对照）而非继续加同类算术题。
2. **Harness² 闭环**：零成本可控闭环已用 stage-0 链路证明（`agent3 demo`：base 0/6 → refined 6/6，v0.73.3）；真模型优化增益对照需有 headroom 的评测维度，暂不做。
3. **cognition 收益**：加规划/约束题对照有/无 cognition 工具；无口径不宣称。

### 当前最不可回避的 3 个事实缺口
- ~~`sub_agents/` 声明与实现不符~~ ✅ v0.32.2 已接线；
- 模型接入单 provider（P1 第 1 条）；
- 产品面/生态宽度的量级差（119 CLI / 25 toolset / 22 平台 / 2972 目录 / 41 provider）；能用的组件直接借，不自造轮子。

## 插件化执行层（2027-01-01）

1. ~~**Shell backend provider 插件点**~~ ✅ v0.84.0：`core/shell_backends.py` + `PluginAPI.register_shell_backend(name, factory)`；`AGENT3_SHELL_BACKEND=local|sandbox|<plugin>`，未知/构建失败 fail-closed，`DeepAgentsSubstrate.last_shell_backend` 记录实际后端。`plugin/*.py` 已在 Harness² editable surface（c8），可被 optimize 编辑；SDK 依赖预装运行环境、不归 surface。~~SWE-ReX LocalRuntime 插件~~ ✅ v0.84.1：`self/plugin/swe_rex.py`（`AGENT3_SHELL_BACKEND=swe-rex`，持久 bash session，可选 extra `shell`）；~~插件工具注册~~ ✅ v0.84.2：`api.register_tool`（`AGENT3_PLUGIN_TOOLS=1` 默认关）；~~computer_use 插件化~~ ✅ v0.84.3：工具实现移到 `self/plugin/computer_use.py`（`AGENT3_PLUGIN_TOOLS=1` + `AGENT3_COMPUTER_USE=1`；核心只留 security/prompt note）；~~CUA Python SDK~~ ✅ v0.84.4：插件优先 `cua_driver.CuaDriver.create()` + `call_tool`（`cua-driver==0.87.0`，extra `cua`），未装 SDK/`AGENT3_CUA_SDK=0` 回退 CLI）；~~browser 工具插件化~~ ✅ v0.84.5：Playwright 实现移到插件（v0.85.0 起为内置插件 `src/agent3/builtin_plugins/browser.py`）（`default_on=True, feature="browser"`，默认行为不变、`browser=False` 仍关闭；不引入 Browser Use 1.0 的重依赖/嵌套 LLM）；下一步：microsandbox/容器 runtime（需 KVM/容器环境）、Browser Use 独立可选后端 spike 与「本地 + 插件后端」同一任务对照。
2. ~~**插件分层**~~ ✅ v0.85.0：内置 `src/agent3/builtin_plugins/*.py`（只读、可信、builtin 优先）> 工作区 `plugin/*.py`（editable surface，不可 shadow builtin）> 外部 entry point `agent3.plugins`（默认关 + 显式白名单）；`PluginAPI.kind/trusted`；`load_plugin_apis(kinds=...)`。

