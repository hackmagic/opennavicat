"""MCP tools — the operations an AI client can call.

Split from the SDK on purpose: these functions take JSON-friendly arguments and
return JSON-friendly dicts, so they are unit-testable (and reusable by the CLI)
without an MCP client in the loop.  :mod:`open_navicat.mcp.server` is the only
place that knows the protocol exists.

Three rules every tool follows:

* the work happens on :data:`open_navicat.mcp.runner.service_runner`, because
  the services underneath drive one asyncio loop;
* anything that changes state goes through :mod:`open_navicat.mcp.safety` first,
  so no caller — human, CLI or LLM — reaches a write the tier did not allow;
* every response says which connection, engine and database it came from.  A
  model that cannot see where its rows came from cannot be audited afterwards.
"""

from __future__ import annotations

import dataclasses
import logging
import time
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Callable

from open_navicat.errors import (
    STAGE_RESOLVE,
    ApprovalError,
    ApprovalRequiredError,
    ConfigError,
    ConnectionClosedError,
    EngineNotSupportedError,
    NavicatError,
    PolicyDeniedError,
    SQLError,
    redact,
)
from open_navicat.mcp import safety
from open_navicat.mcp.contract import ToolContract, tool_contracts
from open_navicat.mcp.runner import service_runner
from open_navicat.models.query_result import QueryResult
from open_navicat.security import context as security
from open_navicat.security.approvals import Approval, sql_fingerprint

_log = logging.getLogger(__name__)

#: Rows handed back in one call.  The limiting factor is the model's context
#: window, not the database.
DEFAULT_ROW_LIMIT = 100
MAX_ROW_LIMIT = 1000

#: Wall-clock budget for one statement, seconds.
DEFAULT_TIMEOUT_S = 30.0

#: Engines whose "query" is a command line rather than SQL.
COMMAND_ENGINES = frozenset({"redis"})

#: Widest tier a client may use, set by whoever started the process (the CLI
#: takes it from ``--access``).  A model passing ``tier="full"`` does not earn
#: full access; it gets whatever the human running the server allowed.
max_tier: str = safety.TIER_FULL

#: Who the audit trail says initiated the call.  The CLI sets this to "cli" so
#: an approval decision and the execution it authorised can be told apart.
actor: str = "mcp"


def _submit(call: Callable[[], dict[str, Any]], timeout: float | None = None) -> dict[str, Any]:
    """Run ``call`` on the service thread and turn its outcome into a response.

    A tool call that raises is a protocol error the model cannot read, so every
    failure - including the structured ones the services raise - is converted
    back into the same envelope the tools return on success.
    """
    try:
        return service_runner.submit(call, timeout=timeout)
    except NavicatError as err:
        return failure(err)
    except Exception as exc:  # noqa: BLE001 - tool boundary
        _log.exception("MCP tool call failed")
        return failure(NavicatError.from_exception(exc))


# ---- envelopes -------------------------------------------------------------


def ok(**payload: Any) -> dict[str, Any]:
    """Success envelope every tool returns."""
    return {"ok": True, **payload}


def failure(error: BaseException, **payload: Any) -> dict[str, Any]:
    """Failure envelope carrying the stable error contract."""
    if not isinstance(error, NavicatError):
        error = NavicatError.from_exception(error)
    return {"ok": False, "error": error.to_dict(), **payload}


def _refused(decision: safety.Decision) -> dict[str, Any]:
    """A policy refusal, shaped so a model can re-ask instead of retrying blind."""
    return failure(
        decision.error or PolicyDeniedError("refused by the access policy"),
        policy=decision.to_dict(),
    )


def _audit(
    action: str,
    *,
    decision: str,
    connection_id: str = "",
    database: str = "",
    sql: str = "",
    policy_decision: safety.Decision | None = None,
    approval: Approval | None = None,
    result: QueryResult | None = None,
    error: BaseException | None = None,
    outcome: str = "ok",
    duration_ms: float | None = None,
    detail: str = "",
) -> None:
    """Append one audit event, never letting auditing break the operation.

    A local disk problem must not turn a completed statement into a failed tool
    call, but it must be visible: the warning goes to the server log, and the
    event is the only thing missing.
    """
    typed = error if isinstance(error, NavicatError) else None
    try:
        security.get_audit().record(
            action=action,
            decision=decision,
            actor=actor,
            connection_id=connection_id,
            engine=_engine_of(connection_id) if connection_id else "",
            database=database,
            sql=sql,
            risk=policy_decision.risk if policy_decision else "",
            tier=policy_decision.tier if policy_decision else "",
            approval_id=approval.id if approval else "",
            approver=approval.decided_by if approval else "",
            row_count=result.row_count if result is not None else None,
            affected_rows=result.affected_rows if result is not None else None,
            duration_ms=duration_ms,
            outcome=outcome,
            error_code=typed.code if typed else "",
            detail=typed.detail if typed else detail,
        )
    except Exception:  # noqa: BLE001 - auditing is best effort, not the operation
        _log.warning("could not append an audit event for %s", action, exc_info=True)


# ---- JSON coercion ---------------------------------------------------------


