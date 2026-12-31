"""``agent3 model`` — list providers; show/set the default model (``provider/model``)."""

from __future__ import annotations

import argparse
import importlib.util
import json

from .. import SLUG
from ..core import providers
from ..infra import config


def _cmd_list(args: argparse.Namespace) -> int:
    rows = providers.list_public()
    default_raw = config.default_model()
    try:
        default_resolved = providers.resolve_model_spec(default_raw)
        default_provider = default_resolved.provider
    except Exception:
        default_provider = ""
    if args.json:
        print(
            json.dumps(
                {
                    "default_model": default_raw,
                    "default_provider": default_provider,
                    "providers": rows,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    print(f"默认模型: {default_raw}  (provider: {default_provider or '?'})")
    print(f"providers ({len(rows)}): 文件 {providers.providers_file()}")
    for row in rows:
        mark = "*" if row["name"] == default_provider else " "
        key = "key✓" if row["has_key"] else "key✗"
        mode = row["api_mode"]
        prefix = (
            f" prefix={row['litellm_prefix']}"
            if mode == "litellm" and row["litellm_prefix"]
            else ""
        )
        base = f" base={row['base_url']}" if row["base_url"] else ""
        models = f" models={','.join(row['models'])}" if row["models"] else ""
        hint = "" if row["has_key"] or not row["key_env"] else f" (env {row['key_env']})"
        print(
            f"{mark} {row['name']:<12} {mode:<8} {key:<6}{prefix}{base}{models}{hint}  [{row['source']}]"
        )
    return 0


def _cmd_show(args: argparse.Namespace) -> int:
    raw = config.default_model()
    env_model = config.env("AGENT3_MODEL")
    saved = providers.saved_model()
    source = "env AGENT3_MODEL" if env_model else ("config" if saved else "default")
    try:
        resolved = providers.resolve_model_spec(raw)
    except Exception as exc:
        print(f"默认模型: {raw}  (无效: {exc})")
        return 1
    key_state = "✓" if resolved.api_key else "✗"
    print(f"默认模型: {raw}  (来源 {source})")
    print(
        f"  provider: {resolved.provider}  api_mode: {resolved.api_mode}  model_id: {resolved.model_id}"
    )
    if resolved.api_mode == "litellm":
        print(f"  litellm_model: {resolved.litellm_model}")
    print(f"  base_url: {resolved.base_url or '-'}  api_key: {key_state}")
    if not resolved.api_key:
        print(f"  提示: {providers.key_hint(resolved.spec)}")
    if not env_model and saved:
        pass
    return 0


def _cmd_set(args: argparse.Namespace) -> int:
    spec = str(args.spec or "").strip()
    if not spec:
        print("✗ 用法：agent3 model set <provider/model 或 模型名>", flush=True)
        return 2
    if "/" in spec:
        head = spec.split("/", 1)[0].lower()
        registry = providers.load_registry()
        if head not in registry and providers.ALIASES.get(head) not in registry:
            print(
                f"✗ 未知 provider '{head}'（已知：{', '.join(sorted(registry))}）；"
                f"可在 {providers.providers_file()} 添加",
                flush=True,
            )
            return 2
    try:
        resolved = providers.resolve_model_spec(spec)
    except Exception as exc:
        print(f"✗ {exc}", flush=True)
        return 2
    if resolved.api_mode == "litellm" and importlib.util.find_spec("langchain_litellm") is None:
        print("✗ 该 provider 需要 litellm 后端：pip install 'agent3[providers]'", flush=True)
        return 1
    key_ok = bool(resolved.api_key)
    if not key_ok and resolved.provider == "deepseek":
        from ..core import llm

        try:
            key_ok = bool(llm.resolve_credentials().api_key)
        except Exception:
            key_ok = False
    if not key_ok:
        print(
            f"✗ provider '{resolved.provider}' 没有可用凭据：{providers.key_hint(resolved.spec)}",
            flush=True,
        )
        return 1
    path = providers.set_saved_model(spec)
    print(f"✅ 默认模型已设为 {spec}（写入 {path}）", flush=True)
    if config.env("AGENT3_MODEL"):
        print("注意：环境变量 AGENT3_MODEL 优先级更高，当前仍会覆盖该设置。", flush=True)
    return 0


def cmd_model(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=f"{SLUG} model", description="list providers; show/set the default model"
    )
    sub = parser.add_subparsers(dest="action", required=True)
    p_list = sub.add_parser("list", help="list providers (api_mode, credentials, models)")
    p_list.add_argument("--json", action="store_true")
    p_list.set_defaults(func=_cmd_list)
    p_show = sub.add_parser("show", help="show the effective default model and provider")
    p_show.set_defaults(func=_cmd_show)
    p_set = sub.add_parser("set", help="set the default model (persisted in ~/.agent3/config.yaml)")
    p_set.add_argument("spec")
    p_set.set_defaults(func=_cmd_set)
    args = parser.parse_args(argv)
    return int(args.func(args))
