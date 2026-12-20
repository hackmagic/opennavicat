"""Reviewable, checksum-pinned database migrations.

A migration is a file, not a tool call.  ``plan`` writes the SQL plus a sidecar
that records what a reviewer was shown — the checksum, the per-statement risk
classification and the target — and ``apply`` refuses to run if the file no
longer hashes to what was reviewed.  That is the whole point: the thing a human
approved has to be the thing that runs.

Kept deliberately small.  It runs statements in order and stops at the first
failure; it does not promise atomicity, because DDL on MySQL and Oracle commits
implicitly and pretending otherwise would be a lie a reviewer relies on.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from open_navicat.errors import (
    ConfigError,
    NavicatError,
    PolicyDeniedError,
    SQLError,
)
from open_navicat.mcp import safety
from open_navicat.security import context as security
from open_navicat.security import policy as policy_module

MIGRATION_DIRNAME = "migrations"
STATUS_PLANNED = "planned"
STATUS_APPLIED = "applied"
STATUS_ROLLED_BACK = "rolled-back"

#: Characters allowed in a slug; anything else collapses to a dash.
_SLUG = re.compile(r"[^a-z0-9]+")
#: A sqlite-style ``.sql`` file is fine; the id has to be filesystem-safe.
_MAX_NAME = 48


def checksum(sql: str) -> str:
    """Hash the statement text the way the review screen sees it.

    Line endings and trailing spaces are normalised so a checkout on Windows and
    one on Linux hash the same file — a migration that fails review because Git
    rewrote CRLF would train people to bypass the check.
    """
    normalised = "\n".join(line.rstrip() for line in sql.replace("\r\n", "\n").split("\n"))
    return hashlib.sha256(normalised.strip().encode("utf-8")).hexdigest()


def _slugify(name: str) -> str:
    slug = _SLUG.sub("-", (name or "").strip().lower()).strip("-")
    return (slug or "migration")[:_MAX_NAME]


def _migration_id(name: str, *, now: float | None = None) -> str:
    stamp = datetime.fromtimestamp(now or time.time(), tz=timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{_slugify(name)}"


@dataclass(frozen=True)
class PlannedChange:
    """One statement, classified the same way the MCP tools classify it."""

    sql: str
    verb: str
    risk: str
    table: str
    reasons: tuple[str, ...] = ()

    @property
    def is_destructive(self) -> bool:
        return self.risk == safety.RISK_HIGH

    def to_dict(self) -> dict[str, Any]:
        return {
            "sql": self.sql,
            "verb": self.verb,
            "risk": self.risk,
            "table": self.table,
            "reasons": list(self.reasons),
            "destructive": self.is_destructive,
        }


@dataclass(frozen=True)
class Migration:
    """A planned change set plus everything a reviewer was shown."""

    id: str
    name: str
    statements: tuple[PlannedChange, ...]
    sql: str
    checksum: str
    engine: str = ""
    connection_id: str = ""
    database: str = ""
    notes: str = ""
    created_at: float = 0.0
    created_by: str = ""
    status: str = STATUS_PLANNED
    applied_at: float | None = None
    applied_by: str = ""
    rolled_back_at: float | None = None
    history: tuple[dict[str, Any], ...] = field(default_factory=tuple)

    @property
    def risk(self) -> str:
        return max(
            (s.risk for s in self.statements),
            key=lambda r: safety.RISK_ORDER[r],
            default=safety.RISK_READ,
        )

    @property
    def destructive_count(self) -> int:
        return sum(1 for s in self.statements if s.is_destructive)

    @property
    def tables(self) -> tuple[str, ...]:
        seen: list[str] = []
        for statement in self.statements:
            if statement.table and statement.table not in seen:
                seen.append(statement.table)
        return tuple(seen)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "status": self.status,
            "risk": self.risk,
            "checksum": self.checksum,
            "statementCount": len(self.statements),
            "destructiveCount": self.destructive_count,
            "tables": list(self.tables),
            "engine": self.engine,
            "connectionId": self.connection_id,
            "database": self.database,
            "notes": self.notes,
            "createdAt": self.created_at,
            "createdBy": self.created_by,
            "appliedAt": self.applied_at,
            "appliedBy": self.applied_by,
            "rolledBackAt": self.rolled_back_at,
            "history": [dict(entry) for entry in self.history],
            "statements": [s.to_dict() for s in self.statements],
        }

    def summary_line(self) -> str:
        total = len(self.statements)
        if not total:
            return "no statements"
        if self.destructive_count:
            return f"{total} statement(s), {self.destructive_count} destructive"
        return f"{total} statement(s)"


def classify(sql: str) -> tuple[PlannedChange, ...]:
    """Split and classify a script, reusing the MCP classifier verbatim."""
    analysis = safety.analyze(sql)
    return tuple(
        PlannedChange(
            sql=statement.sql.strip(),
            verb=statement.verb,
            risk=statement.risk,
            table=statement.table,
            reasons=statement.reasons,
        )
        for statement in analysis.statements
        if statement.sql.strip()
    )


class MigrationStore:
    """A directory of ``<id>.sql`` / ``<id>.json`` pairs."""

    def __init__(self, directory: Path | None = None) -> None:
        self.directory = (
            directory
            if directory is not None
            else policy_module.workspace_dir() / MIGRATION_DIRNAME
        )

    # ---- paths ---------------------------------------------------------

    def sql_path(self, migration_id: str) -> Path:
        return self.directory / f"{migration_id}.sql"

    def meta_path(self, migration_id: str) -> Path:
        return self.directory / f"{migration_id}.json"

    def down_path(self, migration_id: str) -> Path:
        return self.directory / f"{migration_id}.down.sql"

    # ---- writing -------------------------------------------------------

    def plan(
        self,
        sql: str,
        *,
        name: str = "",
        engine: str = "",
        connection_id: str = "",
        database: str = "",
        notes: str = "",
        created_by: str = "",
        down_sql: str = "",
        now: float | None = None,
    ) -> Migration:
        """Write a plan and its reviewable sidecar; refuses an empty script."""
        text = (sql or "").strip()
        if not text:
            raise ConfigError("a migration needs at least one statement", recoverable=True)
        statements = classify(text)
        if not statements:
            raise ConfigError(
                "the script contains no executable statement (only comments?)",
                recoverable=True,
            )

        stamp = now or time.time()
        migration_id = _migration_id(name or (statements[0].verb.lower() or "migration"), now=stamp)
        # Two plans in the same second with the same name must not overwrite
        # each other: the second gets a numeric suffix.
        suffix = 1
        while self.meta_path(migration_id).exists() or self.sql_path(migration_id).exists():
            suffix += 1
            migration_id = (
                f"{_migration_id(name or statements[0].verb.lower(), now=stamp)}-{suffix}"
            )

        digest = checksum(text)
        migration = Migration(
            id=migration_id,
            name=name or migration_id,
            statements=statements,
            sql=text + ("\n" if not text.endswith("\n") else ""),
            checksum=digest,
            engine=engine,
            connection_id=connection_id,
            database=database,
            notes=notes,
            created_at=stamp,
            created_by=created_by,
        )
        self.directory.mkdir(parents=True, exist_ok=True)
        self.sql_path(migration_id).write_text(migration.sql, encoding="utf-8")
        if down_sql.strip():
            self.down_path(migration_id).write_text(down_sql.strip() + "\n", encoding="utf-8")
        self._write_meta(migration)
        return migration

    def _write_meta(self, migration: Migration) -> None:
        payload = migration.to_dict()
        payload["sqlHashReviewed"] = migration.checksum
        payload["downScript"] = self.down_path(migration.id).is_file()
        self.meta_path(migration.id).write_text(
            json.dumps(payload, indent=2) + "\n", encoding="utf-8"
        )

    def _replace(self, migration: Migration, **changes: Any) -> Migration:
        updated = replace(migration, **changes)
        self._write_meta(updated)
        return updated

    # ---- reading -------------------------------------------------------

    def get(self, migration_id: str) -> Migration | None:
        meta = self.meta_path(migration_id)
        if not meta.is_file():
            return None
        try:
            payload = json.loads(meta.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as err:
            raise ConfigError(f"cannot read migration {migration_id}: {err}") from err
        sql_file = self.sql_path(migration_id)
        sql_text = sql_file.read_text(encoding="utf-8") if sql_file.is_file() else ""
        statements = classify(sql_text) if sql_text else ()
        return Migration(
            id=payload.get("id", migration_id),
            name=payload.get("name", migration_id),
            statements=statements,
            sql=sql_text,
            checksum=payload.get("checksum", ""),
            engine=payload.get("engine", ""),
            connection_id=payload.get("connectionId", ""),
            database=payload.get("database", ""),
            notes=payload.get("notes", ""),
            created_at=payload.get("createdAt", 0.0),
            created_by=payload.get("createdBy", ""),
            status=payload.get("status", STATUS_PLANNED),
            applied_at=payload.get("appliedAt"),
            applied_by=payload.get("appliedBy", ""),
            rolled_back_at=payload.get("rolledBackAt"),
            history=tuple(payload.get("history", ())),
        )

    def list(self, *, status: str | None = None, limit: int = 50) -> list[Migration]:
        if not self.directory.is_dir():
            return []
        found: list[Migration] = []
        for meta in sorted(self.directory.glob("*.json"), reverse=True):
            migration = self.get(meta.stem)
            if migration is None:
                continue
            if status and migration.status != status:
                continue
            found.append(migration)
            if len(found) >= limit:
                break
        return found

    def drift(self, migration: Migration) -> str:
        """Empty when the file still matches the review; the reason otherwise."""
        if not migration.sql.strip():
            return "the migration file is missing"
        actual = checksum(migration.sql)
        if actual != migration.checksum:
            return (
                "the SQL changed after it was planned, so what would run is not what was "
                f"reviewed (reviewed {migration.checksum[:12]}, now {actual[:12]}); "
                "plan the change again instead of editing an approved file"
            )
        return ""

    # ---- applying ------------------------------------------------------

    def apply(
        self,
        migration_id: str,
        *,
        actor: str = "",
        connection_id: str = "",
        dry_run: bool = False,
        policy: Any | None = None,
        executor: Any | None = None,
    ) -> dict[str, Any]:
        """Run a reviewed plan, refusing drift, policy violations and re-apply.

        ``executor`` exists for tests and for callers that already hold a
        connector; production passes nothing and the query engine is used.
        """
        migration = self.get(migration_id)
        if migration is None:
            raise ConfigError(f"unknown migration '{migration_id}'", recoverable=True)

        problem = self.drift(migration)
        if problem:
            raise ConfigError(problem, recoverable=True)
        if migration.status == STATUS_APPLIED:
            raise ConfigError(
                f"migration '{migration_id}' was already applied at "
                f"{_stamp(migration.applied_at)}; plan a new one instead of re-running it",
                recoverable=True,
            )

        rules = policy if policy is not None else security.get_policy()
        self._check_policy(migration, rules)

        target = connection_id or migration.connection_id
        if not target and not dry_run:
            raise ConfigError(
                "no connection: pass --conn or plan the migration against one",
                recoverable=True,
            )

        started = time.time()
        results: list[dict[str, Any]] = []
        failure: NavicatError | None = None
        executed = 0

        for index, change in enumerate(migration.statements, start=1):
            if dry_run:
                results.append(
                    {
                        "index": index,
                        "verb": change.verb,
                        "risk": change.risk,
                        "sql": change.sql,
                        "ok": True,
                        "skipped": True,
                    }
                )
                continue
            try:
                result = _run(target, change.sql, executor)
            except Exception as err:  # noqa: BLE001 - a driver failure is data here
                typed = err if isinstance(err, NavicatError) else SQLError(str(err))
                results.append(
                    {
                        "index": index,
                        "verb": change.verb,
                        "risk": change.risk,
                        "sql": change.sql,
                        "ok": False,
                        "error": typed.to_dict() if hasattr(typed, "to_dict") else str(typed),
                    }
                )
                failure = typed
                break
            executed += 1
            results.append(
                {
                    "index": index,
                    "verb": change.verb,
                    "risk": change.risk,
                    "sql": change.sql,
                    "ok": True,
                    "affectedRows": getattr(result, "affected_rows", None),
                    "durationMs": getattr(result, "duration_ms", None),
                }
            )
            if not result.success:
                # The statement ran and the engine rejected it: count it as a
                # failure, not as progress.
                executed -= 1
                failure = SQLError(
                    getattr(result, "error_message", "") or "the statement failed",
                    recoverable=True,
                )
                results[-1]["ok"] = False
                results[-1]["error"] = failure.detail
                break

        elapsed_ms = round((time.time() - started) * 1000, 2)
        outcome = "ok" if failure is None else "error"
        if not dry_run:
            history_entry = {
                "action": "apply",
                "at": started,
                "by": actor,
                "connectionId": target,
                "ok": failure is None,
                "executed": executed,
                "durationMs": elapsed_ms,
            }
            if failure is None:
                migration = self._replace(
                    migration,
                    status=STATUS_APPLIED,
                    applied_at=started,
                    applied_by=actor,
                    history=migration.history + (history_entry,),
                )
            else:
                # A partial apply is still history: the reviewer must be able to
                # see exactly how far it got before it stopped.
                migration = self._replace(migration, history=migration.history + (history_entry,))
        _record_audit(
            migration,
            action="migrate_apply",
            actor=actor,
            connection_id=target,
            outcome=outcome,
            detail="dry run" if dry_run else f"{executed}/{len(migration.statements)} ran",
            error=failure,
            duration_ms=elapsed_ms,
        )
        return {
            "ok": failure is None,
            "dryRun": dry_run,
            "migration": migration.to_dict(),
            "results": results,
            "executed": executed,
            "attempted": len(results),
            "error": failure.to_dict()
            if failure is not None and hasattr(failure, "to_dict")
            else None,
        }

    def rollback(
        self,
        migration_id: str,
        *,
        actor: str = "",
        connection_id: str = "",
        dry_run: bool = False,
        policy: Any | None = None,
        executor: Any | None = None,
    ) -> dict[str, Any]:
        """Run the ``.down.sql`` companion, if the plan has one."""
        migration = self.get(migration_id)
        if migration is None:
            raise ConfigError(f"unknown migration '{migration_id}'", recoverable=True)
        down = self.down_path(migration_id)
        if not down.is_file():
            raise ConfigError(
                f"migration '{migration_id}' has no down script; a rollback has to be "
                "written when the change is planned, not after it fails",
                recoverable=True,
            )
        script = down.read_text(encoding="utf-8").strip()
        if not script:
            raise ConfigError(f"{down} is empty", recoverable=True)

        rules = policy if policy is not None else security.get_policy()
        for change in classify(script):
            _check_change(change, migration.database, rules)

        target = connection_id or migration.connection_id
        if not target and not dry_run:
            raise ConfigError(
                "no connection: pass --conn or plan the migration against one",
                recoverable=True,
            )

        results: list[dict[str, Any]] = []
        failure: NavicatError | None = None
        for index, change in enumerate(classify(script), start=1):
            if dry_run:
                results.append({"index": index, "sql": change.sql, "ok": True, "skipped": True})
                continue
            try:
                result = _run(target, change.sql, executor)
            except Exception as err:  # noqa: BLE001 - driver failure is data here
                typed = err if isinstance(err, NavicatError) else SQLError(str(err))
                results.append(
                    {"index": index, "sql": change.sql, "ok": False, "error": str(typed)}
                )
                failure = typed
                break
            results.append({"index": index, "sql": change.sql, "ok": bool(result.success)})
            if not result.success:
                failure = SQLError(
                    getattr(result, "error_message", "") or "the rollback statement failed",
                    recoverable=True,
                )
                break

        if not dry_run and failure is None:
            migration = self._replace(
                migration,
                status=STATUS_ROLLED_BACK,
                rolled_back_at=time.time(),
                history=migration.history
                + (
                    {
                        "action": "rollback",
                        "at": time.time(),
                        "by": actor,
                        "connectionId": target,
                        "ok": True,
                    },
                ),
            )
        _record_audit(
            migration,
            action="migrate_rollback",
            actor=actor,
            connection_id=target,
            outcome="ok" if failure is None else "error",
            detail="dry run" if dry_run else "",
            error=failure,
        )
        return {
            "ok": failure is None,
            "dryRun": dry_run,
            "migration": migration.to_dict(),
            "results": results,
            "error": failure.to_dict()
            if failure is not None and hasattr(failure, "to_dict")
            else None,
        }

    # ---- policy --------------------------------------------------------

    def _check_policy(self, migration: Migration, rules: Any) -> None:
        """Apply the same policy the MCP server does, before anything runs."""
        for change in migration.statements:
            _check_change(change, migration.database, rules)


def _check_change(change: PlannedChange, database: str, rules: Any) -> None:
    rules.check_tables(database, (change.table,) if change.table else ())
    rules.check_database(database, writing=change.risk != safety.RISK_READ)
    # A tier is a ceiling on risk, not a risk itself: ``safe-write`` reaches
    # ``write`` and only ``full`` reaches ``high-risk``.
    ceiling = safety.TIER_CEILING[rules.max_tier]
    if safety.RISK_ORDER[change.risk] > safety.RISK_ORDER[ceiling]:
        raise PolicyDeniedError(
            f"the policy caps writes at '{rules.max_tier}', and this statement is "
            f"'{change.risk}'; widen maxTier deliberately or split the change",
            recoverable=True,
        )


def _run(target: str, sql: str, executor: Any | None) -> Any:
    if executor is not None:
        return executor(target, sql)
    from open_navicat.services.query_engine import query_engine

    return query_engine.execute(target, sql)


def _record_audit(
    migration: Migration,
    *,
    action: str,
    actor: str,
    connection_id: str,
    outcome: str,
    detail: str = "",
    error: BaseException | None = None,
    duration_ms: float | None = None,
) -> None:
    """One audit event per run, so ``audit list`` tells the same story."""
    try:
        security.get_audit().record(
            action=action,
            decision="executed",
            actor=actor,
            connection_id=connection_id,
            engine=migration.engine,
            database=migration.database,
            sql=migration.sql,
            risk=migration.risk,
            tier="",
            row_count=None,
            affected_rows=None,
            duration_ms=duration_ms,
            outcome=outcome,
            error_code=getattr(error, "code", "") if error is not None else "",
            detail=f"{migration.id}: {detail}" if detail else migration.id,
        )
    except Exception:  # noqa: BLE001 - auditing must not fail the run
        pass


def _stamp(ts: float | None) -> str:
    if not ts:
        return "unknown"
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def migrations(*, directory: Path | None = None) -> MigrationStore:
    """The store for the nearest workspace, or for ``directory`` if given."""
    return MigrationStore(directory)


__all__ = [
    "MIGRATION_DIRNAME",
    "Migration",
    "MigrationStore",
    "PlannedChange",
    "STATUS_APPLIED",
    "STATUS_PLANNED",
    "STATUS_ROLLED_BACK",
    "checksum",
    "classify",
    "migrations",
]
