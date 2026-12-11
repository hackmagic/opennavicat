"""Tests for the SSH tunnel.

paramiko is exercised through a stand-in module: no SSH server is reachable
from a unit test, but every failure path this module is about is decided by
the exception paramiko raises, so the stand-in reproduces exactly that.
"""

from __future__ import annotations

import types
from typing import Any
from unittest.mock import patch

import pytest

from open_navicat.dal.ssh_tunnel import SSHTunnel
from open_navicat.errors import DriverNotFoundError, SSHTunnelError
from open_navicat.models import ConnectionInfo


class FakeSSHError(Exception):
    """Stands in for ``paramiko.SSHException``."""


class FakeAuthenticationError(FakeSSHError):
    """Stands in for ``paramiko.AuthenticationException``."""


class FakePasswordRequiredError(FakeSSHError):
    """Stands in for ``paramiko.PasswordRequiredException``."""


class FakeBadHostKeyError(FakeSSHError):
    """Stands in for ``paramiko.BadHostKeyException``."""


class FakeNoValidConnectionsError(FakeSSHError):
    """Stands in for ``paramiko.ssh_exception.NoValidConnectionsError``."""


def _info(**overrides: Any) -> ConnectionInfo:
    fields: dict[str, Any] = {
        "id": "s1",
        "name": "bastion",
        "engine": "postgresql",
        "host": "db.internal",
        "port": 5432,
        "user": "app",
        "use_ssh": True,
        "ssh_host": "bastion.example.com",
        "ssh_port": 22,
        "ssh_user": "ops",
        "ssh_password": "hunter2",
    }
    fields.update(overrides)
    return ConnectionInfo(**fields)


def _fake_paramiko(
    *,
    connect_error: Exception | None = None,
    pkey_error: Exception | None = None,
) -> tuple[Any, dict[str, Any]]:
    """A stand-in for the paramiko module plus the connect kwargs it captured."""
    captured: dict[str, Any] = {}

    class FakePKey:
        @classmethod
        def from_private_key_file(cls, path: str) -> Any:
            if pkey_error is not None:
                raise pkey_error
            return "auto-detected-key"

    class FakeEd25519Key:
        @classmethod
        def from_private_key_file(cls, path: str) -> Any:
            return "ed25519-key"

    class FakeECDSAKey:
        @classmethod
        def from_private_key_file(cls, path: str) -> Any:
            return "ecdsa-key"

    class FakeRSAKey:
        @classmethod
        def from_private_key_file(cls, path: str) -> Any:
            return "rsa-key"

    class FakeSSHClient:
        def __init__(self) -> None:
            self.policy: Any = None

        def set_missing_host_key_policy(self, policy: Any) -> None:
            self.policy = policy

        def connect(self, **kwargs: Any) -> None:
            captured.update(kwargs)
            if connect_error is not None:
                raise connect_error

        def get_transport(self) -> Any:
            return None

        def close(self) -> None:
            pass

    module = types.SimpleNamespace(
        SSHClient=FakeSSHClient,
        AutoAddPolicy=lambda: "auto-add-policy",
        PKey=FakePKey,
        Ed25519Key=FakeEd25519Key,
        ECDSAKey=FakeECDSAKey,
        RSAKey=FakeRSAKey,
        SSHException=FakeSSHError,
        AuthenticationException=FakeAuthenticationError,
        PasswordRequiredException=FakePasswordRequiredError,
        BadHostKeyException=FakeBadHostKeyError,
        ssh_exception=types.SimpleNamespace(
            NoValidConnectionsError=FakeNoValidConnectionsError,
        ),
    )
    return module, captured


def _always_fails(message: str) -> Any:
    """A key loader that always refuses the file."""

    def loader(cls: Any, path: str) -> Any:
        raise ValueError(message)

    return classmethod(loader)


class TestSSHTunnelState:
    def test_close_is_safe_before_connect(self) -> None:
        # The transport attribute only came into existence after a successful
        # connect(), so the failure path -- which closes the tunnel -- died
        # with an AttributeError and hid the real error.
        tunnel = SSHTunnel(_info())
        tunnel.close()
        assert tunnel.is_active() is False
        assert tunnel.last_error is None

    def test_missing_paramiko_is_a_typed_driver_error(self) -> None:
        tunnel = SSHTunnel(_info())
        with patch.dict("sys.modules", {"paramiko": None}):
            with pytest.raises(DriverNotFoundError):
                tunnel.connect()
        assert isinstance(tunnel.last_error, DriverNotFoundError)


