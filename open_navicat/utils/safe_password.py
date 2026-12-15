"""Secure password storage with encryption and system keyring.

New secrets are encrypted with a random key kept in the operating system's
credential vault (``keyring``).  When no vault is available (headless Linux,
CI, minimal desktops) a random master key is created in the user's private
configuration directory with owner-only permissions instead of deriving a
predictable key from the machine name.  The old ``.machine_key`` scheme is
only used to decrypt and migrate legacy ``enc:v1:`` values.
"""

from __future__ import annotations

import base64
import logging
import os

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from open_navicat.config import DATA_DIR
from open_navicat.errors import PasswordDecryptionError, PasswordEncryptionError

#: Marker written in front of every newly encrypted value.
#:
#: Stored passwords are tagged so a stored value is never *guessed* to be
#: ciphertext: a value that carries the marker is decrypted, a value without
#: it is a legacy plaintext password.  Trying to decrypt first and falling
#: back to "plaintext" would turn a lost key into an empty password.
#:
#: ``enc:v1:`` is the legacy format derived from ``.machine_key``; it is
#: accepted for reading and rewritten to ``enc:v2:`` by the migration.
ENCRYPTED_PREFIX = "enc:v2:"
LEGACY_ENCRYPTED_PREFIX = "enc:v1:"

KEYRING_SERVICE = "OpenNavicat"
KEYRING_ACCOUNT = "local-password-encryption-key"
MASTER_KEY_FILENAME = ".master_key"

_log = logging.getLogger(__name__)

#: Process-wide cipher.  Built on first use so a broken key file surfaces as
#: a readable error instead of an import-time crash.
_cipher: Fernet | None = None


def _restrict_key_file(path: os.PathLike[str] | str) -> None:
    """Best-effort owner-only permissions for the fallback master key file."""
    try:
        os.chmod(path, 0o600)
    except OSError as exc:  # Windows ACLs are managed by the profile directory
        _log.debug("could not restrict permissions on %s: %s", path, exc)


def _read_or_create_fallback_key() -> bytes:
    """Return a random master key stored with owner-only permissions."""
    key_file = DATA_DIR / MASTER_KEY_FILENAME
    if key_file.exists():
        data = key_file.read_bytes().strip()
        if not data:
            raise ValueError(f"master key file {key_file} is empty")
        _restrict_key_file(key_file)
        return data

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    key = Fernet.generate_key()
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    try:
        fd = os.open(key_file, flags, 0o600)
    except FileExistsError:
        # Another process won the creation race; use its key.
        return key_file.read_bytes().strip()
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(key)
    finally:
        _restrict_key_file(key_file)
    return key


def _load_keyring_key() -> bytes:
    """Fetch or create the master key in the OS credential vault."""
    import keyring

    saved = keyring.get_password(KEYRING_SERVICE, KEYRING_ACCOUNT)
    if saved:
        return saved.encode("ascii")
    key = Fernet.generate_key()
    keyring.set_password(KEYRING_SERVICE, KEYRING_ACCOUNT, key.decode("ascii"))
    return key


def _get_machine_key() -> bytes:
    """Return the current master key, preferring the system keyring.

    The keyring is authoritative when available.  If it is missing or its
    backend cannot be reached (common on headless systems), fall back to a
    random master key file readable only by the current user.  Unlike the old
    implementation, the fallback key is never derived from public data such as
    ``COMPUTERNAME``.
    """
    try:
        return _load_keyring_key()
    except Exception as exc:  # noqa: BLE001 - keyring backends fail in many ways
        _log.warning(
            "system keyring unavailable (%s); using an owner-protected master key file",
            exc,
        )
        return _read_or_create_fallback_key()


def _get_legacy_cipher() -> Fernet:
    """Build the old machine-derived cipher for reading ``enc:v1:`` values."""
    key_file = DATA_DIR / ".machine_key"
    if key_file.exists():
        return Fernet(key_file.read_bytes())
    machine_id = os.environ.get("COMPUTERNAME", "opennavicat-default").encode()
    salt = b"opennavicat-salt-v1"
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=100000)
    key = base64.urlsafe_b64encode(kdf.derive(machine_id))
    return Fernet(key)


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
        try:
            return _get_legacy_cipher().decrypt(ciphertext.encode()).decode()
        except Exception:
            return ""


def mask_password(password: str, visible_chars: int = 2) -> str:
    """Return a masked version of the password for display purposes."""
    if len(password) <= visible_chars:
        return "*" * len(password)
    return password[:visible_chars] + "*" * (len(password) - visible_chars)


def is_encrypted(value: str) -> bool:
    """Return True when *value* carries the encrypted-storage marker."""
    return isinstance(value, str) and (
        value.startswith(ENCRYPTED_PREFIX) or value.startswith(LEGACY_ENCRYPTED_PREFIX)
    )


def is_legacy_encrypted(value: str) -> bool:
    """Return True for a value produced by the old machine-key scheme."""
    return isinstance(value, str) and value.startswith(LEGACY_ENCRYPTED_PREFIX)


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
    legacy = is_legacy_encrypted(stored)
    try:
        cipher = _get_legacy_cipher() if legacy else _get_cipher()
        prefix = LEGACY_ENCRYPTED_PREFIX if legacy else ENCRYPTED_PREFIX
        return cipher.decrypt(stored[len(prefix) :].encode()).decode()
    except Exception as exc:
        raise PasswordDecryptionError(
            "the stored password could not be decrypted; the local encryption key "
            "is missing or does not belong to this configuration directory",
            from_exc=exc,
        ) from exc


def migrate_stored_password(stored: str) -> str:
    """Rewrite a legacy ``enc:v1:`` value with the current key scheme.

    Current values and plaintext are returned in their encrypted current form;
    an unreadable legacy value raises :class:`PasswordDecryptionError` so the
    caller never drops a secret silently.
    """
    if not stored:
        return ""
    if stored.startswith(ENCRYPTED_PREFIX):
        return stored
    plaintext = decrypt_stored_password(stored)
    return ENCRYPTED_PREFIX + encrypt_password(plaintext)
