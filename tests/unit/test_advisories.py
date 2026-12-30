"""Tests for the offline server-version advisory rules."""

from __future__ import annotations

from open_navicat.security.advisories import (
    assess_server,
    find_advisories,
    parse_server_version,
)


def _cves(engine: str, version: str) -> list[str]:
    return [finding["cve"] for finding in find_advisories(engine, version)]


class TestParseVersion:
    def test_extracts_numeric_version_from_vendor_text(self) -> None:
        info = parse_server_version("postgresql", "PostgreSQL 16.1 (Debian 16.1-1) on x86_64")
        assert info["product"] == "PostgreSQL"
        assert info["version"] == "16.1.0"

    def test_detects_mariadb_product(self) -> None:
        info = parse_server_version("mysql", "10.11.6-MariaDB")
        assert info["product"] == "MariaDB"

    def test_unknown_text_has_no_version(self) -> None:
        info = parse_server_version("mysql", "")
        assert info["version"] is None


class TestMySQL:
    def test_vulnerable_8_0_is_flagged(self) -> None:
        assert "CVE-2024-21096" in _cves("mysql", "8.0.37")

    def test_fixed_8_0_is_clean(self) -> None:
        assert _cves("mysql", "8.0.38") == []

    def test_mariadb_is_not_flagged_by_mysql_rules(self) -> None:
        assert _cves("mysql", "10.11.6-MariaDB") == []


class TestPostgreSQL:
    def test_vulnerable_16_is_flagged(self) -> None:
        found = _cves("postgresql", "PostgreSQL 16.1")
        assert "CVE-2024-0985" in found
        assert "CVE-2024-10979" in found

    def test_latest_17_line_is_clean(self) -> None:
        assert _cves("postgresql", "PostgreSQL 17.6") == []

    def test_17_5_is_flagged_for_pg_dump_issue(self) -> None:
        assert "CVE-2025-8714" in _cves("postgresql", "PostgreSQL 17.5")


class TestOtherEngines:
    def test_sqlite_and_redis_rules(self) -> None:
        assert "CVE-2025-3277" in _cves("sqlite", "3.49.0")
        assert _cves("sqlite", "3.49.1") == []
        assert "CVE-2024-31449" in _cves("redis", "7.4.1")
        assert _cves("redis", "7.4.2") == []


class TestAssessServer:
    def test_status_warning_checked_unknown(self) -> None:
        assert assess_server("mysql", "8.0.37")["status"] == "warning"
        assert assess_server("mysql", "8.0.38")["status"] == "checked"
        assert assess_server("mysql", "")["status"] == "unknown"

    def test_finding_carries_fix_metadata(self) -> None:
        findings = assess_server("mysql", "8.0.37")["findings"]
        assert findings
        assert findings[0]["fixedVersion"] == "8.0.38"
        assert findings[0]["reference"].startswith("https://")
