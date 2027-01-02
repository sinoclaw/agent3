# Doctor 覆盖对照（Hermes → agent³）

> 快照：2027-01-03，agent³ v0.257.1；Hermes `hermes_cli/doctor.py` 的 `DOCTOR_CHECKS` 共 35 项。
> 目的：把 Hermes 的 doctor 检查清单当作**能力/治理面索引**，逐项核对 agent³ 是否有对应检查或能力。
> doctor 只能反映「可见的自诊断覆盖」，不等于功能全覆盖。

## 逐项对照

| # | Hermes check | agent³ 对应 | 状态 |
|---|---|---|---|
| 1 | `_check_security_advisories` | 无（无公告源/确认台账） | 待补（需先建公告源） |
| 2 | `_check_mcp_security` | `mcp.security` | 已补（静态审计 stdio 命令/权限） |
| 3 | `_check_python_environment` | `python.env` | 已补（解释器/venv/sqlite） |
| 4 | `_check_certificates` | `tls.ca` | 已补（默认 CA 库，空则回退 certifi bundle） |
| 5 | `_check_required_packages` | `deps` | 部分（仅 4 个 optional 依赖） |
| 6 | `_check_web_dashboard_import` | 无 | 不适用（agent³ 无 web dashboard） |
| 7 | `_check_env_file` | `env.file` + `config.file` | 已对齐（加载数 + env 权限） |
| 8 | `_check_config_file` | `config.file` | 已补（YAML 解析） |
| 9 | `_check_config_drift` | 无 | 待补（需先建配置 schema/version） |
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
| 24 | `_check_terminal_backend` | `tools.availability`（报 `shell_backend`） | 部分（无逐 backend 探针） |
| 25 | `_check_node_and_browser` | `external.tools` + `deps` | 部分（node/chromium 在位性/playwright） |
| 26 | `_check_npm_audit` | 无 | 待补（如引入 node workspace 再建） |
| 27 | `_check_api_connectivity` | `llm.credentials` + `llm.*.live` | 部分（不发并行全 provider 探针） |
| 28 | `_check_tool_availability` | `tools.availability` + `deps` | 已补（feature/plugin 开关矩阵） |
| 29 | `_check_skills_hub` | `skills.hub` + `skills.audit` | 部分（tap/缓存/权限；不联网） |
| 30 | `_check_memory_provider` | `memory` + `memory.live` | 已对齐 |
| 31 | `_check_plugins_disabled_by_update` | 无（安装插件无自动禁用记录） | 不适用/待建（先有 update 禁用机制） |
| 32 | `_check_plugins_in_both_lists` | 无（manifest 单一 `enabled`） | 不适用 |
| 33 | `_check_shadowed_bundled_plugins` | `plugins.shadowed` | 已补（harness/installed 覆盖 builtin 告警） |
| 34 | `_check_relay_plugins` | 无 | 不适用（无 NeMo Relay） |
| 35 | `_check_profiles` | `profiles` | 已补（目录名 + profile.yaml 读取） |

## v0.257.0 新增检查（11 项）

`python.env`、`config.file`、`tls.ca`、`external.tools`、`tools.availability`、`mcp.security`、`skills.hub`、`plugins.shadowed`、`checkpoint.store`、`gateway.supervision`、`profiles`。

## 仍待补的治理缺口

1. `security advisories`：需要维护公告源与确认台账，当前没有。
2. `config drift`：需要配置 schema/version 与迁移表，当前配置只有 `coerce_config`。
3. `api connectivity`：只在 `--live` 做主模型/回退/记忆三个有界探针，未扩展为全 provider 并行。
4. `required packages` / `npm audit`：依赖面目前只检查 4 个 optional Python 依赖；无 node workspace 审计。
5. `terminal backend` / `node and browser`：只报在位与开关，不发真启动探针。
6. `plugins disabled by update`：agent³ 尚无插件更新自动禁用台账，先不造假检查。

所有检查均为只读：不修改文件、不连接 MCP/网络（`--live` 仅 3 个有界探针）。
