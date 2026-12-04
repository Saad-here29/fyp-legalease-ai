"""Upload content checks (app/utils/file_check.py): magic bytes, empty files,
active PDF content, ZIP bombs and macros. Every refused upload leaves no
file on disk and no database row."""

import io
import zipfile

import pytest

from app.api.v1 import documents as documents_api
from app.core.config import settings
from app.core.security import hash_password
from app.models.document import Document
from app.models.enums import UserRole
from app.models.user import User


@pytest.fixture
def auth(client, db_session):
    db_session.add(User(email="sec-upload@gmail.com", password_hash=hash_password("TestPass123"),
                        full_name="Uploader", role=UserRole.LAWYER, is_active=True, is_verified=True))
    db_session.commit()
    r = client.post("/api/v1/auth/login", json={"email": "sec-upload@gmail.com", "password": "TestPass123"})
    return {"Authorization": "Bearer " + r.json()["tokens"]["access_token"]}


@pytest.fixture
def folder(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))

    class FakeOCR:
        def extract(self, _path):
            return "some text"

    monkeypatch.setattr(documents_api, "get_ocr_service", lambda: FakeOCR())
    return tmp_path


def _post(client, auth, name, data):
    return client.post("/api/v1/documents/upload", headers=auth,
                       files={"file": (name, data, "application/octet-stream")})


def _pdf(extra_page_js: bool = False) -> bytes:
    import pymupdf
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Lease agreement")
    if extra_page_js:
        xref = doc.get_new_xref()
        doc.update_object(xref, "<< /S /JavaScript /JS (app.alert(1)) >>")
        doc.xref_set_key(doc.pdf_catalog(), "OpenAction", f"{xref} 0 R")
    return doc.tobytes()


def _docx(extra: dict[str, bytes] | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", "<w:document>hello</w:document>")
        for name, data in (extra or {}).items():
            z.writestr(name, data)
    return buf.getvalue()


def _nothing_kept(folder, db_session):
    assert list(folder.iterdir()) == []
    assert db_session.query(Document).count() == 0


# ----- accepted ---------------------------------------------------------

@pytest.mark.parametrize("name,data", [
    ("lease.txt", "The tenant shall pay rent.".encode()),
    ("urdu.txt", "کرایہ دار کرایہ ادا کرے گا".encode()),
    ("utf16.txt", "﻿Rent".encode("utf-16")),
    ("scan.png", b"\x89PNG\r\n\x1a\n" + b"0" * 32),
    ("scan.jpg", b"\xff\xd8\xff\xe0" + b"0" * 32),
])
def test_real_files_are_accepted(client, auth, folder, name, data):
    r = _post(client, auth, name, data)
    assert r.status_code == 201, r.text


def test_real_pdf_and_docx_are_accepted(client, auth, folder):
    assert _post(client, auth, "lease.pdf", _pdf()).status_code == 201
    assert _post(client, auth, "lease.docx", _docx()).status_code == 201


def test_stored_name_is_random_not_the_client_name(client, auth, folder):
    _post(client, auth, "my-secret-lease.txt", b"text")
    [stored] = list(folder.iterdir())
    assert "secret" not in stored.name
    assert len(stored.stem) == 32 and stored.suffix == ".txt"


# ----- refused ----------------------------------------------------------

@pytest.mark.parametrize("name", ["invoice.pdf", "photo.png", "photo.jpg", "notes.docx", "notes.txt"])
def test_renamed_executable_is_refused(client, auth, folder, db_session, name):
    r = _post(client, auth, name, b"MZ\x90\x00" + b"\x00" * 200)
    assert r.status_code == 415
    _nothing_kept(folder, db_session)


@pytest.mark.parametrize("name", ["a.txt", "a.pdf", "a.docx", "a.png"])
def test_empty_file_is_refused(client, auth, folder, db_session, name):
    r = _post(client, auth, name, b"")
    assert r.status_code == 422
    assert "empty" in r.json()["error"]["message"]
    _nothing_kept(folder, db_session)


def test_pdf_with_javascript_is_refused(client, auth, folder, db_session):
    r = _post(client, auth, "lease.pdf", _pdf(extra_page_js=True))
    assert r.status_code == 422
    assert "scripts" in r.json()["error"]["message"]
    _nothing_kept(folder, db_session)


def test_pdf_with_hex_escaped_javascript_name_is_refused(client, auth, folder, db_session):
    data = b"%PDF-1.4\n1 0 obj << /S /J#61vaScript /JS (x) >> endobj\n%%EOF"
    r = _post(client, auth, "lease.pdf", data)
    assert r.status_code == 422
    _nothing_kept(folder, db_session)


def test_pdf_with_embedded_file_is_refused(client, auth, folder, db_session):
    import pymupdf
    doc = pymupdf.open()
    doc.new_page()
    doc.embfile_add("payload.exe", b"MZ" + b"\x00" * 50)
    r = _post(client, auth, "lease.pdf", doc.tobytes())
    assert r.status_code == 422
    _nothing_kept(folder, db_session)


def test_damaged_pdf_is_refused(client, auth, folder, db_session):
    r = _post(client, auth, "lease.pdf", b"%PDF-1.4\nthis is not a pdf body")
    assert r.status_code == 422
    _nothing_kept(folder, db_session)


def test_zip_bomb_docx_is_refused(client, auth, folder, db_session):
    bomb = _docx({"word/media/big.bin": b"\x00" * (20 * 1024 * 1024)})   # 20 MB of zeros packs to ~20 KB
    r = _post(client, auth, "lease.docx", bomb)
    assert r.status_code == 422
    assert "ZIP bomb" in r.json()["error"]["message"]
    _nothing_kept(folder, db_session)


def test_docx_with_macros_is_refused(client, auth, folder, db_session):
    r = _post(client, auth, "lease.docx", _docx({"word/vbaProject.bin": b"macro"}))
    assert r.status_code == 422
    _nothing_kept(folder, db_session)


def test_zip_that_is_not_a_docx_is_refused(client, auth, folder, db_session):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("evil.exe", b"MZ")
    r = _post(client, auth, "lease.docx", buf.getvalue())
    assert r.status_code == 415
    _nothing_kept(folder, db_session)


def test_binary_named_txt_is_refused(client, auth, folder, db_session):
    r = _post(client, auth, "notes.txt", b"abc\x00\x01\x02")
    assert r.status_code == 415
    _nothing_kept(folder, db_session)


def test_path_traversal_name_cannot_escape_the_folder(client, auth, folder, tmp_path):
    r = _post(client, auth, "../../escape.txt", b"text")
    assert r.status_code == 201
    assert r.json()["filename"] == "escape.txt"
    assert [p.parent for p in folder.iterdir()] == [folder]
    assert not (tmp_path.parent / "escape.txt").exists()
