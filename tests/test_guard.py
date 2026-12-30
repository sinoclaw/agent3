"""Secret/PII guard: redaction, masking, and the places that must apply it."""

from __future__ import annotations

import json
from types import SimpleNamespace

from agent3.core import guard

SECRET_TEXT = (
    "OPENAI key sk-proj-abcdefghijklmnopqrstuvwxyz123456 and "
    "ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 "
    "aws AKIAIOSFODNN7EXAMPLE token Bearer abcdefghijklmnopqrstuvwxyz "
    "db postgres://user:s3cr3tpw@db.example.com:5432/x "
    'config api_key="superSecretValue123"'
)

PEM = (
    "-----BEGIN RSA " + "PRIVATE KEY-----\nMIIEow\n-----END RSA " + "PRIVATE KEY-----"
)  # built at runtime; keeps the repo secret-scan quiet


def test_redact_secrets_covers_common_credential_shapes() -> None:
    out = guard.redact_secrets(SECRET_TEXT)
    for leaked in (
        "sk-proj-abcdefghij",
        "ghp_ABCDEF",
        "AKIAIOSFODNN7EXAMPLE",
        "abcdefghijklmnopqrstuvwxyz",
        "s3cr3tpw",
        "superSecretValue123",
    ):
        assert leaked not in out
    assert "[REDACTED:api_key]" in out and "[REDACTED:github_token]" in out
    assert "[REDACTED:aws_key]" in out and "Bearer [REDACTED]" in out
    assert "postgres://user:[REDACTED]@db.example.com:5432/x" in out
    assert "[REDACTED]" in out
    pem = guard.redact_secrets("x " + PEM + " y")
    assert "MIIEow" not in pem and "[REDACTED:private_key]" in pem
    # ordinary prose stays untouched
    assert (
        guard.redact_secrets("hello world, no secrets here 123")
        == "hello world, no secrets here 123"
    )


def test_mask_pii_masks_email_phone_id_and_luhn_card() -> None:
    text = "联我 a.b@example.com / 13812345678 / 11010519900307123X / card 4111 1111 1111 1111"
    out = guard.scrub(text)
    assert "a.b@example.com" not in out and "[EMAIL]" in out
    assert "13812345678" not in out and "[PHONE]" in out
    assert "11010519900307123X" not in out and "[ID_CARD]" in out
    assert "4111 1111 1111 1111" not in out and "[BANK_CARD]" in out
    # a random 16-digit number that fails Luhn is not treated as a bank card
    assert "[BANK_CARD]" not in guard.mask_pii("order id 1234 5678 9012 3456")
    # pii=False only hides secrets
    assert guard.scrub("mail a@b.co", pii=False) == "mail a@b.co"


def test_scrub_value_and_findings() -> None:
    args = {"command": "export API_KEY=sk-1234567890abcdefghijk", "nested": ["a@b.com", 3]}
    cleaned = guard.scrub_value(args)
    assert (
        "sk-1234" not in cleaned["command"]
        and cleaned["nested"][0] == "[EMAIL]"
        and cleaned["nested"][1] == 3
    )
    kinds = guard.findings("x a@b.com sk-1234567890abcdefghijk")
    assert "email" in kinds and "api_key" in kinds


def test_obs_and_approval_summary_never_store_secrets(tmp_path, monkeypatch) -> None:
    from agent3.channels.approval import PendingApproval
    from agent3.infra import obs

    token = obs.set_session_dir(tmp_path)
    try:
        obs.record(
            "tool",
            tool="execute",
            args=str({"command": "echo sk-1234567890abcdefghijk"}),
            reason="x",
        )
    finally:
        obs.reset(token)
    rows = obs.read_events(tmp_path)
    assert rows and "sk-1234567890abcdefghijk" not in json.dumps(rows)

    req = PendingApproval(
        "execute",
        {"command": "curl -H 'Authorization: Bearer abcdefghijklmnopqrstuvwxyz' https://x"},
        "network",
    )
    s = req.summary()
    assert "abcdefghijklmnopqrstuvwxyz" not in s and "[REDACTED" in s


def test_memory_retain_scrubs_before_persisting(monkeypatch) -> None:
    from agent3.tools import memory

    saved: list[tuple] = []

    class C:
        def retain(self, bank_id, content, context=None):
            saved.append((content, context))
            return SimpleNamespace(success=True, items_count=1, usage=None)

        def close(self):
            pass

    monkeypatch.setattr(memory, "_client", lambda url=None: C())
    memory.retain_text(
        "user mail a@b.com key sk-1234567890abcdefghijk",
        bank_id="b",
        context="ctx sk-1234567890abcdefghijk",
    )
    assert saved and "sk-1234" not in saved[0][0] and "[EMAIL]" in saved[0][0]
    assert "sk-1234" not in (saved[0][1] or "")


def test_security_tool_output_is_redacted(monkeypatch, tmp_path) -> None:
    from langchain_core.messages import ToolMessage

    from agent3.core.security import SecurityPolicy, make_security_middleware

    policy = SecurityPolicy(mode="system", workspace=tmp_path, extra_paths=[tmp_path])
    mw = make_security_middleware(policy)

    class Req:
        tool_call = {"name": "execute", "args": {"command": "cat x"}, "id": "call-1"}

    def handler(request):  # noqa: ANN001, ANN202
        return ToolMessage(
            content="token=sk-1234567890abcdefghijk\nmail a@b.com",
            tool_call_id="call-1",
            name="execute",
        )

    out = mw.wrap_tool_call(Req(), handler)
    assert "sk-1234" not in out.content and "[REDACTED:api_key]" in out.content
    assert "a@b.com" in out.content  # tool output only hides secrets, not PII
    monkeypatch.setenv("AGENT3_GUARD_OUTPUT", "off")
    out2 = mw.wrap_tool_call(Req(), handler)
    assert "sk-1234" in out2.content


def test_store_scrubs_credentials_before_persisting(tmp_path) -> None:
    from langchain_core.messages import AIMessage, HumanMessage

    from agent3.infra import store

    store.append_transcript(tmp_path, 1, "my key sk-1234567890abcdefghijk", "ok")
    rows = store.read_jsonl(tmp_path / "transcript.jsonl")
    assert "sk-1234" not in rows[0]["user"] and "[REDACTED:api_key]" in rows[0]["user"]

    store.append_messages(
        tmp_path,
        [HumanMessage(content="key sk-1234567890abcdefghijk"), AIMessage(content="done")],
    )
    raw = (tmp_path / "messages.jsonl").read_text(encoding="utf-8")
    assert "sk-1234567890abcdefghijk" not in raw
    hist = store.load_history(tmp_path)
    assert "[REDACTED:api_key]" in hist[0].content
