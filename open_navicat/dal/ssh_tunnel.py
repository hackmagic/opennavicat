"""SSH tunnel manager using paramiko for local port forwarding.

Creates a local listening socket that forwards connections through SSH
to the target database host:port (standard local port forwarding).
"""

from __future__ import annotations

import socket
import threading
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - typing only
    import paramiko  # type: ignore[import-untyped]

from open_navicat.errors import DriverNotFoundError, SSHTunnelError
from open_navicat.models.connection import ConnectionInfo


class SSHTunnel:
    """Manages an SSH port-forward tunnel to the target database host."""

    def __init__(self, info: ConnectionInfo) -> None:
        self._info = info
        self._client: Any = None
        # Initialised here on purpose: the failure path of connect() closes
        # the tunnel and close() reads the transport.  An attribute that only
        # came into existence after a *successful* connect() turned the real
        # error into an AttributeError, which hid the cause completely.
        self._transport: Any = None
        self._local_port: int = 0
        self._server_sock: socket.socket | None = None
        self._running = False
        self._last_error: BaseException | None = None

    @property
    def local_port(self) -> int:
        return self._local_port

    @property
    def last_error(self) -> BaseException | None:
        """Why the last :meth:`connect` failed, if it failed.

        The connection pool reads this to explain a failed tunnel.  Without it
        the user only saw "ssh tunnel to host:22 failed" and could not tell
        a bad password from an unreachable host or an unusable key.
        """
        return self._last_error

    @staticmethod
    def _require_paramiko() -> Any:
        """Import paramiko on first use.

        A CLI process that never opens a tunnel should not pay for
        paramiko (and its cryptography stack) at import time; the
        standalone CLI build excludes it entirely.
        """
        try:
            import paramiko
        except ImportError:
            return None
        return paramiko

    def connect(self) -> bool:
        """Establish SSH connection and start local port forwarding."""
        paramiko = self._require_paramiko()
        if paramiko is None:
            error = DriverNotFoundError(
                "SSH support requires paramiko; install with: pip install paramiko"
            )
            self._last_error = error
            raise error
        try:
            self._client = paramiko.SSHClient()
            self._client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

            kwargs: dict[str, Any] = {
                "hostname": self._info.ssh_host,
                "port": self._info.ssh_port or 22,
                "username": self._info.ssh_user,
                "timeout": self._info.connect_timeout or 10,
            }

            if self._info.ssh_key_file:
                kwargs["pkey"] = self._load_private_key(paramiko)
            else:
                kwargs["password"] = self._info.ssh_password

            self._client.connect(**kwargs)
            self._transport = self._client.get_transport()

            # Start local port forwarding
            self._server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self._server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self._server_sock.bind(("127.0.0.1", 0))
            self._server_sock.listen(5)
            self._local_port = self._server_sock.getsockname()[1]
            self._running = True

            # Forwarding thread
            def _forward() -> None:
                while self._running:
                    try:
                        server_sock = self._server_sock
                        if server_sock is None:
                            break
                        client_sock, _ = server_sock.accept()
                        threading.Thread(
                            target=self._handle_client,
                            args=(client_sock,),
                            daemon=True,
                        ).start()
                    except Exception:
                        break

            threading.Thread(target=_forward, daemon=True).start()
            return True

        except Exception as exc:
            # Keep the cause: whether the credentials, the network or the key
            # were at fault is the one thing the user can act on.
            self._last_error = self._describe(exc)
            self.close()
            return False

    def _load_private_key(self, paramiko: Any) -> Any:
        """Load the private key, whatever type it is.

        Modern SSH clients default to ed25519 (or ecdsa) keys, so pinning the
        loader to RSA rejected every key but an RSA one.  The key type is
        detected first and the known types are tried as a fallback, so a
        passphrase-protected or unreadable file still ends in a message that
        names the problem.
        """
        path = self._info.ssh_key_file
        try:
            return paramiko.PKey.from_private_key_file(path)
        except Exception:
            pass
        for key_cls in (
            getattr(paramiko, "Ed25519Key", None),
            getattr(paramiko, "ECDSAKey", None),
            getattr(paramiko, "RSAKey", None),
        ):
            if key_cls is None:
                continue
            try:
                return key_cls.from_private_key_file(path)
            except Exception:
                continue
        raise SSHTunnelError(
            f"ssh private key '{path}' could not be loaded "
            "(unsupported key type, unreadable file or missing passphrase)"
        )

    def _describe(self, exc: BaseException) -> SSHTunnelError:
        """Turn a raw failure into a typed error with a distinguishable reason.

        The password is never part of the message; paramiko's own exceptions
        do not carry it either.
        """
        host = f"{self._info.ssh_host}:{self._info.ssh_port or 22}"
        user = self._info.ssh_user
        if isinstance(exc, SSHTunnelError):
            # Already typed and already specific (a key that cannot be
            # loaded, for instance); keep its own wording.
            return exc
        paramiko = self._require_paramiko()
        reason = "tunnel setup failed"
        if paramiko is not None:
            ssh_error = getattr(paramiko, "SSHException", ())
            # paramiko reports "every port refused" as an SSHException, but it
            # is a network problem, not a handshake problem.
            no_connections = getattr(
                getattr(paramiko, "ssh_exception", None), "NoValidConnectionsError", ()
            )
            if isinstance(exc, getattr(paramiko, "AuthenticationException", ())):
                reason = "authentication failed"
            elif isinstance(exc, getattr(paramiko, "PasswordRequiredException", ())):
                reason = "the private key needs a passphrase"
            elif isinstance(exc, getattr(paramiko, "BadHostKeyException", ())):
                reason = "the host key was rejected"
            elif isinstance(
                exc,
                (socket.timeout, TimeoutError, ConnectionError, OSError, no_connections),
            ):
                reason = "the ssh host could not be reached"
            elif isinstance(exc, ssh_error):
                reason = "the ssh handshake failed"
        return SSHTunnelError(f"ssh {reason} for {user}@{host}: {exc}", from_exc=exc)

    def _handle_client(self, client_sock: socket.socket) -> None:
        """Forward a single client connection through SSH to the target."""
        try:
            remote_host = self._info.host
            remote_port = self._info.port
            channel = self._transport.open_channel(
                "direct-tcpip",
                (remote_host, remote_port),
                ("127.0.0.1", 0),
            )
            if channel is None:
                client_sock.close()
                return

            # Bidirectional forwarding
            def _forward(src, dst):
                try:
                    while True:
                        data = src.recv(4096)
                        if not data:
                            break
                        dst.send(data)
                except Exception:
                    pass
                finally:
                    try:
                        src.close()
                    except Exception:
                        pass
                    try:
                        dst.close()
                    except Exception:
                        pass

            t1 = threading.Thread(target=_forward, args=(client_sock, channel), daemon=True)
            t2 = threading.Thread(target=_forward, args=(channel, client_sock), daemon=True)
            t1.start()
            t2.start()
            t1.join()
            t2.join()
        except Exception:
            try:
                client_sock.close()
            except Exception:
                pass

    def close(self) -> None:
        self._running = False
        if self._server_sock:
            try:
                self._server_sock.close()
            except Exception:
                pass
            self._server_sock = None
        if self._transport:
            try:
                self._transport.close()
            except Exception:
                pass
            self._transport = None
        if self._client:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None

    def is_active(self) -> bool:
        return self._transport is not None and self._transport.is_active()
