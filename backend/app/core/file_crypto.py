"""Encryption at rest for uploaded documents (Fernet: AES-128-CBC + HMAC-SHA256).

The key comes from FILE_ENCRYPTION_KEY in the environment, never from the
code or the database. Several keys may be given, comma-separated: the first
encrypts, all of them decrypt, so a key can be rotated without losing old
files.

An encrypted file starts with MAGIC. A file without it is an upload stored
before encryption was switched on, and is read as it is: old plain files
stay readable. With no key set, new files are stored plain and a warning is
logged once.

Make a key with:
    python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
"""

from __future__ import annotations

import contextlib
import os
import tempfile
from collections.abc import Iterator
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from app.core.config import settings
from app.core.exceptions import AppException
from app.core.logging import logger

MAGIC = b"LEENC1\n"
_warned = False


class DecryptionError(AppException):
    """The file is marked encrypted but no configured key opens it."""

    status_code = 500
    code = "document_unreadable"
    hint = "The server's encryption key is missing or wrong. Contact the administrator."


def _cipher() -> MultiFernet | None:
    keys = [k.strip() for k in (settings.FILE_ENCRYPTION_KEY or "").split(",") if k.strip()]
    if not keys:
        global _warned
        if not _warned:
            logger.warning("FILE_ENCRYPTION_KEY is not set: uploaded documents are stored unencrypted.")
            _warned = True
        return None
    return MultiFernet([Fernet(k.encode()) for k in keys])


def is_encrypted(path: Path) -> bool:
    """Whether the file on disk starts with the encryption MAGIC marker."""
    with path.open("rb") as f:
        return f.read(len(MAGIC)) == MAGIC


def encrypt_in_place(path: Path) -> bool:
    """Replace the file's contents with their encrypted form. Returns False
    (file untouched) when no key is configured. The new contents are written
    to a sibling temp file and renamed over the original, so a crash never
    leaves a half-written file."""
    cipher = _cipher()
    if cipher is None or is_encrypted(path):
        return False
    token = cipher.encrypt(path.read_bytes())
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(MAGIC + token)
    os.replace(tmp, path)
    return True


def read_plain(path: Path) -> bytes:
    """The file's original bytes, whether it is stored encrypted or plain."""
    data = path.read_bytes()
    if not data.startswith(MAGIC):
        return data
    cipher = _cipher()
    if cipher is None:
        raise DecryptionError("The document is encrypted but FILE_ENCRYPTION_KEY is not set.")
    try:
        return cipher.decrypt(data[len(MAGIC):])
    except InvalidToken:
        raise DecryptionError("No configured key can decrypt this document.") from None


@contextlib.contextmanager
def plain_copy(path: Path) -> Iterator[Path]:
    """A path to the plain contents, for parsers that need a file (PDF, DOCX,
    OCR). A plain file is used where it is; an encrypted one is decrypted to
    a private temp file (same extension) that is deleted afterwards."""
    if not path.exists() or not is_encrypted(path):
        yield path
        return
    fd, name = tempfile.mkstemp(suffix=path.suffix)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(read_plain(path))
        yield tmp
    finally:
        tmp.unlink(missing_ok=True)
