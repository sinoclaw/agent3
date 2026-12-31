# Tech debt

Known, deliberately deferred work. Each entry is referenced by a `# noqa` comment in the code.

## 待拆分的长函数（ruff PLR0911/PLR0912/PLR0915 豁免）

| 位置 | 函数 | 实测规模 | 拆分方向 |
| --- | --- | --- | --- |
| `src/agent3/core/substrate.py:506` | `Install.build` | 52 branches / 225 statements | 拆成 middleware 装配 / skills 装配 / 工具装配三段 |
| `src/agent3/channels/gateway.py:713` | `Agent3Processor.handle_chatop_inbound` | 72 branches / 172 statements | 每个 `/命令` 一个 handler，查表分发 |
| `src/agent3/channels/gateway.py:1046` | `Agent3Processor._handle_message` | 30 branches / 125 statements | 抽出「入站预处理」「媒体笔记」「审批门」子函数 |
| `src/agent3/channels/chatops.py:94` | `parse_chat_op` | 43 branches / 44 returns | 参数解析表驱动 |
| `src/agent3/channels/chatops.py:1124` | `run_chat_op` | 61 branches / 62 returns | 每个命令一个 handler，注册到 dict |
| `src/agent3/core/turn_engine.py:2437` | `TurnEngine._exec_turn` | 122 statements | 抽出 checkpoint / 工具循环 / 落库三段 |

## 参数过多的签名（ruff PLR0913 豁免）

都只在关键字参数上，拆成 config dataclass 会改调用方 API：

- `src/agent3/channels/gateway.py:82` `Agent3Processor.__init__`（17）
- `src/agent3/core/turn_engine.py:82` `TurnEngine.__init__`（14）
- `src/agent3/channels/web.py:449` `serve_web`（14）
- `src/agent3/infra/ledger.py:75` `build_manifest`（16）