class TestSSHTunnelFailures:
    def test_authentication_failure_is_reported_as_such(self) -> None:
        tunnel = SSHTunnel(_info())
        module, _ = _fake_paramiko(
            connect_error=FakeAuthenticationError("Authentication failed.")
        )
        with patch.dict("sys.modules", {"paramiko": module}):
            assert tunnel.connect() is False

        err = tunnel.last_error
        assert isinstance(err, SSHTunnelError)
        assert "authentication failed" in str(err)
        assert isinstance(err.raw, FakeAuthenticationError)
        # the password must never show up in the message
        assert "hunter2" not in str(err)

    def test_unreachable_host_is_reported_as_such(self) -> None:
        tunnel = SSHTunnel(_info())
        module, _ = _fake_paramiko(connect_error=ConnectionRefusedError("Connection refused"))
        with patch.dict("sys.modules", {"paramiko": module}):
            assert tunnel.connect() is False

        err = tunnel.last_error
        assert isinstance(err, SSHTunnelError)
        assert "could not be reached" in str(err)

    def test_timeout_is_reported_as_such(self) -> None:
        tunnel = SSHTunnel(_info())
        module, _ = _fake_paramiko(connect_error=TimeoutError("timed out"))
        with patch.dict("sys.modules", {"paramiko": module}):
            assert tunnel.connect() is False

        err = tunnel.last_error
        assert isinstance(err, SSHTunnelError)
        assert "could not be reached" in str(err)

    def test_handshake_failure_is_reported_as_such(self) -> None:
        tunnel = SSHTunnel(_info())
        module, _ = _fake_paramiko(connect_error=FakeSSHError("banner exchange failed"))
        with patch.dict("sys.modules", {"paramiko": module}):
            assert tunnel.connect() is False

        err = tunnel.last_error
        assert isinstance(err, SSHTunnelError)
        assert "handshake failed" in str(err)

    def test_refused_ports_are_reported_as_unreachable(self) -> None:
        # paramiko reports "every port refused" as an SSHException, but the
        # network is what failed.
        tunnel = SSHTunnel(_info())
        module, _ = _fake_paramiko(
            connect_error=FakeNoValidConnectionsError("Unable to connect to port 22")
        )
        with patch.dict("sys.modules", {"paramiko": module}):
            assert tunnel.connect() is False

        err = tunnel.last_error
        assert isinstance(err, SSHTunnelError)
        assert "could not be reached" in str(err)

    def test_encrypted_key_without_passphrase_is_reported_as_such(self) -> None:
        tunnel = SSHTunnel(_info(ssh_key_file="C:/keys/id_ed25519"))
        module, _ = _fake_paramiko(
            connect_error=FakePasswordRequiredError("Key is encrypted")
        )
        with patch.dict("sys.modules", {"paramiko": module}):
            assert tunnel.connect() is False

        err = tunnel.last_error
        assert isinstance(err, SSHTunnelError)
        assert "passphrase" in str(err)


class TestSSHTunnelKeys:
    def test_auto_detection_loads_the_key(self) -> None:
        tunnel = SSHTunnel(_info(ssh_key_file="C:/keys/id_ed25519"))
        module, captured = _fake_paramiko()
        with patch.dict("sys.modules", {"paramiko": module}):
            assert tunnel.connect() is True
        assert captured["pkey"] == "auto-detected-key"
        assert "password" not in captured
        tunnel.close()

    def test_ed25519_key_is_loaded_when_detection_fails(self) -> None:
        # Modern SSH clients default to ed25519 keys, so a loader pinned to
        # RSA rejected everything else.
        tunnel = SSHTunnel(_info(ssh_key_file="C:/keys/id_ed25519"))
        module, captured = _fake_paramiko(pkey_error=ValueError("unknown key type"))
        with patch.dict("sys.modules", {"paramiko": module}):
            assert tunnel.connect() is True
        assert captured["pkey"] == "ed25519-key"
        tunnel.close()

    def test_ecdsa_key_is_loaded_when_earlier_types_fail(self) -> None:
        tunnel = SSHTunnel(_info(ssh_key_file="C:/keys/id_ecdsa"))
        module, captured = _fake_paramiko(pkey_error=ValueError("unknown key type"))
        module.Ed25519Key.from_private_key_file = _always_fails("not an ed25519 key")
        with patch.dict("sys.modules", {"paramiko": module}):
            assert tunnel.connect() is True
        assert captured["pkey"] == "ecdsa-key"
        tunnel.close()

    def test_unusable_key_is_reported_as_such(self) -> None:
        tunnel = SSHTunnel(_info(ssh_key_file="C:/keys/id_ed25519"))
        module, _ = _fake_paramiko(pkey_error=ValueError("unknown key type"))
        module.Ed25519Key.from_private_key_file = _always_fails("not an ed25519 key")
        module.ECDSAKey.from_private_key_file = _always_fails("not an ecdsa key")
        module.RSAKey.from_private_key_file = _always_fails("not an rsa key")
        with patch.dict("sys.modules", {"paramiko": module}):
            assert tunnel.connect() is False

        err = tunnel.last_error
        assert isinstance(err, SSHTunnelError)
        assert "private key" in str(err)
