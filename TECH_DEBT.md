# Tech debt

Known, deliberately deferred work. Each entry is referenced by a `# noqa` comment in the code.

**当前无未决条目。**

已完成（v0.73.4）：长函数拆分 —— chatops.parse_chat_op / run_chat_op、gateway.handle_chatop_inbound /
_handle_message、DeepAgentsSubstrate.build、TurnEngine._exec_turn；src 已无 PLR0911/PLR0912/PLR0915 豁免。

已完成（v0.73.6）：宽签名 —— 4 个 PLR0913 豁免全部退休为 config dataclass + `**overrides`：
`TurnEngineConfig`（core/turn_engine.py）、`ProcessorConfig`（channels/gateway.py）、
`WebServeConfig`（channels/web.py）、`ManifestFields`（infra/ledger.py），合并逻辑统一在
`infra/config.coerce_config`（未知关键字 → TypeError）。src 无任何 PLR09xx 豁免。
