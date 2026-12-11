"""Secure password storage with encryption and system keyring."""

from __future__ import annotations

import base64
import os

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from open_navicat.config import DATA_DIR
from open_navicat.errors import PasswordDecryptionError, PasswordEncryptionError

#: Marker written in front of every encrypted value.
#:
#: Stored passwords are tagged so a stored value is never *guessed* to be
#: ciphertext: a value that carries the marker is decrypted, a value without
#: it is a legacy plaintext password.  Trying to decrypt first and falling
#: back to "plaintext" would turn a lost key into an empty password.
ENCRYPTED_PREFIX = "enc:v1:"

#: Process-wide cipher.  Built on first use so a broken key file surfaces as
#: a readable error instead of an import-time crash.
_cipher: Fernet | None = None


def _get_machine_key() -> bytes:
    """Derive a machine-specific Fernet key from a unique device identifier."""
    key_file = DATA_DIR / ".machine_key"
    if key_file.exists():
        return key_file.read_bytes()
    # Generate key from machine identifier
    machine_id = os.environ.get("COMPUTERNAME", "opennavicat-default").encode()
    salt = b"opennavicat-salt-v1"
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=100000)
    key = base64.urlsafe_b64encode(kdf.derive(machine_id))
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    key_file.write_bytes(key)
    return key


def _get_cipher() -> Fernet:
    """Return the shared cipher, preparing the local key on first use."""
    global _cipher
    if _cipher is None:
        try:
            _cipher = Fernet(_get_machine_key())
        except Exception as exc:
            raise PasswordEncryptionError(
                "the local encryption key could not be prepared; restore or remove "
                "the .machine_key file in the OpenNavicat data directory",
                from_exc=exc,
            ) from exc
    return _cipher


def encrypt_password(plaintext: str) -> str:
    """Encrypt a password for local storage."""
    if not plaintext:
        return ""
    return _get_cipher().encrypt(plaintext.encode()).decode()


def decrypt_password(ciphertext: str) -> str:
    """Decrypt a previously encrypted password."""
    if not ciphertext:
        return ""
    try:
        return _get_cipher().decrypt(ciphertext.encode()).decode()
    except Exception:
        return ""


def mask_password(password: str, visible_chars: int = 2) -> str:
    """Return a masked version of the password for display purposes."""
    if len(password) <= visible_chars:
        return "*" * len(password)
    return password[:visible_chars] + "*" * (len(password) - visible_chars)


def is_encrypted(value: str) -> bool:
    """Return True when *value* carries the encrypted-storage marker."""
    return isinstance(value, str) and value.startswith(ENCRYPTED_PREFIX)


def encrypt_stored_password(plaintext: str) -> str:
    """Encrypt *plaintext* into the marked form used by the local database.

    The result is ``enc:v1:`` followed by the Fernet token.  A value that
    already carries the marker is returned unchanged, so storing a value twice
    never encrypts a ciphertext twice.
    """
    if not plaintext:
        return ""
    if is_encrypted(plaintext):
        return plaintext
    return ENCRYPTED_PREFIX + encrypt_password(plaintext)


def decrypt_stored_password(stored: str) -> str:
    """Decrypt a value written by :func:`encrypt_stored_password`.

    Unlike :func:`decrypt_password` this never answers with an empty string:
    a value that cannot be decrypted raises :class:`PasswordDecryptionError`
    so the caller can tell the user that the local key is missing or belongs
    to another machine.
    """
    if not stored:
        return ""
    if not is_encrypted(stored):
        raise PasswordDecryptionError(
            "the stored password does not carry the expected encryption marker"
        )
    cipher = _get_cipher()
    try:
        return cipher.decrypt(stored[len(ENCRYPTED_PREFIX) :].encode()).decode()
    except Exception as exc:
        raise PasswordDecryptionError(
            "the stored password could not be decrypted; the local encryption key "
            "is missing or does not belong to this configuration directory",
            from_exc=exc,
        ) from exc
