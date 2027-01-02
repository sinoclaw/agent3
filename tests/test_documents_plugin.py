from __future__ import annotations

from pathlib import Path


def _call(path: Path, **kwargs) -> str:
    from agent3.builtin_plugins.documents import read_document

    return str(read_document.invoke({"path": str(path), **kwargs}))


def test_read_document_text_and_truncation(tmp_path: Path) -> None:
    p = tmp_path / "note.md"
    p.write_text("hello world\n" * 200, encoding="utf-8")
    full = _call(p)
    assert "hello world" in full
    cut = _call(p, max_chars=300)
    assert "truncated at 300 chars" in cut and len(cut) < 500


def test_read_document_pdf_docx_pptx_xlsx(tmp_path: Path) -> None:
    from docx import Document
    from openpyxl import Workbook
    from pptx import Presentation
    from pptx.util import Inches
    from reportlab.pdfgen import canvas

    pdf = tmp_path / "a.pdf"
    c = canvas.Canvas(str(pdf))
    c.drawString(72, 720, "PDF-TEXT-MARKER")
    c.save()
    assert "PDF-TEXT-MARKER" in _call(pdf)

    docx = tmp_path / "a.docx"
    d = Document()
    d.add_paragraph("DOCX-MARKER")
    d.save(str(docx))
    assert "DOCX-MARKER" in _call(docx)

    pptx = tmp_path / "a.pptx"
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    box = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(4), Inches(1))
    box.text_frame.text = "PPTX-MARKER"
    prs.save(str(pptx))
    assert "PPTX-MARKER" in _call(pptx)

    xlsx = tmp_path / "a.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "Data"
    ws.append(["name", "score"])
    ws.append(["alice", 42])
    wb.save(str(xlsx))
    out = _call(xlsx)
    assert "Sheet: Data" in out and "alice" in out and "42" in out


def test_read_document_errors(tmp_path: Path) -> None:
    missing = tmp_path / "nope.pdf"
    assert "file not found" in _call(missing)
    weird = tmp_path / "x.bin"
    weird.write_bytes(b"\x00\x01")
    assert "unsupported document type" in _call(weird)
