"""Encryption at rest (app/core/file_crypto.py): uploads are stored as
Fernet tokens, old plain files still read, rotation keeps old files open."""

import pytest
from cryptography.fernet import Fernet

from app.api.v1 import documents as documents_api
from app.core import file_crypto
from app.core.config import settings
from app.core.security import hash_password
from app.models.document import Document
from app.models.enums import UserRole
from app.models.user import User

KEY = Fernet.generate_key().decode()


@pytest.fixture
def key(monkeypatch):
    monkeypatch.setattr(settings, "FILE_ENCRYPTION_KEY", KEY)
    return KEY


def test_round_trip(tmp_path, key):
    p = tmp_path / "a.txt"
    p.write_bytes(b"The tenant shall pay rent.")
    assert file_crypto.encrypt_in_place(p) is True
    stored = p.read_bytes()
    assert stored.startswith(file_crypto.MAGIC)
    assert b"tenant" not in stored
    assert file_crypto.read_plain(p) == b"The tenant shall pay rent."
    assert not (tmp_path / "a.txt.tmp").exists()


def test_encrypting_twice_does_nothing(tmp_path, key):
    p = tmp_path / "a.txt"
    p.write_bytes(b"x")
    file_crypto.encrypt_in_place(p)
    once = p.read_bytes()
    assert file_crypto.encrypt_in_place(p) is False
    assert p.read_bytes() == once


def test_old_plain_file_still_readable(tmp_path, key):
    p = tmp_path / "old.txt"
    p.write_bytes(b"uploaded before encryption")
    assert file_crypto.read_plain(p) == b"uploaded before encryption"
    with file_crypto.plain_copy(p) as plain:
        assert plain == p                         # used where it is, no copy


def test_no_key_stores_plain(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "FILE_ENCRYPTION_KEY", "")
    p = tmp_path / "a.txt"
    p.write_bytes(b"x")
    assert file_crypto.encrypt_in_place(p) is False
    assert p.read_bytes() == b"x"


def test_encrypted_file_without_key_is_refused(tmp_path, key, monkeypatch):
    p = tmp_path / "a.txt"
    p.write_bytes(b"secret")
    file_crypto.encrypt_in_place(p)
    monkeypatch.setattr(settings, "FILE_ENCRYPTION_KEY", "")
    with pytest.raises(file_crypto.DecryptionError):
        file_crypto.read_plain(p)


def test_wrong_key_is_refused(tmp_path, key, monkeypatch):
    p = tmp_path / "a.txt"
    p.write_bytes(b"secret")
    file_crypto.encrypt_in_place(p)
    monkeypatch.setattr(settings, "FILE_ENCRYPTION_KEY", Fernet.generate_key().decode())
    with pytest.raises(file_crypto.DecryptionError):
        file_crypto.read_plain(p)


def test_key_rotation_keeps_old_files_readable(tmp_path, key, monkeypatch):
    p = tmp_path / "a.txt"
    p.write_bytes(b"secret")
    file_crypto.encrypt_in_place(p)
    new = Fernet.generate_key().decode()
    monkeypatch.setattr(settings, "FILE_ENCRYPTION_KEY", f"{new},{key}")
    assert file_crypto.read_plain(p) == b"secret"


def test_plain_copy_is_deleted_afterwards(tmp_path, key):
    p = tmp_path / "a.pdf"
    p.write_bytes(b"%PDF-1.4 body")
    file_crypto.encrypt_in_place(p)
    with file_crypto.plain_copy(p) as plain:
        assert plain != p and plain.suffix == ".pdf"
        assert plain.read_bytes() == b"%PDF-1.4 body"
    assert not plain.exists()


# ----- through the upload and analyse routes -----------------------------

@pytest.fixture
def auth(client, db_session):
    db_session.add(User(email="enc@gmail.com", password_hash=hash_password("TestPass123"),
                        full_name="Enc", role=UserRole.LAWYER, is_active=True, is_verified=True))
    db_session.commit()
    r = client.post("/api/v1/auth/login", json={"email": "enc@gmail.com", "password": "TestPass123"})
    return {"Authorization": "Bearer " + r.json()["tokens"]["access_token"]}


def test_upload_is_encrypted_on_disk_and_text_still_extracted(client, auth, key, tmp_path, monkeypatch, db_session):
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    r = client.post("/api/v1/documents/upload", headers=auth,
                    files={"file": ("lease.txt", b"The tenant shall pay rent monthly.", "text/plain")})
    assert r.status_code == 201, r.text
    assert "tenant" in r.json()["extracted_text"]
    [stored] = list(tmp_path.iterdir())
    assert stored.read_bytes().startswith(file_crypto.MAGIC)
    assert b"tenant" not in stored.read_bytes()


def test_re_extraction_reads_the_encrypted_file(client, auth, key, tmp_path, monkeypatch, db_session):
    """Analyse re-extracts when the stored text is empty; it must decrypt first."""
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    r = client.post("/api/v1/documents/upload", headers=auth,
                    files={"file": ("lease.txt", b"The tenant shall pay rent.", "text/plain")})
    doc = db_session.get(Document, __import__("uuid").UUID(r.json()["id"]))
    doc.extracted_text = None
    db_session.commit()

    seen = {}

    class SpyOCR:
        def extract(self, path):
            seen["bytes"] = path.read_bytes()
            return ""        # nothing extracted: the route refuses before any model call

    monkeypatch.setattr(documents_api, "get_ocr_service", lambda: SpyOCR())
    monkeypatch.setattr(documents_api, "SessionLocal", lambda: _NoClose(db_session))
    client.post(f"/api/v1/documents/{doc.id}/analyze", headers=auth)
    assert seen["bytes"] == b"The tenant shall pay rent."


class _NoClose:
    """Lets the analyse route's `with SessionLocal() as db` use the test session."""

    def __init__(self, s):
        self.s = s

    def __enter__(self):
        return self.s

    def __exit__(self, *a):
        return False
