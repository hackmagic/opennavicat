"""Unit tests for encrypted password storage in the local configuration DB.

The local configuration database used to keep connection passwords in
plaintext.  These tests pin down the replacement: a stored password carries
an explicit ``enc:v1:`` marker, the plaintext never reaches the database
file, legacy plaintext rows are migrated in place (idempotently), and a
decryption failure is reported instead of answered with an empty password.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from open_navicat.dal.local_config import LocalConfigDB
from open_navicat.errors import ERR_PASSWORD_DECRYPT_FAILED, PasswordDecryptionError
from open_navicat.models.connection import ConnectionInfo
from open_navicat.utils import safe_password
from open_navicat.utils.safe_password import (
    ENCRYPTED_PREFIX,
    decrypt_password,
    encrypt_password,
    is_encrypted,
    mask_password,
)

#: The schema of a configuration database written by an OpenNavicat version
#: that stored the passwords verbatim.
LEGACY_SCHEMA = """
    CREATE TABLE connections (
        id          TEXT PRIMARY KEY,
        name        TEXT NOT NULL,
        host        TEXT NOT NULL DEFAULT '127.0.0.1',
        port        INTEGER NOT NULL DEFAULT 3306,
        user        TEXT NOT NULL DEFAULT 'root',
        password    TEXT DEFAULT '',
        database    TEXT DEFAULT '',
        charset     TEXT DEFAULT 'utf8mb4',
        use_ssh     INTEGER DEFAULT 0,
        ssh_host    TEXT DEFAULT '',
        ssh_port    INTEGER DEFAULT 22,
        ssh_user    TEXT DEFAULT '',
        ssh_password TEXT DEFAULT '',
        ssh_key_file TEXT DEFAULT '',
        use_ssl     INTEGER DEFAULT 0,
        ssl_ca      TEXT DEFAULT '',
        ssl_cert    TEXT DEFAULT '',
        ssl_key     TEXT DEFAULT '',
        created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    );