def _cell(value: Any) -> Any:
    """Coerce one database value into something JSON can carry.

    ``Decimal`` becomes a string rather than a float: a lossy amount column is
    worse than an inconvenient one.  Anything unrecognised goes through
    :func:`redact`, so an unexpected driver type cannot leak credentials in a
    ``repr``.
    """
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, timedelta):
        return str(value)
    if isinstance(value, (bytes, bytearray)):
        try:
            return bytes(value).decode("utf-8")
        except UnicodeDecodeError:
            return bytes(value).hex()
    if isinstance(value, dict):
        return {str(k): _cell(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_cell(v) for v in value]
    return redact(str(value))


def _table_of(rows: list[list[Any]], limit: int, mask: bool, columns: list[str]) -> dict[str, Any]:
    """Trim and optionally mask a result set.

    Masking is on by default because these rows leave the machine for a
    third-party model — the same reason :mod:`open_navicat.services.ai_service`
    masks before showing a model a result.
    """
    kept = rows[:limit]
    if mask and columns:
        from open_navicat.utils.data_masker import mask_row

        body = [[_cell(v) for v in mask_row(list(row), columns)] for row in kept]
    else:
        body = [[_cell(v) for v in row] for row in kept]
    payload: dict[str, Any] = {"rows": body}
    if len(rows) > limit:
        payload["truncated"] = True
        payload["note"] = f"{len(rows)} rows came back; only {limit} are shown"
    return payload


def _result_payload(result: QueryResult, limit: int, mask: bool = True) -> dict[str, Any]:
    """Turn a :class:`QueryResult` into a tool response.

    ``QueryResult`` reports failure as data rather than as an exception, so the
    failure branch is part of this function's normal path.
    """
    if not result.success:
        return failure(SQLError(redact(result.error_message or "the statement did not complete")))
    columns = [c.name for c in result.columns]
    payload = ok(
        columns=[
            {
                "name": c.name,
                "type": c.data_type,
                "nullable": c.nullable,
                "table": c.table_name,
            }
            for c in result.columns
        ],
        rowCount=result.row_count,
        affectedRows=result.affected_rows,
        executionTimeMs=round(result.execution_time_ms, 2),
        **_table_of(result.rows, limit, mask, columns),
    )
    if result.warnings:
        payload["warnings"] = [redact(w) for w in result.warnings]
    return payload


# ---- session resolution ----------------------------------------------------


def _manager() -> Any:
    from open_navicat.services.connection_manager import connection_manager

    return connection_manager


def _resolve_connection_id(connection_id: str = "") -> str:
    """Pick the session to work on.

    An empty ``connection_id`` means "the obvious one": if exactly one session
    is open, that is it.  With several open it is an error, because guessing
    which host an agent meant is how the wrong database gets queried.
    """
    manager = _manager()
    if connection_id:
        if manager.get_connector(connection_id) is not None:
            return connection_id
        open_ids = ", ".join(manager.active_ids) or "none"
        raise ConnectionClosedError(
            f"connection '{connection_id}' is not open; open sessions: {open_ids}",
            recoverable=True,
        )
    active = manager.active_ids
    if len(active) == 1:
        return active[0]
    if not active:
        raise ConnectionClosedError("no connection is open; call open_session first")
    raise ConnectionClosedError(
        f"{len(active)} connections are open ({', '.join(active)}); pass connection_id",
        recoverable=True,
    )


def _connector_of(connection_id: str) -> Any:
    return _manager().get_connector(connection_id)


def _engine_of(connection_id: str) -> str:
    connector = _connector_of(connection_id)
    if connector is None:
        return ""
    # ``info`` is the public accessor on BaseConnector; ``_info`` keeps
    # duck-typed connectors working.
    info = getattr(connector, "info", None) or getattr(connector, "_info", None)
    return getattr(connector, "engine", "") or getattr(info, "engine", "") or ""


def _default_database(connection_id: str) -> str:
    """The database a session is pointed at.

    The live connector answers this rather than the saved profile: a session
    opened from a DSN is deliberately not saved, and the caller still needs to
    know which database the rows came from.
    """
    connector = _connector_of(connection_id)
    info = None
    if connector is not None:
        info = getattr(connector, "info", None) or getattr(connector, "_info", None)
    if info is None:
        info = _manager().get_saved(connection_id)
    return getattr(info, "database", "") or ""


def _require_database(database: str, connection_id: str) -> str:
    resolved = (database or "").strip() or _default_database(connection_id)
    if not resolved:
        raise SQLError(
            f"no database selected for connection '{connection_id}'; pass database explicitly",
            stage=STAGE_RESOLVE,
            recoverable=True,
        )
    return resolved


def _context(connection_id: str, database: str, decision: safety.Decision) -> dict[str, Any]:
    """Where these rows came from, and under which policy they were fetched."""
    return {
        "connectionId": connection_id,
        "engine": _engine_of(connection_id),
        "database": database,
        "accessTier": decision.tier,
        "risk": decision.risk,
    }


#: Metadata reads never hit the gate, but their context block still names the
#: tier they ran under.
_READ_ONLY = safety.Decision(allowed=True, tier=safety.TIER_READ, risk=safety.RISK_READ)


# ---- session tools ----


def list_connections() -> dict[str, Any]:
    """List saved connection profiles and say which are currently open.

    Returns id, name, engine, host, port, database and user per profile, plus
    ``activeIds``.  Credentials are never included — a client that needs one
    calls :func:`open_session` with the id instead.
    """

    def call() -> dict[str, Any]:
        manager = _manager()
        policy = security.get_policy()
        active = list(manager.active_ids)
        profiles = [
            {
                "id": info.id,
                "name": info.name,
                "engine": info.engine,
                "host": info.host,
                "port": info.port,
                "database": info.database,
                "user": info.user,
                "active": info.id in active,
            }
            for info in manager.list_saved()
        ]
        return ok(connections=profiles, activeIds=active, defaultTier=policy.default_tier)

    return _submit(call)


def open_session(connection_id: str = "", dsn: str = "", name: str = "") -> dict[str, Any]:
    """Open a database session and return its id.

    Pass either ``connection_id`` (a saved profile from
    :func:`list_connections`) or ``dsn`` such as ``mysql://user:pass@host/db``.
    A DSN session is not saved, so a throwaway target cannot end up in the
    user's connection list.

    Args:
        connection_id: saved connection profile to open.
        dsn: connection string for a throwaway session (not saved).
        name: display name for a DSN session.
    """
    if not connection_id and not dsn:
        return failure(ConfigError("open_session needs connection_id or dsn", recoverable=True))

    def call() -> dict[str, Any]:
        manager = _manager()
        if connection_id:
            info = manager.get_saved(connection_id)
            if info is None:
                raise ConnectionClosedError(f"no saved connection '{connection_id}'")
        else:
            from open_navicat.drivers.dsn import dsn_to_connection

            info = dsn_to_connection(dsn, name=name)

        if manager.get_connector(info.id) is not None:
            return ok(connectionId=info.id, engine=info.engine, alreadyOpen=True)
        if not manager.connect(info, persist=False):
            raise manager.last_error or ConnectionClosedError(
                f"could not open '{info.name or info.id}'"
            )
        _audit(
            "open_session",
            decision="allowed",
            connection_id=info.id,
            database=info.database,
            outcome="ok",
        )
        return ok(
            connectionId=info.id,
            engine=info.engine,
            database=info.database,
            persisted=False,
        )

    return _submit(call)


def close_session(connection_id: str) -> dict[str, Any]:
    """Close a session previously opened.

    Args:
        connection_id: session id returned by :func:`open_session`.
    """

    def call() -> dict[str, Any]:
        database = _default_database(connection_id)
        _manager().disconnect(connection_id)
        _audit(
            "close_session",
            decision="allowed",
            connection_id=connection_id,
            database=database,
            outcome="ok",
        )
        return ok(connectionId=connection_id, closed=True)

    return _submit(call)


def session_status() -> dict[str, Any]:
    """Report open sessions, supported engines and policy defaults.

    Cheap, and worth calling first: it tells a client which database it is
    actually looking at before it runs anything.
    """

    def call() -> dict[str, Any]:
        from open_navicat.drivers.registry import DRIVER_REGISTRY, is_installed

        manager = _manager()
        policy = security.get_policy()
        sessions = [
            {
                "connectionId": cid,
                "engine": _engine_of(cid),
                "database": _default_database(cid),
            }
            for cid in manager.active_ids
        ]
        engines = [
            {
                "engine": key,
                "displayName": spec.display_name,
                "defaultPort": spec.default_port,
                "driverInstalled": is_installed(key),
                "optional": bool(spec.optional),
            }
            for key, spec in DRIVER_REGISTRY.items()
        ]
        return ok(
            sessions=sessions,
            engines=engines,
            accessTiers=list(safety.TIERS),
            defaultTier=policy.default_tier,
            # Asking for a wider tier than this is capped, not granted.
            maxTier=safety.clamp_tier(max_tier, policy.max_tier),
            policySource=policy.source,
            policy=policy.to_dict(),
            approvalRequiredFor=list(policy.require_approval),
            approvalTtlSeconds=policy.approval_ttl_s,
            pendingApprovals=security.get_approvals().pending_count(),
            rowLimit=policy.row_limit,
            maskResults=policy.mask_results,
        )

    return _submit(call)


# ---- metadata tools ----


def list_databases(connection_id: str = "") -> dict[str, Any]:
    """List databases (or schemas) available on a session.

    Args:
        connection_id: session to inspect; omit when exactly one is open.
    """

    def call() -> dict[str, Any]:
        from open_navicat.services.metadata_service import metadata_service

        cid = _resolve_connection_id(connection_id)
        databases = [
            {
                "name": db.name,
                "charset": db.charset,
                "collation": db.collation,
                "sizeBytes": db.size_bytes,
                "tableCount": db.table_count,
            }
            for db in metadata_service.list_databases(cid)
        ]
        return ok(
            databases=databases,
            context=_context(cid, "", _READ_ONLY),
        )

    return _submit(call)


def list_tables(database: str = "", connection_id: str = "") -> dict[str, Any]:
    """List tables and views in a database.

    Args:
        database: database (or schema) to list.
        connection_id: session to inspect; omit when exactly one is open.
    """

    def call() -> dict[str, Any]:
        from open_navicat.services.metadata_service import metadata_service

        cid = _resolve_connection_id(connection_id)
        db = _require_database(database, cid)
        policy = security.get_policy()
        return ok(
            tables=[
                name
                for name in metadata_service.list_tables(cid, db)
                if not policy.table_is_denied(db, name)
            ],
            views=[
                name
                for name in metadata_service.list_views(cid, db)
                if not policy.table_is_denied(db, name)
            ],
            routines=[
                {"name": name, "type": kind}
                for name, kind in metadata_service.list_routines(cid, db)
            ],
            context=_context(cid, db, _READ_ONLY),
        )

    return _submit(call)


def describe_table(table: str, database: str = "", connection_id: str = "") -> dict[str, Any]:
    """Describe one table: columns, keys, indexes and the DDL that created it.

    This is the metadata a model needs to write SQL against a schema it has not
    seen, so it comes back as text it can quote back to the user.

    Args:
        table: table to describe.
        database: database holding the table.
        connection_id: session to inspect; omit when exactly one is open.
    """

    def call() -> dict[str, Any]:
        from open_navicat.services.metadata_service import metadata_service

        cid = _resolve_connection_id(connection_id)
        db = _require_database(database, cid)
        try:
            security.get_policy().check_tables(db, (table,))
        except PolicyDeniedError as err:
            _audit(
                "describe_table",
                decision="denied",
                connection_id=cid,
                database=db,
                error=err,
                outcome="refused",
            )
            raise
        info = metadata_service.get_table_info(cid, db, table)

        if info is None:
            raise SQLError(
                f"table '{db}.{table}' does not exist", stage=STAGE_RESOLVE, recoverable=True
            )
        read = _READ_ONLY
        return ok(
            table=info.name,
            comment=info.comment,
            engine=info.engine,
            rowCount=info.row_count,
            columns=[
                {
                    "name": c.name,
                    "type": c.data_type,
                    "nullable": c.nullable,
                    "primaryKey": c.is_primary_key,
                    "unique": c.is_unique,
                    "autoIncrement": c.is_auto_increment,
                    "default": _cell(c.default),
                    "comment": c.comment,
                }
                for c in info.columns
            ],
            indexes=[
                {
                    "name": i.name,
                    "columns": list(i.columns),
                    "unique": i.is_unique,
                    "primary": i.is_primary,
                    "type": i.index_type,
                }
                for i in info.indexes
            ],
            foreignKeys=[
                {
                    "name": fk.name,
                    "column": fk.column,
                    "refTable": fk.ref_table,
                    "refColumn": fk.ref_column,
                    "onDelete": fk.on_delete,
                    "onUpdate": fk.on_update,
                }
                for fk in info.foreign_keys
            ],
            createSql=metadata_service.get_create_table_sql(cid, db, table),
            context=_context(cid, db, read),
        )

    return _submit(call)


# ---- execution tools ----


def _analyze(text: str, engine: str, as_command: bool) -> safety.Analysis:
    """Classify one request, following the engine's language.

    Redis speaks commands, not SQL, and routing ``GET key`` through the SQL
    splitter would fail closed on every read — so the classifier follows the
    engine, and ``execute_command`` forces it.
    """
    return (
        safety.analyze_command(text)
        if as_command or engine in COMMAND_ENGINES
        else safety.analyze(text)
    )


def _decision(
    analysis: safety.Analysis,
    tier: str,
    dry_run: bool,
    policy: Any,
) -> safety.Decision:
    """Apply the policy ceiling and the tier gate to a classified request.

    ``confirm=True`` is passed to :func:`safety.decide` on purpose: this layer
    only asks it "does the tier reach this risk?".  Whether the operation may
    actually run is decided afterwards, by an approval a human granted — never
    by a parameter the caller can set.
    """
    requested = safety.normalize_tier(tier, default=policy.default_tier)
    effective = policy.effective_tier(requested, max_tier)
    decision = safety.decide(analysis, tier=effective, dry_run=dry_run, confirm=True)
    reasons = list(decision.reasons)
    if effective != requested:
        reasons.append(
            f"the requested '{requested}' tier was capped at '{effective}' by the policy "
            "or the server operator"
        )
    if policy.approval_required(analysis.risk) and analysis.risk != safety.RISK_READ:
        reasons.append("this operation needs a human approval before it can run")
    return dataclasses.replace(decision, reasons=tuple(reasons))


def _execute(
    cid: str,
    text: str,
    decision: safety.Decision,
    limit: int,
    mask: bool,
    timeout: float,
    *,
    action: str,
    approval: Approval | None = None,
) -> dict[str, Any]:
    from open_navicat.services.query_engine import query_engine

    started = time.perf_counter()
    result = query_engine.execute(cid, text, timeout=timeout or None)
    elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
    payload = _result_payload(result, limit, mask)
    payload["context"] = _context(cid, _default_database(cid), decision)
    if decision.reasons:
        payload["policyReasons"] = list(decision.reasons)
    if approval is not None:
        payload["approval"] = {
            "id": approval.id,
            "approvedBy": approval.decided_by,
            "decision": approval.status,
        }
    _audit(
        action,
        decision="executed",
        connection_id=cid,
        database=_default_database(cid),
        sql=text,
        policy_decision=decision,
        approval=approval,
        result=result,
        error=None if result.success else SQLError(redact(result.error_message or "")),
        outcome="ok" if result.success else "error",
        duration_ms=elapsed_ms,
    )
    return payload


def _dry_run(cid: str, text: str, decision: safety.Decision, limit: int) -> dict[str, Any]:
    """Report what a write would change, without changing it.

    A row-scoped UPDATE/DELETE gets a real ``COUNT(*)`` under its own predicate,
    which is the same row set the write targets.  Anything else only gets the
    static analysis — returning an empty preview would read as "checked, no rows
    affected".
    """
    payload = ok(
        executed=False,
        dryRun=True,
        statement=redact(text)[:300],
        policyReasons=list(decision.reasons),
        context=_context(cid, _default_database(cid), decision),
    )
    if decision.preview_sql:
        from open_navicat.services.query_engine import query_engine

        result = query_engine.execute(cid, decision.preview_sql)
        preview = _result_payload(result, limit, mask=False)
        payload["preview"] = preview
        payload["note"] = (
            "rows matched by the write's own predicate; nothing was changed"
            if preview.get("ok")
            else "the preview query itself failed; the write was not attempted"
        )
    else:
        payload["note"] = "this statement has no static preview; request an approval to execute it"
    return payload


def _approval_required(
    pending: Approval,
    decision: safety.Decision,
    *,
    as_command: bool,
) -> dict[str, Any]:
    """The response an agent gets instead of running a write unapproved."""
    tool = "execute_command" if as_command else "execute_query"
    error = ApprovalRequiredError(
        f"this {decision.risk} operation needs a human approval: request "
        f"'{pending.id}' is pending and expires at {pending.to_dict().get('expiresAt')}. "
        f"A human must run 'opennavicat mcp approvals approve {pending.id}', then this "
        f"call may be repeated with approval_id='{pending.id}'",
        recoverable=True,
    )
    return failure(
        error,
        approval=pending.to_dict(),
        policy=decision.to_dict(),
        nextStep=(
            f"waiting for human approval; after it is granted, call {tool} again with the "
            "same statement and approval_id"
        ),
    )


def _run_gated(
    text: str,
    connection_id: str,
    tier: str,
    limit: int | None,
    timeout: float | None,
    dry_run: bool,
    approval_id: str,
    mask: bool | None,
    as_command: bool,
) -> dict[str, Any]:
    """Shared body of :func:`execute_query` and :func:`execute_command`."""
    action = "execute_command" if as_command else "execute_query"

    def call() -> dict[str, Any]:
        cid = _resolve_connection_id(connection_id)
        engine = _engine_of(cid)
        database = _default_database(cid)
        policy = security.get_policy()
        capped = max(1, min(int(limit or policy.row_limit), MAX_ROW_LIMIT))
        budget = float(timeout or policy.timeout_s)
        masked = policy.mask_results if mask is None else mask

        analysis = _analyze(text, engine, as_command)
        decision = _decision(analysis, tier, dry_run, policy)
        writing = analysis.risk != safety.RISK_READ and not dry_run

        try:
            policy.check_tables(database, analysis.tables)
            policy.check_database(database, writing=writing)
        except PolicyDeniedError as err:
            _audit(
                action,
                decision="denied",
                connection_id=cid,
                database=database,
                sql=text,
                policy_decision=decision,
                error=err,
                outcome="refused",
            )
            return failure(err, policy=decision.to_dict())

        if not decision.allowed:
            _audit(
                action,
                decision="denied",
                connection_id=cid,
                database=database,
                sql=text,
                policy_decision=decision,
                error=decision.error,
                outcome="refused",
            )
            return _refused(decision)

        if decision.dry_run:
            payload = _dry_run(cid, text, decision, capped)
            _audit(
                action,
                decision="dry-run",
                connection_id=cid,
                database=database,
                sql=text,
                policy_decision=decision,
                outcome="ok",
            )
            return payload

        approval: Approval | None = None
        fingerprint = sql_fingerprint(text)
        if policy.approval_required(analysis.risk):
            if not approval_id:
                pending = security.get_approvals().create(
                    connection_id=cid,
                    engine=engine,
                    database=database,
                    sql=text,
                    risk=analysis.risk,
                    tier=decision.tier,
                    reasons=decision.reasons,
                    requested_by=actor,
                    ttl_s=policy.approval_ttl_s,
                )
                _audit(
                    action,
                    decision="approval-required",
                    connection_id=cid,
                    database=database,
                    sql=text,
                    policy_decision=decision,
                    approval=pending,
                    outcome="refused",
                )
                return _approval_required(pending, decision, as_command=as_command)

            try:
                approval = security.get_approvals().consume(
                    approval_id, connection_id=cid, sql_hash=fingerprint
                )
            except ApprovalError as err:
                _audit(
                    action,
                    decision="denied",
                    connection_id=cid,
                    database=database,
                    sql=text,
                    policy_decision=decision,
                    error=err,
                    outcome="refused",
                )
                return failure(err, policy=decision.to_dict())

            _audit(
                action,
                decision="approved",
                connection_id=cid,
                database=database,
                sql=text,
                policy_decision=decision,
                approval=approval,
                outcome="ok",
            )

        return _execute(
            cid,
            text,
            decision,
            capped,
            masked,
            budget,
            action=action,
            approval=approval,
        )

    return _submit(call)


def execute_query(
    sql: str,
    connection_id: str = "",
    tier: str = "",
    limit: int | None = None,
    timeout: float | None = None,
    dry_run: bool = False,
    approval_id: str = "",
    mask: bool | None = None,
) -> dict[str, Any]:
    """Run one SQL statement against a session and return its rows.

    Args:
        sql: the statement — one per call, so the policy can rate it.
        connection_id: session from :func:`open_session`; omit when exactly one
            session is open.
        tier: ``read`` (the default), ``safe-write`` or ``full``; capped by the
            policy and by the operator who started this server.
        dry_run: change nothing; report or preview the effect instead.
        approval_id: id of a request a **human** approved with
            ``opennavicat mcp approvals approve``.
        limit: maximum rows returned, capped at 1000 (default: the policy's).
        timeout: statement timeout in seconds (default: the policy's).
        mask: blank columns that look like personal data (default: the policy's).

    There is no database argument: a statement runs in the database its session
    was opened against, so qualifying object names is how you reach another one.

    A dry run changes nothing and is allowed at every tier, so it is how to find
    out what a write would do.  A real write needs the tier to allow it **and** a
    human approval: the first call returns ``error.code = ONV-SEC-003`` with a
    pending request id, and the call runs only when it is repeated with that
    ``approval_id``.  There is deliberately no ``confirm`` flag — the model that
    wrote the statement cannot be the one that approves it.

    Refusals come back as data rather than exceptions, with the reason spelled
    out in ``error.detail`` so the model can re-ask instead of retrying the same
    call.
    """
    return _run_gated(
        sql,
        connection_id,
        tier,
        limit,
        timeout,
        dry_run,
        approval_id,
        mask,
        as_command=False,
    )


def execute_command(
    command: str,
    connection_id: str = "",
    tier: str = "",
    limit: int | None = None,
    timeout: float | None = None,
    dry_run: bool = False,
    approval_id: str = "",
) -> dict[str, Any]:
    """Run a key-value command such as ``GET user:1`` or ``INFO memory``.

    Same policy as :func:`execute_query`, but always rated as a command: only a
    known read command passes tier ``read``, so anything else needs an approval
    a human granted rather than running silently.

    Args:
        command: key-value command such as ``GET user:1``.
        connection_id: session to route the command to.
        tier: ``read``, ``safe-write`` or ``full``; capped like ``execute_query``.
        limit: maximum rows returned, capped at 1000.
        timeout: command timeout in seconds (default: the policy's).
        dry_run: report or preview the command without running it.
        approval_id: id of a request a human approved in the approval queue.
    """
    return _run_gated(
        command,
        connection_id,
        tier,
        limit,
        timeout,
        dry_run,
        approval_id,
        None,
        as_command=True,
    )


# ---- understanding tools ----
#
# These exist because an agent that cannot see the schema writes bad SQL, and
# an agent that cannot see a plan guesses at performance.  They are read-only,
# return bounded evidence (the statement that produced each row set), and obey
# the same denied-table rules as the execution tools.

#: How many tables a column/relationship scan may inspect.  A schema search is
#: a convenience, not a reason to walk a 10 000-table database.
_SCAN_TABLE_CAP = 200


def search_schema(
    query: str,
    database: str = "",
    connection_id: str = "",
    limit: int = 20,
) -> dict[str, Any]:
    """Find tables and columns whose name contains ``query``.

    Returns one entry per match with the table, the kind (``table`` or
    ``column``) and, for a column, its type and key flags.  Tables the policy
    denies are omitted before matching, so the result cannot reveal a name the
    caller is not allowed to read.

    Args:
        query: case-insensitive substring to look for in table/column names.
        database: database to search.
        connection_id: session to search; omit when exactly one is open.
        limit: maximum matches to return (1-100).
    """

    def call() -> dict[str, Any]:
        from open_navicat.services.metadata_service import metadata_service

        cid = _resolve_connection_id(connection_id)
        db = _require_database(database, cid)
        policy = security.get_policy()
        needle = (query or "").strip().lower()
        if not needle:
            raise ConfigError("search_schema needs a non-empty query", recoverable=True)
        capped = max(1, min(int(limit or 20), 100))

        tables = [
            name
            for name in metadata_service.list_tables(cid, db)
            if not policy.table_is_denied(db, name)
        ]
        matches: list[dict[str, Any]] = []
        for name in tables:
            if needle in name.lower():
                matches.append({"table": name, "kind": "table", "name": name})
                if len(matches) >= capped:
                    break

        scanned = 0
        if len(matches) < capped:
            for name in tables:
                if scanned >= _SCAN_TABLE_CAP or len(matches) >= capped:
                    break
                info = metadata_service.get_table_info(cid, db, name)
                scanned += 1
                if info is None:
                    continue
                for column in info.columns:
                    if needle in column.name.lower():
                        matches.append(
                            {
                                "table": name,
                                "kind": "column",
                                "name": column.name,
                                "type": column.data_type,
                                "nullable": column.nullable,
                                "primaryKey": column.is_primary_key,
                            }
                        )
                        if len(matches) >= capped:
                            break

        _audit(
            "search_schema",
            decision="allowed",
            connection_id=cid,
            database=db,
            outcome="ok",
        )
        return ok(
            query=query,
            matches=matches[:capped],
            scannedTables=scanned,
            truncated=len(matches) >= capped,
            context=_context(cid, db, _READ_ONLY),
        )

    return _submit(call)


def describe_relationships(
    table: str,
    database: str = "",
    connection_id: str = "",
) -> dict[str, Any]:
    """Show the foreign keys leaving and entering ``table``.

    Outgoing keys come from the table itself; incoming ones require looking at
    every other table's keys, which is why the scan is capped.  ``truncated``
    says the cap was reached, so a missing relationship is not read as "none
    exists".

    Args:
        table: table whose foreign keys to inspect.
        database: database holding the table.
        connection_id: session to inspect; omit when exactly one is open.
    """

    def call() -> dict[str, Any]:
        from open_navicat.services.metadata_service import metadata_service

        cid = _resolve_connection_id(connection_id)
        db = _require_database(database, cid)
        policy = security.get_policy()
        policy.check_tables(db, (table,))

        info = metadata_service.get_table_info(cid, db, table)
        if info is None:
            raise SQLError(
                f"table '{db}.{table}' does not exist", stage=STAGE_RESOLVE, recoverable=True
            )
        outgoing = [
            {
                "name": fk.name,
                "column": fk.column,
                "refTable": fk.ref_table,
                "refColumn": fk.ref_column,
                "onDelete": fk.on_delete,
                "onUpdate": fk.on_update,
            }
            for fk in info.foreign_keys
        ]

        target = table.rsplit(".", 1)[-1].lower()
        incoming: list[dict[str, Any]] = []
        tables = [
            name
            for name in metadata_service.list_tables(cid, db)
            if name != table and not policy.table_is_denied(db, name)
        ]
        scanned = 0
        for name in tables:
            if scanned >= _SCAN_TABLE_CAP:
                break
            other = metadata_service.get_table_info(cid, db, name)
            scanned += 1
            if other is None:
                continue
            for fk in other.foreign_keys:
                referenced = (fk.ref_table or "").rsplit(".", 1)[-1].lower()
                if referenced == target:
                    incoming.append(
                        {
                            "table": name,
                            "name": fk.name,
                            "column": fk.column,
                            "refColumn": fk.ref_column,
                            "onDelete": fk.on_delete,
                            "onUpdate": fk.on_update,
                        }
                    )

        _audit(
            "describe_relationships",
            decision="allowed",
            connection_id=cid,
            database=db,
            outcome="ok",
        )
        return ok(
            table=table,
            outgoing=outgoing,
            incoming=incoming,
            scannedTables=scanned,
            truncated=len(tables) > scanned,
            context=_context(cid, db, _READ_ONLY),
        )

    return _submit(call)


def _explain_statement(engine: str, sql: str, analyze: bool) -> str:
    """Build the engine's EXPLAIN form for an already-validated read."""
    statement = sql.strip().rstrip(";")
    if engine in ("mysql", "mariadb"):
        return f"EXPLAIN ANALYZE {statement}" if analyze else f"EXPLAIN {statement}"
    if engine == "postgresql":
        options = "ANALYZE, FORMAT JSON" if analyze else "FORMAT JSON"
        return f"EXPLAIN ({options}) {statement}"
    if engine == "sqlite":
        return f"EXPLAIN QUERY PLAN {statement}"
    if engine in ("duckdb", "clickhouse"):
        return f"EXPLAIN {statement}"
    raise EngineNotSupportedError(
        f"explain_query does not support engine '{engine}'; it works on mysql, "
        "postgresql, sqlite, duckdb and clickhouse",
        recoverable=True,
    )


def explain_query(
    sql: str,
    connection_id: str = "",
    analyze: bool = False,
) -> dict[str, Any]:
    """Return the database's execution plan for a read-only statement.

    Only a statement classified as ``read`` is accepted.  ``EXPLAIN ANALYZE``
    really executes the statement, so allowing a write here would be a way
    around the approval queue — the check happens before the engine sees it.

    Args:
        sql: read-only statement to explain.
        connection_id: session to run the plan on.
        analyze: execute the statement and report real timings.
    """

    def call() -> dict[str, Any]:
        from open_navicat.services.query_engine import query_engine

        cid = _resolve_connection_id(connection_id)
        engine = _engine_of(cid)
        db = _default_database(cid)
        policy = security.get_policy()
        analysis = safety.analyze(sql)
        if analysis.risk != safety.RISK_READ:
            raise PolicyDeniedError(
                f"explain_query only accepts read-only statements; this one is " f"{analysis.risk}",
                recoverable=True,
            )
        policy.check_tables(db, analysis.tables)

        statement = _explain_statement(engine, sql, analyze)
        started = time.perf_counter()
        result = query_engine.execute(cid, statement, timeout=policy.timeout_s or None)
        elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
        payload = _result_payload(result, 50, mask=False)
        payload["statement"] = redact(sql)[:300]
        payload["explainSql"] = statement
        payload["analyze"] = analyze
        payload["context"] = _context(cid, db, _READ_ONLY)
        _audit(
            "explain_query",
            decision="allowed",
            connection_id=cid,
            database=db,
            sql=sql,
            policy_decision=_READ_ONLY,
            result=result,
            outcome="ok" if result.success else "error",
            duration_ms=elapsed_ms,
        )
        return payload

    return _submit(call)


def _diagnostic_queries(engine: str) -> list[tuple[str, str]]:
    """Read-only statements that describe server health, per engine."""
    if engine in ("mysql", "mariadb"):
        return [
            ("processes", "SHOW FULL PROCESSLIST"),
            (
                "transactions",
                "SELECT trx_id, trx_state, trx_started, trx_mysql_thread_id, trx_query "
                "FROM information_schema.innodb_trx LIMIT 20",
            ),
            ("lock_waits", "SELECT * FROM performance_schema.data_lock_waits LIMIT 20"),
            ("version", "SELECT VERSION() AS version"),
        ]
    if engine == "postgresql":
        return [
            (
                "activity",
                "SELECT pid, usename, state, wait_event_type, wait_event, "
                "now() - query_start AS running_for, left(query, 500) AS query "
                "FROM pg_stat_activity WHERE state IS DISTINCT FROM 'idle' LIMIT 50",
            ),
            (
                "lock_waits",
                "SELECT pid, locktype, relation::regclass AS relation, mode, granted "
                "FROM pg_locks WHERE NOT granted LIMIT 50",
            ),
            ("version", "SHOW server_version"),
        ]
    if engine == "sqlite":
        return [
            ("databases", "PRAGMA database_list"),
            ("journal", "PRAGMA journal_mode"),
            ("version", "SELECT sqlite_version() AS version"),
        ]
    if engine == "redis":
        return [("info", "INFO")]
    if engine == "clickhouse":
        return [
            ("processes", "SELECT * FROM system.processes LIMIT 20"),
            ("version", "SELECT version()"),
        ]
    if engine == "duckdb":
        return [("version", "SELECT version()")]
    return []


def server_diagnostics(connection_id: str = "") -> dict[str, Any]:
    """Report what the server is doing right now: sessions, locks, version.

    Every section runs as its own read-only statement, and one failing section
    (a permission the account does not have, a view absent in this version)
    does not hide the others: the failure is reported next to its name.

    Args:
        connection_id: session to inspect; omit when exactly one is open.
    """

    def call() -> dict[str, Any]:
        from open_navicat.services.query_engine import query_engine

        cid = _resolve_connection_id(connection_id)
        engine = _engine_of(cid)
        db = _default_database(cid)
        policy = security.get_policy()
        queries = _diagnostic_queries(engine)
        if not queries:
            raise EngineNotSupportedError(
                f"server_diagnostics does not know engine '{engine}'",
                recoverable=True,
            )

        sections: list[dict[str, Any]] = []
        failed: list[str] = []
        for name, statement in queries:
            result = query_engine.execute(cid, statement, timeout=policy.timeout_s or None)
            payload = _result_payload(result, 50, mask=False)
            sections.append({"name": name, "sql": statement, **payload})
            if not payload.get("ok"):
                failed.append(name)

        version_text = _diagnostic_version(engine, sections)
        from open_navicat.security.advisories import assess_server

        advisories = assess_server(engine, version_text)

        _audit(
            "server_diagnostics",
            decision="allowed",
            connection_id=cid,
            database=db,
            outcome="ok" if not failed else "partial",
            detail=f"failed sections: {', '.join(failed)}" if failed else "",
        )
        return ok(
            sections=sections,
            failedSections=failed,
            advisories=advisories,
            context=_context(cid, db, _READ_ONLY),
        )

    return _submit(call)


def _diagnostic_version(engine: str, sections: list[dict[str, Any]]) -> str:
    """Pull the server version out of whichever diagnostic section returned it."""
    for section in sections:
        if section.get("name") != "version" or not section.get("ok"):
            continue
        rows = section.get("rows") or []
        if not rows:
            continue
        row = rows[0]
        if isinstance(row, dict):
            for value in row.values():
                if value is not None:
                    return str(value)
        elif isinstance(row, (list, tuple)) and row and row[0] is not None:
            return str(row[0])
    if engine == "redis":
        for section in sections:
            if section.get("name") != "info" or not section.get("ok"):
                continue
            for row in section.get("rows") or []:
                text = " ".join(str(cell) for cell in (row or []))
                if "redis_version:" in text:
                    return text.split("redis_version:", 1)[1].split()[0]
    return ""


def check_server_advisories(
    connection_id: str = "", version: str = "", engine: str = ""
) -> dict[str, Any]:
    """Check a database server version against bundled security advisories.

    With both ``engine`` and ``version`` the check is purely local and needs no
    open session.  Otherwise the version is read through read-only statements on
    the selected session.

    Args:
        connection_id: session to inspect; omit when exactly one is open.
        version: explicit server version text, e.g. ``"8.0.35"``.
        engine: engine for a local check, e.g. ``"mysql"``; omit to use the session's.
    """

    def call() -> dict[str, Any]:
        from open_navicat.security.advisories import assess_server
        from open_navicat.services.query_engine import query_engine

        resolved_version = version
        resolved_engine = (engine or "").strip().lower()
        if resolved_version and resolved_engine:
            return ok(
                advisories=assess_server(resolved_engine, resolved_version),
                context={
                    "connectionId": connection_id,
                    "engine": resolved_engine,
                    "database": "",
                    "accessTier": _READ_ONLY.tier,
                    "risk": _READ_ONLY.risk,
                },
            )

        cid = _resolve_connection_id(connection_id)
        resolved_engine = resolved_engine or _engine_of(cid)
        if not resolved_version:
            statements = {
                "mysql": "SELECT VERSION() AS version",
                "mariadb": "SELECT VERSION() AS version",
                "postgresql": "SHOW server_version",
                "sqlite": "SELECT sqlite_version() AS version",
                "clickhouse": "SELECT version()",
                "duckdb": "SELECT version()",
                "redis": "INFO",
            }
            statement = statements.get(resolved_engine)
            if not statement:
                raise EngineNotSupportedError(
                    f"server advisory check does not know engine '{resolved_engine}'",
                    recoverable=True,
                )
            result = query_engine.execute(
                cid, statement, timeout=security.get_policy().timeout_s or None
            )
            if not result.success:
                raise SQLError(
                    result.error_message or "could not read server version", recoverable=True
                )
            rows = result.rows or []
            raw = rows[0][0] if rows and isinstance(rows[0], (list, tuple)) else ""
            resolved_version = str(raw or "")
            if resolved_engine == "redis" and "redis_version:" in resolved_version:
                resolved_version = resolved_version.split("redis_version:", 1)[1].split()[0]

        return ok(
            advisories=assess_server(resolved_engine, resolved_version),
            context=_context(cid, "", _READ_ONLY),
        )

    return _submit(call)


def batch_templates(template: str = "") -> dict[str, Any]:
    """List guarded data-batch templates, optionally one by name.

    Templates describe the recipe shape for imports, updates, exports and
    account provisioning.  They never touch a database.

    Args:
        template: exact template name; omit to list every template.
    """
    from open_navicat.services import batch_service as batch_module

    templates = batch_module.TEMPLATES
    if template:
        item = templates.get(template)
        if item is None:
            raise NavicatError(
                f"unknown batch template '{template}'",
                code="ONV-BATCH-001",
                recoverable=True,
            )
        return ok(template=item.to_dict())
    return ok(templates=[item.to_dict() for item in templates.values()])


def batch_plan(
    recipe: str,
    params: dict[str, Any] | None = None,
    connection_id: str = "",
    database: str = "",
    preview: bool = True,
) -> dict[str, Any]:
    """Validate a data-batch recipe and save a reviewable plan.

    Planning only reads source files and generates SQL; it never executes
    writes.  Review the returned preview and checksum before requesting
    approval.

    Args:
        recipe: JSON/YAML recipe string (or a path to a recipe file).
        params: optional ``{{name}}`` substitution values.
        connection_id: target session; omit when exactly one is open.
        database: override the target database for this plan.
        preview: include the generated SQL preview in the response.
    """

    def call() -> dict[str, Any]:
        from open_navicat.services import batch_service as batch_module

        service = batch_module.batch_service
        plan = service.plan(
            recipe,
            params=params or {},
            connection_id=connection_id,
            database=database,
            actor=actor,
        )
        payload = _cell(plan.to_dict())
        if not preview:
            payload.pop("preview", None)
        return ok(plan=payload)

    return _submit(call)


def batch_preview(plan_id: str, limit: int = 10) -> dict[str, Any]:
    """Regenerate the SQL preview for a saved batch plan.

    Args:
        plan_id: plan identifier returned by batch_plan.
        limit: maximum preview rows (1-50).
    """

    def call() -> dict[str, Any]:
        from open_navicat.services import batch_service as batch_module

        result = batch_module.batch_service.preview(plan_id, limit=limit)
        return ok(**_cell(result))

    return _submit(call)


def batch_apply(
    plan_id: str,
    approval_id: str = "",
    wait: bool = True,
) -> dict[str, Any]:
    """Apply a planned data batch after human approval.

    A plan that requires approval returns the pending approval request instead
    of executing.  A human approves it in the CLI, then the same call is
    repeated with ``approval_id``.

    Args:
        plan_id: plan identifier returned by batch_plan.
        approval_id: human-approved request id bound to this plan and checksum.
        wait: wait for completion before returning (default true).
    """

    def call() -> dict[str, Any]:
        from open_navicat.services import batch_service as batch_module

        service = batch_module.batch_service
        summary = service.show(plan_id)
        if not approval_id and summary.get("requiresApproval", True):
            pending = service.request_approval(plan_id, actor=actor)
            _audit(
                "batch_apply",
                decision="approval-required",
                connection_id=str(summary.get("connectionId") or ""),
                database=str(summary.get("database") or ""),
                outcome="pending",
                detail=f"batch plan {plan_id}",
            )
            error = ApprovalError(
                f"batch plan '{plan_id}' needs human approval: pending request "
                f"'{pending.id}'. A human must approve it, then repeat batch_apply "
                f"with approval_id='{pending.id}'",
                recoverable=True,
            )
            return failure(
                error,
                approval=pending.to_dict(),
                plan=summary,
                nextStep=(
                    f"ask a human to run 'opennavicat mcp approvals approve {pending.id}', "
                    f"then call batch_apply again with approval_id='{pending.id}'"
                ),
            )
        try:
            # Never block the service thread here: the batch worker submits its
            # SQL back to that same thread.  Start asynchronously and join the
            # worker from the caller's thread below when wait=True.
            plan = service.start_apply(
                plan_id,
                actor=actor,
                approval_id=approval_id,
                approver=actor,
                wait=False,
            )
        except ApprovalError as err:
            return failure(err, plan=service.show(plan_id))
        return ok(plan=_cell(plan.to_dict()))

    out = _submit(call)
    if not out.get("ok") or not wait:
        return out
    from open_navicat.services import batch_service as batch_module

    service = batch_module.batch_service
    job = service._jobs.get(plan_id)
    if job is not None:
        job.join()
    return ok(plan=_cell(service.store.require(plan_id).to_dict()))


def batch_status(plan_id: str) -> dict[str, Any]:
    """Report a batch plan's state, progress, result and per-row errors.

    Args:
        plan_id: plan identifier returned by batch_plan.
    """

    def call() -> dict[str, Any]:
        from open_navicat.services import batch_service as batch_module

        return ok(**_cell(batch_module.batch_service.status(plan_id)))

    return _submit(call)


def batch_cancel(plan_id: str) -> dict[str, Any]:
    """Request cancellation of a planned or running batch plan.

    Args:
        plan_id: plan identifier returned by batch_plan.
    """

    def call() -> dict[str, Any]:
        from open_navicat.services import batch_service as batch_module

        return ok(**_cell(batch_module.batch_service.cancel(plan_id)))

    return _submit(call)


#: Tools the MCP server exposes, in documentation order.
TOOLS: tuple[Callable[..., dict[str, Any]], ...] = (
    list_connections,
    open_session,
    close_session,
    session_status,
    list_databases,
    list_tables,
    describe_table,
    search_schema,
    describe_relationships,
    explain_query,
    server_diagnostics,
    check_server_advisories,
    execute_query,
    execute_command,
    batch_templates,
    batch_plan,
    batch_preview,
    batch_apply,
    batch_status,
    batch_cancel,
)

#: The public contract of each tool: name, description, JSON Schema derived
#: from the signature and docstring.  Documentation generators and drift
#: checks read this instead of duplicating the signatures by hand.
CONTRACTS: tuple[ToolContract, ...] = tuple(tool_contracts(TOOLS))

__all__ = [
    "COMMAND_ENGINES",
    "CONTRACTS",
    "DEFAULT_ROW_LIMIT",
    "DEFAULT_TIMEOUT_S",
    "MAX_ROW_LIMIT",
    "TOOLS",
    "batch_apply",
    "batch_cancel",
    "batch_plan",
    "batch_preview",
    "batch_status",
    "batch_templates",
    "check_server_advisories",
    "close_session",
    "describe_relationships",
    "describe_table",
    "execute_command",
    "execute_query",
    "explain_query",
    "failure",
    "list_connections",
    "list_databases",
    "list_tables",
    "ok",
    "open_session",
    "search_schema",
    "server_diagnostics",
    "session_status",
]
