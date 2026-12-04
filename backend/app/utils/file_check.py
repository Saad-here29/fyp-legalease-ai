"""Upload content checks: the bytes must match the extension, and PDFs and
DOCX files must not carry active or oversized content.

The extension alone says nothing about a file: "invoice.pdf" can be a
Windows program. Each type is checked by its signature (magic bytes):

    PDF   %PDF-            within the first 1,024 bytes (the PDF spec allows leading junk)
    DOCX  PK\\x03\\x04       a ZIP that holds word/document.xml
    PNG   \\x89PNG\\r\\n\\x1a\\n
    JPG   \\xff\\xd8\\xff
    TXT   no signature: no NUL bytes, no program header, decodes as UTF-8 (or UTF-16 with a BOM)

PDFs are refused when they hold JavaScript, launch actions, embedded files
or rich media. DOCX files are refused when their unpacked size or
compression ratio points to a ZIP bomb, or when they hold macros.
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path

from app.core.exceptions import UnsupportedMediaType, ValidationFailed
from app.models.enums import FileType

PDF_MAGIC = b"%PDF-"
ZIP_MAGIC = b"PK\x03\x04"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPG_MAGIC = b"\xff\xd8\xff"
# Program headers that must never pass as text: Windows (MZ), Linux (ELF), macOS (Mach-O), scripts (#!).
EXECUTABLE_MAGIC = (b"MZ", b"\x7fELF", b"\xfe\xed\xfa", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"#!")

# Name tokens that make a PDF run something or carry something.
_PDF_ACTIVE = re.compile(rb"/(JavaScript|JS|Launch|EmbeddedFiles?|RichMedia|XFA)\b")
_PDF_NAME_ESCAPE = re.compile(rb"#([0-9A-Fa-f]{2})")

DOCX_MAX_UNPACKED = 100 * 1024 * 1024   # 100 MB once unzipped
DOCX_MAX_RATIO = 100                    # unpacked / packed; real DOCX files are about 3-10
DOCX_MAX_ENTRIES = 2000


def _mismatch(file_type: FileType) -> UnsupportedMediaType:
    return UnsupportedMediaType(
        message=f"This file is not a real {file_type.value.upper()} file.",
        hint="The file's contents do not match its extension. Upload the original document.",
    )


def _unsafe(what: str) -> ValidationFailed:
    return ValidationFailed(
        message=f"This file was refused: {what}.",
        hint="Save or print it to a plain PDF, DOCX or TXT without active content, and upload that.",
    )


def check_upload(path: Path, file_type: FileType) -> None:
    """Raise if the stored file is empty, is not what its extension says, or
    carries unsafe content. Called after the upload is written and before
    any text is extracted from it."""
    size = path.stat().st_size
    if size == 0:
        raise ValidationFailed(message="The file is empty.", hint="Choose a file that has content.")
    with path.open("rb") as f:
        head = f.read(1024)

    if file_type == FileType.PDF:
        if PDF_MAGIC not in head:
            raise _mismatch(file_type)
        _check_pdf(path)
    elif file_type == FileType.DOCX:
        if not head.startswith(ZIP_MAGIC):
            raise _mismatch(file_type)
        _check_docx(path, size)
    elif file_type == FileType.PNG:
        if not head.startswith(PNG_MAGIC):
            raise _mismatch(file_type)
    elif file_type == FileType.JPG:
        if not head.startswith(JPG_MAGIC):
            raise _mismatch(file_type)
    elif file_type == FileType.TXT:
        _check_text(path, head)


def _check_text(path: Path, head: bytes) -> None:
    if head.startswith(EXECUTABLE_MAGIC):
        raise _mismatch(FileType.TXT)
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):          # UTF-16 with a byte-order mark
        try:
            data.decode("utf-16")
            return
        except UnicodeDecodeError:
            raise _mismatch(FileType.TXT) from None
    if b"\x00" in data:
        raise _mismatch(FileType.TXT)
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        raise _mismatch(FileType.TXT) from None


def _check_pdf(path: Path) -> None:
    raw = path.read_bytes()
    # "/J#61vaScript" is the same name as "/JavaScript" in PDF syntax.
    if _PDF_ACTIVE.search(_PDF_NAME_ESCAPE.sub(lambda m: bytes([int(m.group(1), 16)]), raw)):
        raise _unsafe("the PDF contains scripts, launch actions or embedded files")
    # Objects can also hide inside compressed object streams, which the byte
    # scan above cannot read. PyMuPDF opens them.
    try:
        import pymupdf
    except ImportError:  # pragma: no cover — PyMuPDF is in requirements.txt
        return
    try:
        doc = pymupdf.open(stream=raw, filetype="pdf")
    except Exception:  # noqa: BLE001 — any parse failure means a broken PDF
        raise _unsafe("the PDF is damaged and cannot be opened") from None
    with doc:
        if doc.page_count == 0:
            raise _unsafe("the PDF has no pages")
        if doc.embfile_count():
            raise _unsafe("the PDF contains embedded files")
        for xref in range(1, doc.xref_length()):
            try:
                obj = doc.xref_object(xref, compressed=False)
            except Exception:  # noqa: BLE001 — a single unreadable object is skipped
                continue
            if _PDF_ACTIVE.search(obj.encode("latin-1", "ignore")):
                raise _unsafe("the PDF contains scripts, launch actions or embedded files")


def _check_docx(path: Path, packed: int) -> None:
    try:
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
            names = {i.filename for i in infos}
    except zipfile.BadZipFile:
        raise _mismatch(FileType.DOCX) from None
    if "word/document.xml" not in names:
        raise _mismatch(FileType.DOCX)
    if len(infos) > DOCX_MAX_ENTRIES:
        raise _unsafe("the document holds too many parts")
    unpacked = sum(i.file_size for i in infos)
    if unpacked > DOCX_MAX_UNPACKED or unpacked > packed * DOCX_MAX_RATIO:
        raise _unsafe("the document unpacks to far more than its size (a possible ZIP bomb)")
    if any(n.lower().endswith("vbaproject.bin") for n in names):
        raise _unsafe("the document contains macros")
