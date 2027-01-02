"""Builtin plugin: read common document formats as plain text.

Single-point document extraction tool (PDF / DOCX / PPTX / XLSX / text).
Parsers are imported lazily so the plugin loads without the optional
``documents`` extra installed; missing parsers produce a clear tool error.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from langchain_core.tools import tool

_MAX_PAGES = 500
_MAX_ROWS = 500
_MIN_CHARS = 200
_MAX_CHARS = 200_000
_TEXT_SUFFIXES = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".log", ".yaml", ".yml"}


def _clamp(value: int, low: int, high: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = low
    return max(low, min(high, n))


def _read_pdf(path: Path, max_pages: int) -> str:
    import pdfplumber

    parts: list[str] = []
    with pdfplumber.open(path) as pdf:
        total = len(pdf.pages)
        for i, page in enumerate(pdf.pages[:max_pages], start=1):
            text = (page.extract_text() or "").strip()
            parts.append(f"--- Page {i} ---\n{text}" if text else f"--- Page {i} ---\n(no text)")
        if total > max_pages:
            parts.append(f"[{total - max_pages} more pages not read]")
    return "\n\n".join(parts)


def _read_docx(path: Path) -> str:
    from docx import Document

    doc = Document(str(path))
    parts = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
    for ti, table in enumerate(doc.tables, start=1):
        rows = []
        for row in table.rows:
            cells = [" ".join(c.text.split()) for c in row.cells]
            rows.append("\t".join(cells))
        if rows:
            parts.append(f"--- Table {ti} ---\n" + "\n".join(rows))
    return "\n\n".join(parts)


def _read_pptx(path: Path, max_pages: int) -> str:
    from pptx import Presentation

    prs = Presentation(str(path))
    slides = list(prs.slides)
    parts: list[str] = []
    for i, slide in enumerate(slides[:max_pages], start=1):
        lines: list[str] = []
        for shape in slide.shapes:
            text = getattr(shape, "text", None)
            if isinstance(text, str) and text.strip():
                lines.append(text.strip())
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                lines.append(f"[notes] {notes}")
        parts.append(f"--- Slide {i} ---\n" + ("\n".join(lines) or "(no text)"))
    if len(slides) > max_pages:
        parts.append(f"[{len(slides) - max_pages} more slides not read]")
    return "\n\n".join(parts)


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).replace("\t", " ").replace("\n", " ").strip()


def _read_xlsx(path: Path, max_pages: int) -> str:
    import openpyxl

    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    parts: list[str] = []
    try:
        for ws in wb.worksheets[:max_pages]:
            lines: list[str] = []
            for ri, row in enumerate(ws.iter_rows(values_only=True)):
                if ri >= _MAX_ROWS:
                    lines.append(f"[rows truncated at {_MAX_ROWS}]")
                    break
                cells = [_cell(c) for c in row]
                if any(cells):
                    lines.append("\t".join(cells))
            parts.append(f"--- Sheet: {ws.title} ---\n" + ("\n".join(lines) or "(empty)"))
    finally:
        wb.close()
    return "\n\n".join(parts)


def _extract(path: Path, max_pages: int) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return _read_pdf(path, max_pages)
    if suffix == ".docx":
        return _read_docx(path)
    if suffix == ".pptx":
        return _read_pptx(path, max_pages)
    if suffix in {".xlsx", ".xlsm"}:
        return _read_xlsx(path, max_pages)
    if suffix in _TEXT_SUFFIXES:
        return path.read_text(encoding="utf-8", errors="replace")
    raise ValueError(
        f"unsupported document type {suffix or '(none)'}; "
        "supported: .pdf .docx .pptx .xlsx .xlsm " + " ".join(sorted(_TEXT_SUFFIXES))
    )


@tool
def read_document(path: str, max_chars: int = 20000, max_pages: int = 50) -> str:
    """Read a document file as plain text (PDF, DOCX, PPTX, XLSX, or text files).

    Use the absolute path of the file (read_file only sees the session workspace).
    `max_pages` caps PDF pages, PPTX slides, or XLSX sheets; `max_chars` caps the
    returned text (200..200000).
    """
    p = Path(path).expanduser()
    if not p.is_file():
        return f"error: file not found: {p}"
    limit = _clamp(max_chars, _MIN_CHARS, _MAX_CHARS)
    pages = _clamp(max_pages, 1, _MAX_PAGES)
    try:
        text = _extract(p, pages)
    except ImportError as exc:
        return f"error: parser dependency missing for {p.suffix}: {exc}"
    except Exception as exc:
        return f"error reading {p.name}: {exc}"
    text = text.strip()
    if not text:
        return "(no extractable text)"
    total = len(text)
    if total > limit:
        text = text[:limit] + f"\n\n[truncated at {limit} chars; total {total}]"
    return text


def register(api: Any) -> None:
    api.register_tool(read_document, default_on=True)
    api.register_prompt(
        "read_document(path, max_chars=20000, max_pages=50) extracts plain text "
        "from PDF/DOCX/PPTX/XLSX/text files by absolute path; prefer it over ad-hoc "
        "parsing for those formats."
    )
