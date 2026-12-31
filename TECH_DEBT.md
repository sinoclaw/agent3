# Tech debt

Known, deliberately deferred work. Each entry is referenced by a `# noqa` comment in the code.

长函数拆分已完成（v0.73.4）：chatops.parse_chat_op / run_chat_op、gateway.handle_chatop_inbound /
_handle_message、DeepAgentsSubstrate.build、TurnEngine._exec_turn，代码中已无 PLR0911/PLR0912/PLR0915 豁免。

## 参数过多的签名（ruff PLR0913 豁免）

都只在关键字参数上，拆成 config dataclass 会改调用方 API：

- `src/agent3/channels/gateway.py:82` `Agent3Processor.__init__`（17）
- `src/agent3/core/turn_engine.py:82` `TurnEngine.__init__`（14）
- `src/agent3/channels/web.py:449` `serve_web`（14）
- `src/agent3/infra/ledger.py:75` `build_manifest`（16）
