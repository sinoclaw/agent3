"""Hindsight memory layer tests (client monkeypatched — no network)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from agent3.tools import memory


class FakeClient:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.closed = False

    def create_bank(self, bank_id: str, name: str) -> None:
        self.calls.append(("create_bank", bank_id, name))

    def recall(self, bank_id: str, query: str, max_tokens: int = 1024):
        self.calls.append(("recall", bank_id, query, max_tokens))
        return SimpleNamespace(results=[SimpleNamespace(text="a fact"), SimpleNamespace(text="  ")])

    def retain(self, bank_id: str, content: str, context=None):
        self.calls.append(("retain", bank_id, content))
        return SimpleNamespace(success=True, items_count=2, usage=SimpleNamespace(total_tokens=12))

    def reflect(self, bank_id: str, query: str, max_tokens: int = 1024):
        self.calls.append(("reflect", bank_id, query))
        return SimpleNamespace(answer="synthesised answer")

    def list_memories(self, bank_id: str, search_query=None, limit: int = 10):
        self.calls.append(("list", bank_id, search_query, limit))
        return SimpleNamespace(
            items=[
                SimpleNamespace(text="fact one", fact_type="world", id="abcdef123456"),
                SimpleNamespace(text="  ", fact_type="memory", id="x"),
            ]
        )

    def close(self) -> None:
        self.closed = True


def test_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT3_HINDSIGHT_URL", "http://127.0.0.1:1234")
    monkeypatch.setenv("AGENT3_MEMORY_BANK", "custom")
    assert memory.base_url() == "http://127.0.0.1:1234"
    assert memory.default_bank() == "custom"


def test_recall_retain_reflect_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    c = FakeClient()
    monkeypatch.setattr(memory, "_client", lambda url=None: c)

    out = memory.recall_text("what?", bank_id="b1")
    assert out == "- a fact"
    assert c.calls[-1] == ("recall", "b1", "what?", 1024)

    msg = memory.retain_text("remember this", bank_id="b1")
    assert "retained: ok=True items=2" in msg and "tokens=12" in msg

    assert memory.reflect_text("summarise", bank_id="b1") == "synthesised answer"
    assert c.closed is True


def test_not_found_responses_are_graceful(monkeypatch: pytest.MonkeyPatch) -> None:
    class MissingClient(FakeClient):
        def recall(self, **kw):  # type: ignore[override]
            raise RuntimeError("NotFoundException: (404) bank")

        def retain(self, **kw):  # type: ignore[override]
            if not any(c[0] == "create_bank" for c in self.calls):
                raise RuntimeError("not found (404)")
            return SimpleNamespace(success=True, items_count=1, usage=None)

        def reflect(self, **kw):  # type: ignore[override]
            raise RuntimeError("(404) missing")

    c = MissingClient()
    monkeypatch.setattr(memory, "_client", lambda url=None: c)
    assert "no memories yet" in memory.recall_text("q")
    assert "no memories yet" in memory.reflect_text("q")
    msg = memory.retain_text("new")
    assert "retained:" in msg and any(x[0] == "create_bank" for x in c.calls)


def test_list_memories_text(monkeypatch: pytest.MonkeyPatch) -> None:
    c = FakeClient()
    monkeypatch.setattr(memory, "_client", lambda url=None: c)
    out = memory.list_memories_text("fact", limit=5, bank_id="b1")
    assert "- [world] fact one (id=abcdef12)" in out
    assert c.calls[-1] == ("list", "b1", "fact", 5)
    assert c.closed is True


def test_memory_tools_wire_to_functions(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(memory, "recall_text", lambda query, bank_id=None, url=None: f"R:{query}")
    monkeypatch.setattr(
        memory, "retain_text", lambda content, bank_id=None, url=None: f"S:{content}"
    )
    monkeypatch.setattr(memory, "reflect_text", lambda query, bank_id=None, url=None: f"F:{query}")
    monkeypatch.setattr(
        memory,
        "list_memories_text",
        lambda query="", limit=10, bank_id=None, url=None: f"L:{query}:{limit}",
    )
    tools = {t.name: t for t in memory.make_memory_tools(bank_id="b")}
    assert set(tools) == {
        "memory_recall",
        "memory_save",
        "memory_reflect",
        "memory_list",
        "memory_search_pages",
        "memory_list_pages",
        "memory_read_page",
    }
    assert tools["memory_recall"].invoke({"query": "x"}) == "R:x"
    assert tools["memory_save"].invoke({"content": "y"}) == "S:y"
    assert tools["memory_reflect"].invoke({"query": "z"}) == "F:z"
    assert tools["memory_list"].invoke({"query": "q", "limit": 3}) == "L:q:3"


def test_page_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    class PagesClient(FakeClient):
        def search_pages(self, bank_id: str, q: str, limit: int = 5):
            return SimpleNamespace(
                results=[SimpleNamespace(id="p1", name="Runbook", snippet="restart steps")]
            )

        def get_page_tree(self, bank_id: str):
            leaf = SimpleNamespace(
                kind="page", name="Runbook", id="p1", description="ops", children=[]
            )
            folder = SimpleNamespace(
                kind="folder", name="Ops", id="f1", description="", children=[leaf]
            )
            return SimpleNamespace(roots=[folder])

        def get_page(self, bank_id: str, page_id: str):
            return SimpleNamespace(markdown="# Runbook\nrestart", body="restart")

        def create_page(self, bank_id: str, name: str, source_query: str, parent_id=None):
            # the real client returns CreatePageResponse(page_id=..., operation_id=...)
            return SimpleNamespace(page_id="kp-42", operation_id="op-1")

    c = PagesClient()
    monkeypatch.setattr(memory, "_client", lambda url=None: c)
    assert "Runbook (id=p1): restart steps" in memory.search_pages_text("restart", bank_id="b")
    tree = memory.list_pages_text(bank_id="b")
    assert "[folder] Ops (id=f1)" in tree and "  - [page] Runbook (id=p1)" in tree
    assert memory.read_page_text("p1", bank_id="b").startswith("# Runbook")
    assert memory.read_page_text("", bank_id="b") == "read_page: empty page_id"
    created = memory.create_page_text("Runbook", "how to restart", bank_id="b")
    assert "created page: Runbook (id=kp-42)" in created


class PermissiveClient(FakeClient):
    """FakeClient that accepts any keyword filters and records them."""

    def recall(self, **kw):
        self.calls.append(("recall_kw", kw))
        return SimpleNamespace(results=[SimpleNamespace(text="hit")])

    def retain(self, **kw):
        self.calls.append(("retain_kw", kw))
        return SimpleNamespace(success=True, items_count=1, usage=SimpleNamespace(total_tokens=3))

    def reflect(self, **kw):
        self.calls.append(("reflect_kw", kw))
        return SimpleNamespace(answer="ok")

    def list_memories(self, **kw):
        self.calls.append(("list_kw", kw))
        return SimpleNamespace(items=[SimpleNamespace(text="seen", fact_type="world", id="i1")])


def test_optional_filters_are_passed_through(monkeypatch: pytest.MonkeyPatch) -> None:
    c = PermissiveClient()
    monkeypatch.setattr(memory, "_client", lambda url=None: c)
    assert memory.recall_text("q", bank_id="b", budget="low", types=["world"], tags="t") == "- hit"
    kw = c.calls[-1][1]
    assert kw["budget"] == "low" and kw["types"] == ["world"] and kw["tags"] == "t"
    assert memory.recall_text("q", bank_id="b", include_entities=True) == "- hit"
    assert c.calls[-1][1]["include_entities"] is True

    memory.retain_text("x", bank_id="b", tags="t", metadata={"k": 1}, document_id="d1")
    kw = c.calls[-1][1]
    assert kw["tags"] == "t" and kw["metadata"] == {"k": 1} and kw["document_id"] == "d1"

    assert memory.reflect_text("q", bank_id="b", tags="t", context="ctx") == "ok"
    kw = c.calls[-1][1]
    assert kw["context"] == "ctx" and kw["tags"] == "t"

    assert memory.list_memories_text(
        "q", limit=999, bank_id="b", type="world", tags="t", state="valid", document_id="d1"
    ).startswith("- [world] seen")
    kw = c.calls[-1][1]
    assert kw["limit"] == 50 and kw["type"] == "world" and kw["state"] == "valid"


def test_other_client_errors_propagate(monkeypatch: pytest.MonkeyPatch) -> None:
    class Boom(FakeClient):
        def recall(self, **kw):
            raise RuntimeError("boom")

        def retain(self, **kw):
            raise RuntimeError("boom")

        def reflect(self, **kw):
            raise RuntimeError("boom")

        def list_memories(self, **kw):
            raise RuntimeError("boom")

    monkeypatch.setattr(memory, "_client", lambda url=None: Boom())
    for call in (
        lambda: memory.recall_text("q"),
        lambda: memory.retain_text("x"),
        lambda: memory.reflect_text("q"),
        lambda: memory.list_memories_text("q"),
    ):
        with pytest.raises(RuntimeError):
            call()


def test_memory_tools_forward_optional_filters(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple] = []
    monkeypatch.setattr(
        memory, "recall_text", lambda query, bank_id=None, url=None, **kw: (seen.append(kw), "R")[1]
    )
    monkeypatch.setattr(
        memory,
        "retain_text",
        lambda content, bank_id=None, url=None, **kw: (seen.append(kw), "S")[1],
    )
    monkeypatch.setattr(
        memory,
        "reflect_text",
        lambda query, bank_id=None, url=None, **kw: (seen.append(kw), "F")[1],
    )
    monkeypatch.setattr(
        memory,
        "list_memories_text",
        lambda query="", limit=10, bank_id=None, url=None, **kw: (seen.append(kw), "L")[1],
    )
    tools = {t.name: t for t in memory.make_memory_tools(bank_id="b")}
    assert (
        tools["memory_recall"].invoke(
            {
                "query": "q",
                "budget": "low",
                "types": "world, experience",
                "tags": "a",
                "include_entities": True,
            }
        )
        == "R"
    )
    assert seen[-1] == {
        "budget": "low",
        "types": ["world", "experience"],
        "tags": ["a"],
        "include_entities": True,
    }
    assert tools["memory_save"].invoke({"content": "c", "context": "ctx", "tags": "a,b"}) == "S"
    assert seen[-1] == {"context": "ctx", "tags": ["a", "b"]}
    assert tools["memory_reflect"].invoke({"query": "q", "budget": "mid", "tags": "x"}) == "F"
    assert seen[-1] == {"budget": "mid", "tags": ["x"]}
    assert tools["memory_list"].invoke({"query": "q", "type": "world", "state": "valid"}) == "L"
    assert seen[-1] == {"type": "world", "state": "valid"}


def test_page_create_tool_is_opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENT3_HINDSIGHT_PAGE_CREATE", "1")
    monkeypatch.setattr(
        memory, "create_page_text", lambda **kw: f"created {kw['name']} parent={kw['parent_id']}"
    )
    tools = {t.name: t for t in memory.make_memory_tools(bank_id="b")}
    assert "memory_create_page" in tools
    assert tools["memory_create_page"].invoke({"name": "P", "source_query": "q"}) == (
        "created P parent=None"
    )
    assert (
        tools["memory_create_page"].invoke({"name": "P", "source_query": "q", "parent_id": "f1"})
        == "created P parent=f1"
    )


def test_read_page_falls_back_to_body(monkeypatch: pytest.MonkeyPatch) -> None:
    class BodyOnly(FakeClient):
        def get_page(self, bank_id: str, page_id: str):
            return SimpleNamespace(markdown="", body="# body only")

    monkeypatch.setattr(memory, "_client", lambda url=None: BodyOnly())
    assert memory.read_page_text("p1", bank_id="b") == "# body only"