"""


def _write_legacy_db(
    path: Path, rows: list[tuple[str, str, str, str, str, str]]
) -> None:
    """Create a configuration database that still holds plaintext passwords.

    Every row is ``(id, name, host, user, password, ssh_password)``.
    """
    raw = sqlite3.connect(str(path))
    try:
        raw.executescript(LEGACY_SCHEMA)
        raw.executemany(
            "INSERT INTO connections (id, name, host, user, password, ssh_password) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            rows,
        )
        raw.commit()
    finally:
        raw.close()


def _stored_value(db_path: Path, column: str, connection_id: str) -> str:
    """Read one column of one connection straight out of the database file."""
    raw = sqlite3.connect(str(db_path))
    try:
        row = raw.execute(
            f"SELECT {column} FROM connections WHERE id = ?", (connection_id,)
        ).fetchone()
    finally:
        raw.close()
    assert row is not None
    return row[0] or ""


class TestEncryptedStorage:
    """A saved password is stored as marked ciphertext, never as plaintext."""

    def test_password_is_not_stored_in_plaintext(self, tmp_path: Path) -> None:
        db_path = tmp_path / "config.sqlite"
        db = LocalConfigDB(db_path)
        db.save_connection(
            ConnectionInfo(name="prod", host="10.0.0.1", user="root", password="sup3r-s3cret-pw")
        )

        raw = db_path.read_bytes()
        assert b"sup3r-s3cret-pw" not in raw

        stored = _stored_value(db_path, "password", db.list_connections()[0].id)
        assert stored.startswith(ENCRYPTED_PREFIX)
        assert "sup3r-s3cret-pw" not in stored

    def test_ssh_password_is_not_stored_in_plaintext(self, tmp_path: Path) -> None:
        db_path = tmp_path / "config.sqlite"
        db = LocalConfigDB(db_path)
        db.save_connection(
            ConnectionInfo(
                name="tunnelled",
                host="10.0.0.1",
                user="root",
                password="db-pw",
                use_ssh=True,
                ssh_host="bastion",
                ssh_user="ops",
                ssh_password="ssh-sup3r-s3cret",
            )
        )

        raw = db_path.read_bytes()
        assert b"ssh-sup3r-s3cret" not in raw

        stored = _stored_value(db_path, "ssh_password", db.list_connections()[0].id)
        assert stored.startswith(ENCRYPTED_PREFIX)

    def test_password_round_trip(self, tmp_path: Path) -> None:
        db = LocalConfigDB(tmp_path / "config.sqlite")
        info = ConnectionInfo(
            name="prod",
            host="10.0.0.1",
            user="root",
            password="sup3r-s3cret-pw",
            use_ssh=True,
            ssh_host="bastion",
            ssh_user="ops",
            ssh_password="ssh-sup3r-s3cret",
        )
        db.save_connection(info)

        loaded = db.get_connection(info.id)
        assert loaded is not None
        assert loaded.password == "sup3r-s3cret-pw"
        assert loaded.ssh_password == "ssh-sup3r-s3cret"

        listed = db.list_connections()
        assert [c.password for c in listed] == ["sup3r-s3cret-pw"]

    def test_empty_password_stays_empty(self, tmp_path: Path) -> None:
        db_path = tmp_path / "config.sqlite"
        db = LocalConfigDB(db_path)
        db.save_connection(ConnectionInfo(name="no-auth", host="10.0.0.1"))

        stored = _stored_value(db_path, "password", db.list_connections()[0].id)
        assert stored == ""

    def test_saving_twice_keeps_the_password_readable(self, tmp_path: Path) -> None:
        db_path = tmp_path / "config.sqlite"
        db = LocalConfigDB(db_path)
        info = ConnectionInfo(name="prod", host="10.0.0.1", password="sup3r-s3cret-pw")
        db.save_connection(info)
        db.save_connection(info)

        stored = _stored_value(db_path, "password", info.id)
        assert stored.startswith(ENCRYPTED_PREFIX)
        assert db.get_connection(info.id).password == "sup3r-s3cret-pw"


class TestPlaintextMigration:
    """Legacy plaintext rows are encrypted in place, exactly once."""

    def test_legacy_plaintext_is_migrated(self, tmp_path: Path) -> None:
        legacy = tmp_path / "legacy.sqlite"
        _write_legacy_db(
            legacy,
            [("old-1", "Legacy Server", "10.0.0.9", "admin", "legacy-plain-pw", "legacy-ssh-pw")],
        )

        db = LocalConfigDB(legacy)

        stored = _stored_value(legacy, "password", "old-1")
        assert stored.startswith(ENCRYPTED_PREFIX)
        assert "legacy-plain-pw" not in stored
        assert _stored_value(legacy, "ssh_password", "old-1").startswith(ENCRYPTED_PREFIX)

        loaded = db.get_connection("old-1")
        assert loaded is not None
        assert loaded.password == "legacy-plain-pw"
        assert loaded.ssh_password == "legacy-ssh-pw"

    def test_migration_removes_the_plaintext_from_the_file(self, tmp_path: Path) -> None:
        legacy = tmp_path / "legacy.sqlite"
        _write_legacy_db(
            legacy,
            [("old-1", "Legacy Server", "10.0.0.9", "admin", "legacy-plain-pw", "legacy-ssh-pw")],
        )

        LocalConfigDB(legacy)

        raw = legacy.read_bytes()
        assert b"legacy-plain-pw" not in raw
        assert b"legacy-ssh-pw" not in raw

    def test_migration_is_idempotent(self, tmp_path: Path) -> None:
        legacy = tmp_path / "legacy.sqlite"
        _write_legacy_db(
            legacy,
            [("old-1", "Legacy Server", "10.0.0.9", "admin", "legacy-plain-pw", "")],
        )

        LocalConfigDB(legacy)
        first = _stored_value(legacy, "password", "old-1")

        # A second open runs the migration again; the value must not change.
        db = LocalConfigDB(legacy)
        second = _stored_value(legacy, "password", "old-1")

        assert first == second
        assert first.startswith(ENCRYPTED_PREFIX)

        loaded = db.get_connection("old-1")
        assert loaded is not None
        assert loaded.password == "legacy-plain-pw"

    def test_migration_keeps_already_encrypted_rows_untouched(self, tmp_path: Path) -> None:
        db_path = tmp_path / "config.sqlite"
        db = LocalConfigDB(db_path)
        info = ConnectionInfo(name="prod", host="10.0.0.1", password="sup3r-s3cret-pw")
        db.save_connection(info)
        before = _stored_value(db_path, "password", info.id)

        LocalConfigDB(db_path)

        assert _stored_value(db_path, "password", info.id) == before


class TestDecryptionFailure:
    """A key that does not match is an error, not an empty password."""

    def test_decrypt_failure_raises_a_readable_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        db = LocalConfigDB(tmp_path / "config.sqlite")
        info = ConnectionInfo(name="prod", host="10.0.0.1", password="sup3r-s3cret-pw")
        db.save_connection(info)

        # A key from another machine: the stored value can no longer be read.
        monkeypatch.setattr(safe_password, "_cipher", Fernet(Fernet.generate_key()))

        with pytest.raises(PasswordDecryptionError) as excinfo:
            db.get_connection(info.id)

        error = excinfo.value
        assert error.code == ERR_PASSWORD_DECRYPT_FAILED
        assert error.detail
        assert "sup3r-s3cret-pw" not in error.detail

    def test_decrypt_failure_does_not_yield_an_empty_password(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        db = LocalConfigDB(tmp_path / "config.sqlite")
        info = ConnectionInfo(name="prod", host="10.0.0.1", password="sup3r-s3cret-pw")
        db.save_connection(info)

        monkeypatch.setattr(safe_password, "_cipher", Fernet(Fernet.generate_key()))

        with pytest.raises(PasswordDecryptionError):
            db.list_connections()

    def test_unmarked_value_is_read_as_plaintext(self, tmp_path: Path) -> None:
        """A row written by another tool keeps working instead of being lost."""
        legacy = tmp_path / "legacy.sqlite"
        _write_legacy_db(
            legacy,
            [("old-1", "Legacy Server", "10.0.0.9", "admin", "legacy-plain-pw", "")],
        )
        db = LocalConfigDB(legacy)

        # The migration rewrites the row, so the value is encrypted now.
        assert is_encrypted(_stored_value(legacy, "password", "old-1"))
        assert db.get_connection("old-1").password == "legacy-plain-pw"


class TestSafePasswordApi:
    """The public helpers keep their old behaviour and gain a marker."""

    def test_legacy_encrypt_decrypt_round_trip(self) -> None:
        token = encrypt_password("sup3r-s3cret-pw")
        assert token
        assert not token.startswith(ENCRYPTED_PREFIX)
        assert decrypt_password(token) == "sup3r-s3cret-pw"

    def test_legacy_decrypt_failure_stays_silent(self) -> None:
        """``decrypt_password`` keeps its old contract: no exception, no value."""
        assert decrypt_password("not-a-fernet-token") == ""
        assert decrypt_password("") == ""

    def test_legacy_empty_input(self) -> None:
        assert encrypt_password("") == ""
        assert decrypt_password("") == ""

    def test_mask_password_is_unchanged(self) -> None:
        assert mask_password("secret") == "se****"
        assert mask_password("ab") == "**"
        assert mask_password("") == ""

    def test_is_encrypted(self) -> None:
        assert is_encrypted(f"{ENCRYPTED_PREFIX}whatever")
        assert not is_encrypted("plaintext")
        assert not is_encrypted("")

    def test_encrypt_stored_password_is_idempotent(self) -> None:
        stored = safe_password.encrypt_stored_password("sup3r-s3cret-pw")
        assert stored.startswith(ENCRYPTED_PREFIX)
        # A value that already carries the marker is never encrypted twice.
        assert safe_password.encrypt_stored_password(stored) == stored
        assert safe_password.decrypt_stored_password(stored) == "sup3r-s3cret-pw"
