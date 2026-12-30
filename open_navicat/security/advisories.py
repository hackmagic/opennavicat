"""Version-based security advisories for supported database servers.

The rules are deliberately kept local and declarative, so a deployment can
audit them without making network calls to a vendor's CVE feed at runtime.
The list is a practical baseline rather than a complete vulnerability database:
findings are returned as ``warning`` / ``unknown`` only, never as a guarantee
that a server is free of vulnerabilities.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class AdvisoryRule:
    """One minimum-safe-version rule for a vendor release line."""

    engine: str
    product: str
    cve: str
    title: str
    affected: str
    fixed_version: str
    severity: str
    reference: str


RULES: tuple[AdvisoryRule, ...] = (
    AdvisoryRule(
        engine="mysql",
        product="MySQL",
        cve="CVE-2024-21096",
        title="mysqldump option injection via untrusted database names",
        affected="8.0.0 - 8.0.37",
        fixed_version="8.0.38",
        severity="medium",
        reference="https://nvd.nist.gov/vuln/detail/CVE-2024-21096",
    ),
    AdvisoryRule(
        engine="mysql",
        product="MySQL",
        cve="CVE-2024-21054",
        title="Server denial of service in MySQL",
        affected="8.4.0 - 8.4.3",
        fixed_version="8.4.4",
        severity="high",
        reference="https://nvd.nist.gov/vuln/detail/CVE-2024-21054",
    ),
    AdvisoryRule(
        engine="postgresql",
        product="PostgreSQL",
        cve="CVE-2024-0985",
        title="REFRESH MATERIALIZED VIEW CONCURRENTLY SQL injection",
        affected="12.0 - 12.17, 13.0 - 13.13, 14.0 - 14.10, "
        "15.0 - 15.5, 16.0 - 16.1",
        fixed_version="12.18 / 13.14 / 14.11 / 15.6 / 16.2",
        severity="high",
        reference="https://nvd.nist.gov/vuln/detail/CVE-2024-0985",
    ),
    AdvisoryRule(
        engine="postgresql",
        product="PostgreSQL",
        cve="CVE-2024-10979",
        title="Environment-variable parameter overwrite via untrusted input",
        affected="12.0 - 12.20, 13.0 - 13.16, 14.0 - 14.13, "
        "15.0 - 15.8, 16.0 - 16.4, 17.0 - 17.0",
        fixed_version="12.21 / 13.17 / 14.14 / 15.9 / 16.5 / 17.1",
        severity="high",
        reference="https://nvd.nist.gov/vuln/detail/CVE-2024-10979",
    ),
    AdvisoryRule(
        engine="postgresql",
        product="PostgreSQL",
        cve="CVE-2025-1094",
        title="SQL injection in quote_* functions with invalid encoding",
        affected="12.0 - 12.22, 13.0 - 13.18, 14.0 - 14.15, "
        "15.0 - 15.10, 16.0 - 16.6, 17.0 - 17.2",
        fixed_version="12.23 / 13.19 / 14.16 / 15.11 / 16.7 / 17.3",
        severity="high",
        reference="https://nvd.nist.gov/vuln/detail/CVE-2025-1094",
    ),
    AdvisoryRule(
        engine="postgresql",
        product="PostgreSQL",
        cve="CVE-2025-8714",
        title="pg_dump pg_dumpall SQL injection via untrusted database content",
        affected="17.0 - 17.5",
        fixed_version="17.6",
        severity="high",
        reference="https://nvd.nist.gov/vuln/detail/CVE-2025-8714",
    ),
    AdvisoryRule(
        engine="sqlite",
        product="SQLite",
        cve="CVE-2023-7104",
        title="Heap buffer overflow in sessions extension",
        affected="3.43.2 only",
        fixed_version="3.44.0",
        severity="high",
        reference="https://nvd.nist.gov/vuln/detail/CVE-2023-7104",
    ),
    AdvisoryRule(
        engine="sqlite",
        product="SQLite",
        cve="CVE-2025-3277",
        title="Potential memory corruption in SQLite",
        affected="3.49.0",
        fixed_version="3.49.1",
        severity="high",
        reference="https://nvd.nist.gov/vuln/detail/CVE-2025-3277",
    ),
    AdvisoryRule(
        engine="redis",
        product="Redis",
        cve="CVE-2024-31449",
        title="Lua bit library leads to remote code execution",
        affected="6.0.0 - 6.0.20, 6.2.0 - 6.2.16, 7.0.0 - 7.0.15, "
        "7.2.0 - 7.2.4, 7.4.0 - 7.4.1",
        fixed_version="6.0.21 / 6.2.17 / 7.0.16 / 7.2.5 / 7.4.2",
        severity="high",
        reference="https://nvd.nist.gov/vuln/detail/CVE-2024-31449",
    ),
    AdvisoryRule(
        engine="clickhouse",
        product="ClickHouse",
        cve="CVE-2024-23651",
        title="ClickHouse SQL injection in experimental features",
        affected="23.3 - 23.12 before 24.2",
        fixed_version="24.2",
        severity="medium",
        reference="https://nvd.nist.gov/vuln/detail/CVE-2024-23651",
    ),
)

_VERSION_RE = re.compile(r"(?P<major>\d+)(?:\.(?P<minor>\d+))?(?:\.(?P<patch>\d+))?")
_THRESHOLDS: dict[tuple[str, str, str], tuple[int, int, int]] = {
    ("mysql", "CVE-2024-21096", "8.0"): (8, 0, 38),
    ("mysql", "CVE-2024-21054", "8.4"): (8, 4, 4),
    ("postgresql", "CVE-2024-0985", "12"): (12, 18, 0),
    ("postgresql", "CVE-2024-0985", "13"): (13, 14, 0),
    ("postgresql", "CVE-2024-0985", "14"): (14, 11, 0),
    ("postgresql", "CVE-2024-0985", "15"): (15, 6, 0),
    ("postgresql", "CVE-2024-0985", "16"): (16, 2, 0),
    ("postgresql", "CVE-2024-10979", "12"): (12, 21, 0),
    ("postgresql", "CVE-2024-10979", "13"): (13, 17, 0),
    ("postgresql", "CVE-2024-10979", "14"): (14, 14, 0),
    ("postgresql", "CVE-2024-10979", "15"): (15, 9, 0),
    ("postgresql", "CVE-2024-10979", "16"): (16, 5, 0),
    ("postgresql", "CVE-2024-10979", "17"): (17, 1, 0),
    ("postgresql", "CVE-2025-1094", "12"): (12, 23, 0),
    ("postgresql", "CVE-2025-1094", "13"): (13, 19, 0),
    ("postgresql", "CVE-2025-1094", "14"): (14, 16, 0),
    ("postgresql", "CVE-2025-1094", "15"): (15, 11, 0),
    ("postgresql", "CVE-2025-1094", "16"): (16, 7, 0),
    ("postgresql", "CVE-2025-1094", "17"): (17, 3, 0),
    ("postgresql", "CVE-2025-8714", "17"): (17, 6, 0),
    ("sqlite", "CVE-2023-7104", "3"): (3, 44, 0),
    ("sqlite", "CVE-2025-3277", "3"): (3, 49, 1),
    ("redis", "CVE-2024-31449", "6.0"): (6, 0, 21),
    ("redis", "CVE-2024-31449", "6.2"): (6, 2, 17),
    ("redis", "CVE-2024-31449", "7.0"): (7, 0, 16),
    ("redis", "CVE-2024-31449", "7.2"): (7, 2, 5),
    ("redis", "CVE-2024-31449", "7.4"): (7, 4, 2),
    ("clickhouse", "CVE-2024-23651", "24"): (24, 2, 0),
}


@dataclass(frozen=True, order=True)
class _Version:
    major: int
    minor: int = 0
    patch: int = 0


def _parse_version(value: str) -> _Version | None:
    match = _VERSION_RE.search(value or "")
    if match is None:
        return None
    try:
        return _Version(
            int(match.group("major")),
            int(match.group("minor") or 0),
            int(match.group("patch") or 0),
        )
    except ValueError:
        return None


def _threshold(engine: str, cve: str, line: str) -> _Version | None:
    raw = _THRESHOLDS.get((engine, cve, line))
    if raw is None:
        return None
    return _Version(*raw)


def parse_server_version(engine: str, version_text: str) -> dict[str, str | None]:
    """Extract the numeric engine version and any vendor line from text."""
    text = (version_text or "").strip()
    parsed = _parse_version(text)
    numeric = f"{parsed.major}.{parsed.minor}.{parsed.patch}" if parsed else None
    lower = text.lower()
    product = {
        "mysql": "MariaDB" if "mariadb" in lower else "MySQL",
        "postgresql": "PostgreSQL",
        "sqlite": "SQLite",
        "redis": "Redis",
        "clickhouse": "ClickHouse",
    }.get(engine, engine)
    return {"product": product, "version": numeric, "raw": text}


def find_advisories(engine: str, version_text: str) -> list[dict[str, Any]]:
    """Return advisory findings for a server, based on its reported version."""
    engine = (engine or "").strip().lower()
    parsed = _parse_version(version_text)
    if parsed is None:
        return []
    # MariaDB reports its own, much higher version numbers; the MySQL rules
    # below are not valid for MariaDB and could falsely flag it.
    if engine == "mysql" and "mariadb" in (version_text or "").lower():
        return []
    findings: list[dict[str, Any]] = []
    # MySQL and Redis patch fixes are branched per minor release line
    # (8.0 vs 8.4, 7.2 vs 7.4); other engines use major-only lines here.
    if engine in ("mysql", "redis"):
        release_line = f"{parsed.major}.{parsed.minor}"
    else:
        release_line = str(parsed.major)
    for rule in RULES:
        if rule.engine != engine:
            continue
        threshold = _threshold(engine, rule.cve, release_line)
        if threshold is None:
            continue
        if parsed < threshold:
            findings.append(
                {
                    "cve": rule.cve,
                    "product": rule.product,
                    "title": rule.title,
                    "severity": rule.severity,
                    "affected": rule.affected,
                    "fixedVersion": rule.fixed_version,
                    "reference": rule.reference,
                    "status": "warning",
                }
            )
    return findings


def assess_server(engine: str, version_text: str) -> dict[str, Any]:
    """Summarize whether a reported server version has known advisories."""
    info = parse_server_version(engine, version_text)
    findings = find_advisories(engine, version_text)
    return {
        "engine": engine,
        "product": info["product"],
        "version": info["version"],
        "raw": info["raw"],
        "status": "warning" if findings else ("checked" if info["version"] else "unknown"),
        "findings": findings,
    }
