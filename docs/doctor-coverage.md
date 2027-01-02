# Doctor 覆盖对照（Hermes → agent³）

> 快照：2027-01-03，agent³ v0.261.0；Hermes `hermes_cli/doctor.py` 的 `DOCTOR_CHECKS` 共 35 项。
> 目的：把 Hermes 的 doctor 检查清单当作**能力/治理面索引**，逐项核对 agent³ 是否有对应检查或能力。
> doctor 只能反映「可见的自诊断覆盖」，不等于功能全覆盖。

## 逐项对照

| # | Hermes check | agent³ 对应 | 状态 |
|---|---|---|---|
| 1 | `_check_security_advisories` | `security.advisories` + `doctor --ack` | 已补（离线公告目录 + 本机 ack 文件 0600） |
| 2 | `_check_mcp_security` | `mcp.security` | 已补（静态审计 stdio 命令/权限） |
| 3 | `_check_python_environment` | `python.env` | 已补（解释器/venv/sqlite） |
| 4 | `_check_certificates` | `tls.ca` | 已补（默认 CA 库，空则回退 certifi bundle） |
| 5 | `_check_required_packages` | `required.packages` + `deps` | 已补（按已安装 metadata 检查核心依赖；`deps` 仍查 optional extras） |
| 6 | `_check_web_dashboard_import` | 无 | 不适用（agent³ 无 web dashboard） |
| 7 | `_check_env_file` | `env.file` + `config.file` | 已对齐（加载数 + env 权限） |
| 8 | `_check_config_file` | `config.file` | 已补（YAML 解析） |
| 9 | `_check_config_drift` | `config.drift` | 已补（GatewayConfig.from_mapping 结构校验 + 未知顶层/channel/profile_route key 告警） |
| 10 | `_check_retired_primary_model` | 无 | 不适用（无退役模型名单迁移） |
| 11 | `_check_xai_retirement` | 无 | 不适用 |
| 12 | `_check_retired_session_reset` | 无 | 不适用 |
| 13 | `_check_auth_providers` | `llm.credentials` + `llm.fallback` | 部分（agent³ 用 API key/env，无 OAuth provider） |
| 14 | `_check_dashboard_sign_in` | 无 | 不适用 |
| 15 | `_check_directory_structure` | `harness` + `skills.audit` + `config.file` + `profiles` | 部分 |
| 16 | `_check_state_db` | 无（JSON/JSONL + Hindsight） | 不适用 |
| 17 | `_check_cron_store` | `cron` | 已对齐 |
| 18 | `_check_checkpoint_store` | `checkpoint.store` | 已补（开关 + 剩余文件/体积） |
| 19 | `_check_gateway_supervision` | `gateway.supervision` | 已补（systemd active/MainPID/ExecStart） |
| 20 | `_check_web_surface` | `gateway.state`（仅 sessions/ledger） | 部分（无 web surface） |
| 21 | `_check_command_installation` | `entrypoint` | 已对齐 |
| 22 | `_check_windows_profile_home_leftovers` | 无 | 不适用（Linux 服务器） |
| 23 | `_check_git_and_rg` | `external.tools` | 已补（git/rg 检查） |
| 24 | `_check_terminal_backend` | `terminal.backend` | 已补（local/sandbox/swe-rex 依赖；harness/installed 插件静态扫描，未知 backend 告警） |
| 25 | `_check_node_and_browser` | `external.tools` + `deps` | 已补（node/chromium PATH 或 Playwright 缓存，playwright 依赖） |
| 26 | `_check_npm_audit` | 无 | 不适用（仓库无 node workspace） |
| 27 | `_check_api_connectivity` | `llm.credentials` + `llm.*.live` + `providers.live` | 已补（`--live` 对所有有 key 的 openai-mode provider 做 `/models` GET，不产生 token 费用；anthropic/gemini 跳过） |
| 28 | `_check_tool_availability` | `tools.availability` + `deps` | 已补（feature/plugin 开关矩阵） |
| 29 | `_check_skills_hub` | `skills.hub` + `skills.audit` | 部分（tap/缓存/权限；不联网） |
| 30 | `_check_memory_provider` | `memory` + `memory.live` | 已对齐 |
| 31 | `_check_plugins_disabled_by_update` | 无（`plugin_store.update` 保留 enabled，无 eviction 机制） | 不适用 |
| 32 | `_check_plugins_in_both_lists` | 无（manifest 单一 `enabled`） | 不适用 |
| 33 | `_check_shadowed_bundled_plugins` | `plugins.shadowed` | 已补（harness/installed 覆盖 builtin 告警） |
| 34 | `_check_relay_plugins` | 无 | 不适用（无 NeMo Relay） |
| 35 | `_check_profiles` | `profiles` | 已补（目录名 + profile.yaml 读取） |

## v0.261.0 追加

`providers.live`（仅 `--live`）：对所有有 key 且 `api_mode=openai`、有 base_url 的 provider 发 `GET /models`；401/403 报 auth rejected；不调用 completion、不产生 token 费用，anthropic/gemini 跳过。

## v0.260.0 追加

`config.drift`：`GatewayConfig.from_mapping` 结构校验（非法直接 fail），并对顶层、`channels[*]`、`profile_routes[*]` 的未知 key 告警（GatewayConfig 会静默忽略 typo）。

## v0.259.0 追加

`terminal.backend`：解析 `AGENT3_SHELL_BACKEND`/sandbox 合成后的生效 backend；校验 local/sandbox/swe-rex 依赖，并静态扫描 harness/installed 插件里的 `register_shell_backend("name")`。

## v0.258.0 追加

`security.advisories`（离线公告目录 + `doctor --ack`）、`required.packages`（已安装 metadata 必需依赖）；`external.tools` 现在识别 Playwright 缓存里的 chromium。

## v0.257.0 新增检查（11 项）

`python.env`、`config.file`、`tls.ca`、`external.tools`、`tools.availability`、`mcp.security`、`skills.hub`、`plugins.shadowed`、`checkpoint.store`、`gateway.supervision`、`profiles`。

## 当前不适用/边界

- `plugins disabled by update`：`plugin_store.update` 保留原 `enabled` 状态，没有「更新后自动禁用」台账，因此无对应检查。
- `npm audit`：仓库无 node workspace，不适用；如以后引入 Node 工具链再补。
- `_check_api_connectivity`：只探 `/models`（openai-mode 且有 key 的 provider）；anthropic/gemini 只做静态凭据检查，不在 `--live` 发探测。

所有检查均为只读：不修改文件、不连接 MCP/网络（`--live` 仅 3 个有界探针）。
