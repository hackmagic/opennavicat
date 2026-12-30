"""Data model for a database connection."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field


@dataclass
class ConnectionInfo:
    """Represents a single database connection configuration."""

    # ---- identity ----
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    name: str = ""
    color: str = "#4A90D9"
    engine: str = "mysql"

    # ---- target ----
    host: str = "127.0.0.1"
    port: int = 3306
    user: str = "root"
    password: str = ""
    database: str = ""
    charset: str = "utf8mb4"

    # ---- SSH tunnel ----
    use_ssh: bool = False
    ssh_host: str = ""
    ssh_port: int = 22
    ssh_user: str = ""
    ssh_password: str = ""
    ssh_key_file: str = ""

    # ---- SSL ----
    use_ssl: bool = False
    #: ``require`` encrypts without verifying the certificate; ``verify-ca``
    #: validates the chain (explicit CA or system CAs); ``verify-full`` also
    #: validates the server hostname.  Empty means legacy auto-selection:
    #: CA configured -> verify-full, otherwise require (with a warning).
    ssl_mode: str = ""
    ssl_ca: str = ""
    ssl_cert: str = ""
    ssl_key: str = ""

    def effective_ssl_mode(self) -> str:
        """Return the TLS verification mode for this profile."""
        mode = (self.ssl_mode or "").strip().lower().replace("_", "-")
        if mode in {"require", "verify-ca", "verify-full"}:
            return mode
        return "verify-full" if self.ssl_ca else "require"

    @property
    def ssl_warning(self) -> str:
        """Return a warning when TLS is enabled without certificate verification."""
        if not self.use_ssl:
            return ""
        if self.effective_ssl_mode() == "require":
            return (
                "TLS is encrypted but the server certificate is not verified; "
                "configure a CA and use verify-full (or verify-ca) to prevent MITM attacks"
            )
        return ""

    # ---- connection pool ----
    pool_min: int = 1
    pool_max: int = 10
    connect_timeout: int = 10

    # ---- UI state ----
    is_favorite: bool = False
    group: str = ""

    @property
    def display_name(self) -> str:
        return self.name or f"{self.user}@{self.host}:{self.port}"

    @property
    def dsn(self) -> str:
        """Return a human-readable connection identifier."""
        return f"{self.engine}://{self.user}@{self.host}:{self.port}/{self.database or '(no db)'}"
