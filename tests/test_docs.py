"""Docs site sanity: nav files exist, relative links resolve, YAML parses."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
DOCS = REPO / "docs"
_LINK = re.compile(r"\]\(([^)]+)\)")


def _nav_files() -> list[str]:
    conf = yaml.safe_load((REPO / "mkdocs.yml").read_text(encoding="utf-8"))
    out: list[str] = []

    def walk(node: object) -> None:
        if isinstance(node, str):
            out.append(node)
        elif isinstance(node, list):
            for item in node:
                walk(item)
        elif isinstance(node, dict):
            for value in node.values():
                walk(value)

    walk(conf.get("nav") or [])
    return out


def test_mkdocs_nav_lists_existing_pages() -> None:
    conf = yaml.safe_load((REPO / "mkdocs.yml").read_text(encoding="utf-8"))
    assert conf["docs_dir"] == "docs"
    pages = _nav_files()
    assert len(pages) >= 8 and "index.md" in pages
    missing = [p for p in pages if not (DOCS / p).is_file()]
    assert not missing, f"nav points at missing pages: {missing}"
    on_disk = {p.name for p in DOCS.glob("*.md")}
    assert on_disk == {Path(p).name for p in pages}, "docs/ has pages the nav does not list"


def test_docs_relative_links_resolve() -> None:
    broken: list[str] = []
    for page in sorted(DOCS.glob("*.md")):
        for target in _LINK.findall(page.read_text(encoding="utf-8")):
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            path = target.split("#", 1)[0]
            resolved = (page.parent / path).resolve()
            if not resolved.exists():
                broken.append(f"{page.name}: {target}")
            elif DOCS.resolve() not in resolved.parents and resolved != DOCS.resolve():
                broken.append(f"{page.name}: {target} escapes docs/ (breaks mkdocs --strict)")
    assert not broken, broken


def test_every_page_has_a_title_and_no_front_matter() -> None:
    for page in sorted(DOCS.glob("*.md")):
        text = page.read_text(encoding="utf-8")
        assert not text.startswith("---"), f"{page.name} has YAML front-matter"
        first = text.splitlines()[0]
        assert first.startswith("# "), f"{page.name} should start with a '# title' heading"
