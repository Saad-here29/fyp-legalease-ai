"""Renders a contract version's text as a simple A4 PDF (Contract Drafting
PDF export). Plain word-wrapped body text, no styling beyond a bold-ish
title line — this is a document to print or attach, not a design piece."""

import fitz

_FONT = "helv"
_SIZE = 11
_LEADING = 15
_MARGIN = 50
_TITLE_SIZE = 16


def render_contract_pdf(title: str, meta_lines: list[str], content: str) -> bytes:
    """Render a title, grey meta lines, and word-wrapped body text onto A4 page(s),
    paginating as needed, and return the resulting PDF bytes."""
    page_w, page_h = fitz.paper_size("a4")
    usable_w = page_w - 2 * _MARGIN

    body_lines: list[str] = []
    for para in content.split("\n"):
        if not para.strip():
            body_lines.append("")
            continue
        body_lines.extend(_wrap_line(para, usable_w, _SIZE))

    doc = fitz.open()
    page = doc.new_page(width=page_w, height=page_h)
    y = _MARGIN + _TITLE_SIZE
    page.insert_text((_MARGIN, y), title, fontsize=_TITLE_SIZE, fontname=_FONT)
    y += _TITLE_SIZE + 6
    for line in meta_lines:
        page.insert_text((_MARGIN, y), line, fontsize=_SIZE - 1, fontname=_FONT, color=(0.4, 0.4, 0.4))
        y += _LEADING
    y += _LEADING

    for line in body_lines:
        if y > page_h - _MARGIN:
            page = doc.new_page(width=page_w, height=page_h)
            y = _MARGIN + _LEADING
        page.insert_text((_MARGIN, y), line, fontsize=_SIZE, fontname=_FONT)
        y += _LEADING

    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


def _wrap_line(text: str, max_width: float, fontsize: float) -> list[str]:
    font = fitz.Font(_FONT)
    words = text.split(" ")
    lines: list[str] = []
    current = ""
    for word in words:
        trial = f"{current} {word}".strip()
        if not current or font.text_length(trial, fontsize=fontsize) <= max_width:
            current = trial
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines or [""]
