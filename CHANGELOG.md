# Changelog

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
