"""Config dataclasses + ``**overrides`` constructors (retired PLR0913 waivers).

Every wide constructor/factory now takes ``(config=<dataclass>, **overrides)``:
the dataclass documents and types the options, individual keywords still work, and
an unknown keyword raises ``TypeError`` instead of being silently dropped.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agent3.channels import gateway, web
from agent3.core import turn_engine as te
from agent3.infra import ledger
from agent3.infra.config import coerce_config


def test_coerce_config_merges_and_validates() -> None:
    cfg = ledger.ManifestFields(session="s", turn=1, model="m")
    assert coerce_config(ledger.ManifestFields, cfg, {}, "x") is cfg
    merged = coerce_config(ledger.ManifestFields, cfg, {"turn": 2}, "x")
    assert merged.session == "s" and merged.turn == 2  # original untouched
    assert cfg.turn == 1
    with pytest.raises(TypeError, match="unknown keyword argument"):
        coerce_config(ledger.ManifestFields, None, {"nope": 1}, "x")
    with pytest.raises(TypeError, match="config must be"):
        coerce_config(ledger.ManifestFields, te.TurnEngineConfig(), {}, "x")


def test_turn_engine_config_object_and_overrides(tmp_path: Path) -> None:
    cfg = te.TurnEngineConfig(model="cfg-model", output_dir=tmp_path)
    e = te.TurnEngine(config=cfg)
    assert e.model == "cfg-model" and e.output_dir == tmp_path
    e2 = te.TurnEngine(config=cfg, model="override-model")
    assert e2.model == "override-model" and e2.output_dir == tmp_path
    with pytest.raises(TypeError, match="TurnEngine: unknown keyword"):
        te.TurnEngine(model="m", output_dir=tmp_path, outputdir=tmp_path)


def test_processor_config_object(tmp_path: Path) -> None:
    cfg = gateway.ProcessorConfig(model="m", output_dir=tmp_path, security="off")
    proc = gateway.Agent3Processor(config=cfg)
    assert proc.model == "m" and proc.engine.output_dir == tmp_path
    with pytest.raises(TypeError, match="Agent3Processor: unknown keyword"):
        gateway.Agent3Processor(model="m", output_dir=tmp_path, bogus=True)


def test_manifest_fields_object(tmp_path: Path) -> None:
    fields = ledger.ManifestFields(
        session="s",
        turn=3,
        model="m",
        security="off",
        workspace=tmp_path,
        prompt="p",
        usage={"prompt_tokens": 1, "completion_tokens": 2},
        cost_cny=0.5,
        elapsed_s=1.0,
    )
    entry = ledger.build_manifest(config=fields)
    assert entry["session"] == "s" and entry["turn"] == 3
    assert entry["prompt_tokens"] == 1 and entry["cost_cny"] == 0.5
    with pytest.raises(TypeError, match="build_manifest: unknown keyword"):
        ledger.build_manifest(session="s", turn=1, sessions="typo")


def test_serve_web_rejects_unknown_keyword() -> None:
    with pytest.raises(TypeError, match="serve_web: unknown keyword"):
        web.serve_web(port=0, prot=1)
