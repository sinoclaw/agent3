# NOTICE

agent³ (agent3) bundles third-party code:

- `third_party/harness2/` — google-research/harness2 (Apache-2.0, Copyright 2026 Google LLC),
  https://github.com/google-research/harness2 . Vendored at the commit cloned 2026-12-29.
  Local modifications:
  - `harness2/core/prompts.py` — added `_SURFACE_DEEPAGENTS` and a `"deepagents"` entry in
    `_build_surface_texts()` so the method knows the deepagents surface (skills / sub_agents /
    scripts; plugin file). The deepagents table omits `LongTermMEMORY.md`: agent³ keeps long-term
    memory in Hindsight, not in an editable harness file.
  - `harness2/core/spec.py` — added `"deepagents"` to `INSTALL_MODES` so the agent3 BenchSpec
    declares its own install mode instead of borrowing OpenCode's `"workspace_config"`.
  No other harness2 changes.
