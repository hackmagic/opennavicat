"""Batch preparation and guarded execution for data operations.

The service turns a small, reviewable recipe (a JSON/YAML document) into an
immutable :class:`BatchPlan`: source rows are read once, mapped and validated,
the exact SQL is built with the engine's own quoting rules, and guard rails
(allow-listed tables, tenant binding, row caps, mandatory WHERE) are evaluated
before anything is written.  Applying a plan is a separate, approval-gated step
that can run in the background, records per-row errors, stores before-images
for updates/deletes, and writes one audit event when it finishes.

Supported engines are the SQL engines whose placeholders/upsert syntax the
project already speaks: MySQL, PostgreSQL, SQLite and DuckDB.  Everything else
is refused with a typed :class:`NavicatError` instead of a half-working mutation.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import logging
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator

from open_navicat.config import DATA_DIR
from open_navicat.dal.local_config import local_db
from open_navicat.errors import (
    ERR_BATCH_GUARD,
    ERR_BATCH_INVALID,
    ERR_BATCH_NOT_FOUND,
    ERR_BATCH_STATE,
    ApprovalError,
    NavicatError,
)
from open_navicat.formats import importers
from open_navicat.models.connection import ConnectionInfo
from open_navicat.security import context as security
from open_navicat.security.approvals import Approval, sql_fingerprint
from open_navicat.security.policy import RISK_HIGH, workspace_dir
from open_navicat.services.query_engine import query_engine
from open_navicat.sql.quoting import quote_identifier, quote_literal, quote_qualified

_log = logging.getLogger("opennavicat.batch")

try:  # PyYAML is optional in the base install; JSON always works.
    import yaml as _yaml  # type: ignore[import-untyped]
except ImportError:  # pragma: no cover - exercised only without the optional extra
    _yaml = None

ACTIONS = frozenset(
    {
        "insert",
        "insert_ignore",
        "upsert",
        "update",
        "delete",
        "insert_select",
        "procedure_call",
    }
)
SQL_ENGINES = frozenset({"mysql", "postgresql", "sqlite", "duckdb"})
TERMINAL_STATUSES = frozenset({"succeeded", "partial", "failed", "cancelled"})
STATUSES = frozenset(
    {"planned", "queued", "running", "succeeded", "partial", "failed", "cancelled"}
)
PREVIEW_ROWS = 10
MAX_RECORDED_ERRORS = 100
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")
_PLAN_ID = re.compile(r"^plan-[A-Za-z0-9_-]+$")
_PARAM = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")
_DEFAULT_ACTOR = "batch"


def _now() -> float:
    return time.time()


def _stamp(ts: float | None = None) -> str:
    return datetime.fromtimestamp(ts or _now()).isoformat(timespec="seconds")


def _invalid(detail: str) -> NavicatError:
    return NavicatError(detail, code=ERR_BATCH_INVALID, recoverable=True)


def _not_found(plan_id: str) -> NavicatError:
    return NavicatError(
        f"unknown batch plan '{plan_id}'", code=ERR_BATCH_NOT_FOUND, recoverable=True
    )


def _bad_state(plan_id: str, status: str, wanted: str) -> NavicatError:
    return NavicatError(
        f"batch plan '{plan_id}' is {status}; {wanted} needs it to be planned",
        code=ERR_BATCH_STATE,
        recoverable=True,
    )


def _guard(detail: str) -> NavicatError:
    return NavicatError(detail, code=ERR_BATCH_GUARD, recoverable=True)


def file_sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _json_dump(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _quote_table(table: str, engine: str, database: str) -> str:
    if engine in {"sqlite", "duckdb"}:
        # The connection's "database" is a file path, not a SQL qualifier.
        return quote_qualified(table, engine)
    return quote_qualified(table, engine, database or None)


def _check_table_name(table: str) -> str:
    name = (table or "").strip()
    if not name:
        raise _invalid("an operation needs a table name")
    parts = name.split(".")
    if len(parts) > 2 or not all(_IDENTIFIER.match(part) for part in parts):
        raise _invalid(f"invalid table name '{table}'")
    return name


def _sql_value(value: Any, engine: str) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, (dict, list, tuple)):
        value = json.dumps(value, ensure_ascii=False, default=str)
    return quote_literal(str(value), engine)


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


@dataclass
class BatchTemplate:
    """One canned recipe shape shown by ``batch templates``."""

    name: str
    title: str
    description: str
    risk: str
    example: dict[str, Any]
    fields: dict[str, Any]
    defaults: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "risk": self.risk,
            "example": self.example,
            "fields": self.fields,
            "defaults": self.defaults,
        }


#: Templates are starting points; every key can be overridden in the recipe so
#: a deployment with different table or column names is not blocked by ours.
TEMPLATES: dict[str, BatchTemplate] = {
    "data.import": BatchTemplate(
        name="data.import",
        title="Import rows from a file or inline list",
        description=(
            "Read CSV/TSV/JSON/JSONL/XLSX/Parquet, map columns, apply transforms and "
            "insert, upsert, update or delete rows in batches."
        ),
        risk="high",
        example={
            "template": "data.import",
            "table": "students",
            "source": "students.csv",
            "mode": "upsert",
            "keys": ["student_no"],
            "mapping": {"student_no": "学号", "name": "姓名"},
            "guards": {"max_affected_rows": 10000},
        },
        fields={
            "table": "target table",
            "source": "file path (or inline `rows`)",
            "mode": "insert | insert_ignore | upsert | update | delete",
            "keys": "row-identity columns for upsert/update/delete",
            "mapping": "target column -> source column",
            "transform": "target column -> {type, value}",
            "where": "static filter for update/delete",
            "guards": "allowed_tables, tenant_column, tenant_value, max_affected_rows, require_where",
        },
        defaults={"mode": "insert", "snapshot": True, "on_error": "skip"},
    ),
    "user.import": BatchTemplate(
        name="user.import",
        title="Import users with password hashing",
        description=(
            "Upsert users keyed by id/username; a password column is hashed unless "
            "`hash_password` is false.  Never prints password values."
        ),
        risk="high",
        example={
            "template": "user.import",
            "table": "users",
            "source": "users.csv",
            "keys": ["id"],
            "mapping": {"id": "编号", "username": "账号", "password": "密码"},
            "transform": {"role": {"type": "constant", "value": "student"}},
        },
        fields={"source": "user file", "keys": "id/username", "mapping": "column map"},
        defaults={
            "table": "users",
            "mode": "upsert",
            "keys": ["id"],
            "hash_password": True,
            "snapshot": True,
            "on_error": "skip",
        },
    ),
    "relation.bind_parent_student": BatchTemplate(
        name="relation.bind_parent_student",
        title="Bind parents to students",
        description="Upsert parent/student relations from a roster file with status active.",
        risk="high",
        example={
            "template": "relation.bind_parent_student",
            "table": "parent_student_relations",
            "source": "relations.csv",
            "keys": ["parent_id", "student_id"],
            "mapping": {"parent_id": "家长ID", "student_id": "学生ID"},
            "transform": {"status": {"type": "constant", "value": "active"}},
        },
        fields={"source": "roster file", "keys": "parent_id + student_id"},
        defaults={
            "table": "parent_student_relations",
            "mode": "upsert",
            "keys": ["parent_id", "student_id"],
            "transform": {"status": {"type": "constant", "value": "active"}},
            "snapshot": True,
            "on_error": "skip",
        },
    ),
    "notice.add_remove_students": BatchTemplate(
        name="notice.add_remove_students",
        title="Add and remove notice recipients",
        description=(
            "Two operations in one reviewed plan: insert_ignore `add` rows and delete "
            "`remove` rows from the notice-recipient table."
        ),
        risk="high",
        example={
            "template": "notice.add_remove_students",
            "table": "notice_recipients",
            "keys": ["notice_id", "student_id"],
            "add": [{"notice_id": 7, "student_id": 101}],
            "remove": [{"notice_id": 7, "student_id": 102}],
        },
        fields={"add": "rows/list/file", "remove": "rows/list/file", "keys": "identity columns"},
        defaults={"table": "notice_recipients", "keys": ["notice_id", "student_id"]},
    ),
    "agenda.add_remove_students": BatchTemplate(
        name="agenda.add_remove_students",
        title="Add and remove agenda participants",
        description="Same shape as notice recipients, for agenda participants.",
        risk="high",
        example={
            "template": "agenda.add_remove_students",
            "table": "agenda_participants",
            "keys": ["agenda_id", "student_id"],
            "add": [{"agenda_id": 3, "student_id": 101}],
            "remove": [{"agenda_id": 3, "student_id": 102}],
        },
        fields={"add": "rows/list/file", "remove": "rows/list/file", "keys": "identity columns"},
        defaults={"table": "agenda_participants", "keys": ["agenda_id", "student_id"]},
    ),
    "course_plan.update_lessons_sync": BatchTemplate(
        name="course_plan.update_lessons_sync",
        title="Synchronise course-plan lessons",
        description="Upsert lesson rows keyed by course_plan_id + lesson_no.",
        risk="high",
        example={
            "template": "course_plan.update_lessons_sync",
            "table": "course_plan_lessons",
            "source": "lessons.csv",
            "keys": ["course_plan_id", "lesson_no"],
        },
        fields={"source": "lesson rows", "keys": "course_plan_id + lesson_no"},
        defaults={
            "table": "course_plan_lessons",
            "mode": "upsert",
            "keys": ["course_plan_id", "lesson_no"],
            "snapshot": True,
        },
    ),
    "library.import_books": BatchTemplate(
        name="library.import_books",
        title="Import library books",
        description="Upsert books keyed by ISBN, with a column mapping.",
        risk="high",
        example={
            "template": "library.import_books",
            "table": "books",
            "source": "books.xlsx",
            "keys": ["isbn"],
            "mapping": {"isbn": "ISBN", "title": "书名", "author": "作者"},
        },
        fields={"source": "book catalogue", "keys": "isbn"},
        defaults={"table": "books", "mode": "upsert", "keys": ["isbn"], "snapshot": True},
    ),
    "library.cancel_stocks": BatchTemplate(
        name="library.cancel_stocks",
        title="Cancel book stock",
        description="Update book stock rows to a cancelled status by book_id.",
        risk="high",
        example={
            "template": "library.cancel_stocks",
            "table": "book_stock",
            "source": "cancel.csv",
            "keys": ["book_id"],
            "transform": {"status": {"type": "constant", "value": "cancelled"}},
        },
        fields={"source": "book ids", "keys": "book_id"},
        defaults={
            "table": "book_stock",
            "mode": "update",
            "keys": ["book_id"],
            "transform": {"status": {"type": "constant", "value": "cancelled"}},
            "snapshot": True,
        },
    ),
    "checklist.reconcile_payment": BatchTemplate(
        name="checklist.reconcile_payment",
        title="Reconcile checklist payments",
        description="Update checklist rows with payment status/receipt values keyed by id.",
        risk="high",
        example={
            "template": "checklist.reconcile_payment",
            "table": "checklist_items",
            "source": "payments.csv",
            "keys": ["id"],
            "mapping": {"id": "编号", "paid": "是否缴费"},
        },
        fields={"source": "payment rows", "keys": "id"},
        defaults={"table": "checklist_items", "mode": "update", "keys": ["id"], "snapshot": True},
    ),
}


# ---------------------------------------------------------------------------
# Recipe store and row preparation


@dataclass
class BatchPlan:
    """A reviewable, immutable-input unit of work."""

    id: str
    template: str
    recipe: dict[str, Any]
    params: dict[str, Any]
    connection_id: str
    engine: str
    database: str
    actor: str
    checksum: str
    status: str = "planned"
    created_at: float = field(default_factory=_now)
    updated_at: float = field(default_factory=_now)
    started_at: float | None = None
    finished_at: float | None = None
    prepared_ops: list[dict[str, Any]] = field(default_factory=list)
    preview: list[dict[str, Any]] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)
    requires_approval: bool = True
    approval_id: str = ""
    approver: str = ""
    result: dict[str, Any] = field(default_factory=dict)
    errors: list[dict[str, Any]] = field(default_factory=list)
    cancel_requested: bool = False
    progress: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "template": self.template,
            "recipe": self.recipe,
            "params": self.params,
            "connectionId": self.connection_id,
            "engine": self.engine,
            "database": self.database,
            "actor": self.actor,
            "checksum": self.checksum,
            "status": self.status,
            "createdAt": _stamp(self.created_at),
            "updatedAt": _stamp(self.updated_at),
            "startedAt": _stamp(self.started_at) if self.started_at else None,
            "finishedAt": _stamp(self.finished_at) if self.finished_at else None,
            "preparedOps": self.prepared_ops,
            "preview": self.preview,
            "stats": self.stats,
            "requiresApproval": self.requires_approval,
            "approvalId": self.approval_id,
            "approver": self.approver,
            "result": self.result,
            "errors": self.errors,
            "cancelRequested": self.cancel_requested,
            "progress": self.progress,
        }

    def to_summary(self) -> dict[str, Any]:
        payload = self.to_dict()
        payload.pop("preparedOps", None)
        payload.pop("recipe", None)
        payload.pop("preview", None)
        return payload

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "BatchPlan":
        return cls(
            id=str(payload.get("id", "")),
            template=str(payload.get("template", "")),
            recipe=dict(payload.get("recipe") or {}),
            params=dict(payload.get("params") or {}),
            connection_id=str(payload.get("connectionId", "")),
            engine=str(payload.get("engine", "")),
            database=str(payload.get("database", "")),
            actor=str(payload.get("actor", "")),
            checksum=str(payload.get("checksum", "")),
            status=str(payload.get("status", "planned")),
            created_at=float(payload.get("createdAtTs") or _now()),
            updated_at=float(payload.get("updatedAtTs") or _now()),
            prepared_ops=list(payload.get("preparedOps") or []),
            preview=list(payload.get("preview") or []),
            stats=dict(payload.get("stats") or {}),
            requires_approval=bool(payload.get("requiresApproval", True)),
            approval_id=str(payload.get("approvalId", "")),
            approver=str(payload.get("approver", "")),
            result=dict(payload.get("result") or {}),
            errors=list(payload.get("errors") or []),
            cancel_requested=bool(payload.get("cancelRequested", False)),
            progress=dict(payload.get("progress") or {}),
        )


class BatchStore:
    """Plans, before-image snapshots and logs under ``<workspace>/batch``."""

    def __init__(self, directory: Path | None = None) -> None:
        self._explicit_dir = Path(directory) if directory else None

    @property
    def directory(self) -> Path:
        return self._explicit_dir or workspace_dir() / "batch"

    @property
    def plans_dir(self) -> Path:
        return self.directory / "plans"

    @property
    def snapshots_dir(self) -> Path:
        return self.directory / "snapshots"

    def plan_path(self, plan_id: str) -> Path:
        if not _PLAN_ID.match(plan_id or ""):
            raise _not_found(plan_id)
        return self.plans_dir / f"{plan_id}.json"

    def save(self, plan: BatchPlan) -> BatchPlan:
        self.plans_dir.mkdir(parents=True, exist_ok=True)
        plan.updated_at = _now()
        payload = plan.to_dict()
        payload["createdAtTs"] = plan.created_at
        payload["updatedAtTs"] = plan.updated_at
        payload["startedAtTs"] = plan.started_at
        payload["finishedAtTs"] = plan.finished_at
        path = self.plan_path(plan.id)
        temp = path.with_suffix(".json.tmp")
        temp.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8"
        )
        os.replace(temp, path)
        return plan

    def load(self, plan_id: str) -> BatchPlan | None:
        path = self.plan_path(plan_id)
        if not path.is_file():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as err:
            raise _invalid(f"cannot read batch plan '{plan_id}': {err}") from err
        return BatchPlan.from_dict(payload)

    def require(self, plan_id: str) -> BatchPlan:
        plan = self.load(plan_id)
        if plan is None:
            raise _not_found(plan_id)
        return plan

    def list(self, limit: int = 50) -> list[BatchPlan]:
        if not self.plans_dir.is_dir():
            return []
        plans: list[BatchPlan] = []
        for path in sorted(
            self.plans_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True
        ):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
                plans.append(BatchPlan.from_dict(payload))
            except (OSError, json.JSONDecodeError):
                continue
            if len(plans) >= max(1, limit):
                break
        return plans

    def snapshot_path(self, plan_id: str, index: int) -> Path:
        folder = self.snapshots_dir / plan_id
        folder.mkdir(parents=True, exist_ok=True)
        return folder / f"op-{index}.json"


# ---------------------------------------------------------------------------
# Helpers for recipe normalization


def _substitute(params: Any, values: dict[str, Any]) -> Any:
    if isinstance(params, str):

        def replace(match: re.Match[str]) -> str:
            key = match.group(1)
            if key not in values:
                raise _invalid(f"recipe references missing param '{key}'")
            return str(values[key])

        return _PARAM.sub(replace, params)
    if isinstance(params, list):
        return [_substitute(item, values) for item in params]
    if isinstance(params, dict):
        return {str(key): _substitute(value, values) for key, value in params.items()}
    return params


def parse_recipe(recipe: str | dict[str, Any]) -> dict[str, Any]:
    """Accept an inline JSON/YAML string or a path to such a file."""
    if isinstance(recipe, dict):
        return dict(recipe)
    text = (recipe or "").strip()
    if not text:
        raise _invalid("a batch recipe is required")
    path = Path(text)
    if path.is_file():
        text = path.read_text(encoding="utf-8-sig")
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        if _yaml is None:
            raise _invalid(
                "recipe is not valid JSON and PyYAML is not installed; install 'pyyaml' or use JSON"
            ) from None
        try:
            payload = _yaml.safe_load(text)
        except Exception as err:  # noqa: BLE001 - parser details are data here
            raise _invalid(f"cannot parse batch recipe: {err}") from err
    if not isinstance(payload, dict):
        raise _invalid("a batch recipe must be a JSON/YAML object")
    return payload


def _normalize_mapping(mapping: Any) -> dict[str, str]:
    if not mapping:
        return {}
    if not isinstance(mapping, dict):
        raise _invalid("'mapping' must be an object of target -> source column")
    return {str(target): str(source) for target, source in mapping.items()}


def _normalize_transform(transform: Any) -> dict[str, dict[str, Any]]:
    if not transform:
        return {}
    if not isinstance(transform, dict):
        raise _invalid("'transform' must be an object of target -> transform")
    result: dict[str, dict[str, Any]] = {}
    for target, spec in transform.items():
        if isinstance(spec, str):
            spec = {"type": spec}
        if not isinstance(spec, dict) or not spec.get("type"):
            raise _invalid(f"transform for '{target}' needs a type")
        result[str(target)] = dict(spec)
    return result


def _map_row(raw: dict[str, Any], mapping: dict[str, str]) -> dict[str, Any]:
    if not mapping:
        return dict(raw)
    out: dict[str, Any] = {}
    for target, source in mapping.items():
        if source in raw:
            out[target] = raw[source]
        elif target in raw:
            out[target] = raw[target]
    return out


def _redact_recipe(value: Any) -> Any:
    """Copy a recipe/params tree, masking password-like values before saving."""
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if str(key).lower() in {"password", "pwd", "secret", "token", "密码"}:
                out[str(key)] = "***"
            else:
                out[str(key)] = _redact_recipe(item)
        return out
    if isinstance(value, list):
        return [_redact_recipe(item) for item in value]
    return value


def _password_hash(value: Any, spec: dict[str, Any]) -> str:
    algorithm = str(spec.get("algorithm", "sha256")).lower()
    salt = str(spec.get("salt", ""))
    text = f"{salt}{value}"
    if algorithm in {"sha256", "sha512"}:
        return hashlib.new(algorithm, text.encode("utf-8")).hexdigest()
    if algorithm in {"bcrypt", "argon2", "scrypt"}:
        if algorithm == "scrypt":
            return hashlib.scrypt(
                text.encode("utf-8"), salt=b"opennavicat", n=2**14, r=8, p=1
            ).hex()
        try:
            if algorithm == "bcrypt":
                import bcrypt

                return bcrypt.hashpw(text.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")
            import argon2
            from argon2 import PasswordHasher

            hasher = PasswordHasher()
            return hasher.hash(text)
        except ImportError as err:
            raise _invalid(
                f"password_hash algorithm '{algorithm}' needs an optional package"
            ) from err
        except Exception as err:  # noqa: BLE001
            raise _invalid(f"password_hash failed: {err}") from err
    raise _invalid(f"unsupported password hash algorithm '{algorithm}'")


def _apply_transforms(
    row: dict[str, Any],
    transforms: dict[str, dict[str, Any]],
    state: dict[str, Any],
) -> dict[str, Any]:
    out = dict(row)
    for target, spec in transforms.items():
        kind = str(spec.get("type", "")).lower()
        if kind == "constant":
            out[target] = spec.get("value")
        elif kind == "now":
            out[target] = datetime.now().isoformat(timespec="seconds")
        elif kind == "lookup":
            table = spec.get("map") or {}
            value = row.get(target)
            key = str(value) if value is not None else ""
            if key not in table:
                if spec.get("default") is not None:
                    out[target] = spec.get("default")
                elif spec.get("on_missing", "error") == "error":
                    raise _invalid(f"lookup transform for '{target}' has no entry for {value!r}")
                else:
                    out[target] = None
            else:
                out[target] = table[key]
        elif kind == "sequence":
            key = str(spec.get("name", target))
            current = state.get(key, spec.get("start", 1))
            out[target] = current
            state[key] = current + int(spec.get("step", 1))
        elif kind == "password_hash":
            value = out.get(target)
            if value is not None and str(value) != "":
                # Never keep the raw secret in the plan file.
                out[target] = {"__password_hash__": _password_hash(value, spec)}
        else:
            raise _invalid(f"unsupported transform type '{kind}'")
    return out


def _normalize_source_options(source: dict[str, Any]) -> dict[str, Any]:
    options: dict[str, Any] = {}
    aliases = {
        "encoding": "encoding",
        "delimiter": "delimiter",
        "has_header": "has_header",
        "sheet": "sheet",
        "columns": "columns",
        "batch_size": "batch_size",
    }
    for key, real in aliases.items():
        if key in source and source[key] is not None:
            options[real] = source[key]
    if "format" in source and source["format"]:
        options["format"] = str(source["format"])
    return options


def _source_rows(
    source: dict[str, Any],
) -> tuple[list[dict[str, Any]], int, list[str]]:
    """(rows, total, columns) for an inline or file source; file is read once."""
    if "rows" in source and source["rows"] is not None:
        rows = source["rows"]
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise _invalid("'rows' must be a list of objects")
        columns = sorted({str(key) for row in rows for key in row})
        return [dict(row) for row in rows], len(rows), columns

    path_text = source.get("path") or source.get("source") or source.get("file")
    if not path_text:
        raise _invalid("an operation needs 'source' (file path) or 'rows'")
    path = Path(str(path_text)).expanduser().resolve()
    if not path.is_file():
        raise _invalid(f"source file not found: {path}")
    opts_payload = _normalize_source_options(source)
    fmt = opts_payload.pop("format", None)
    batch_size = int(opts_payload.get("batch_size") or 1000)
    opts_payload["batch_size"] = batch_size
    try:
        options = importers.ReadOptions(**opts_payload)
        rows = []
        file_columns: list[str] = []
        for batch in importers.iter_batches(path, options, fmt):
            if not file_columns:
                file_columns = list(batch.columns)
            rows.extend(dict(item) for item in batch.as_dicts())
    except Exception as err:  # noqa: BLE001 - importer errors become recipe errors
        raise _invalid(f"cannot read source file '{path}': {err}") from err
    return rows, len(rows), file_columns


def _iter_op_rows(
    op: dict[str, Any],
) -> Iterator[tuple[int, dict[str, Any]]]:
    """Yield (row_number, transformed_row) for a prepared operation."""
    if op.get("inline_prepared") and op.get("inline_rows") is not None:
        for index, row in enumerate(op["inline_rows"], start=1):
            yield index, dict(row)
        return
    source = dict(op.get("source") or {})
    if isinstance(source.get("options"), dict):
        source = {**source["options"], **source}
    source.setdefault("source", op.get("source_path", ""))
    if op.get("inline_rows") is not None:
        source["rows"] = op["inline_rows"]
    rows, _total, _columns = _source_rows(source)
    mapping = _normalize_mapping(op.get("mapping"))
    transforms = _normalize_transform(op.get("transform"))
    state = dict(op.get("_sequence") or {})
    for index, raw in enumerate(rows, start=1):
        mapped = _map_row(raw, mapping)
        try:
            transformed = _apply_transforms(mapped, transforms, state)
        except NavicatError:
            raise
        yield index, transformed


def _load_mapped_rows(op: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Read and transform rows, collecting per-row errors instead of raising."""
    rows: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    try:
        for row_number, row in _iter_op_rows(op):
            rows.append(row)
    except NavicatError as err:
        errors.append({"row": 0, "error": err.detail or str(err), "code": err.code})
    except Exception as err:  # noqa: BLE001
        errors.append({"row": 0, "error": str(err), "code": ERR_BATCH_INVALID})
    return rows, errors


def _row_identity(op: dict[str, Any], row: dict[str, Any]) -> dict[str, Any]:
    keys = list(op.get("keys") or [])
    where = dict(op.get("where") or {})
    identity: dict[str, Any] = dict(where)
    for key in keys:
        if key not in row:
            raise _invalid(f"row is missing key column '{key}'")
        identity[key] = row[key]
    return identity


def _sql_for_row(op: dict[str, Any], row: dict[str, Any], engine: str, database: str) -> str:
    action = str(op["action"])
    table = _quote_table(op["table"], engine, database)
    keys = list(op.get("keys") or [])
    columns = [str(column) for column in row.keys()]
    values = [_sql_value(row[column], engine) for column in columns]

    if action in {"insert", "insert_ignore", "upsert"}:
        if not columns:
            raise _invalid("cannot insert an empty row")
        statement = f"INSERT INTO {table} ({', '.join(quote_identifier(c, engine) for c in columns)}) VALUES ({', '.join(values)})"
        if action == "insert_ignore":
            if engine == "mysql":
                return f"INSERT IGNORE INTO {table} ({', '.join(quote_identifier(c, engine) for c in columns)}) VALUES ({', '.join(values)})"
            if " ON " not in statement:
                return statement + " ON CONFLICT DO NOTHING"
        if action == "upsert":
            if not keys:
                raise _invalid("upsert requires 'keys'")
            for key in keys:
                if key not in row:
                    raise _invalid(f"upsert row is missing key column '{key}'")
            non_keys = [column for column in columns if column not in keys]
            if engine == "mysql":
                if non_keys:
                    updates = ", ".join(
                        f"{quote_identifier(c, engine)} = VALUES({quote_identifier(c, engine)})"
                        for c in non_keys
                    )
                    return statement + f" ON DUPLICATE KEY UPDATE {updates}"
                return f"INSERT IGNORE INTO {table} ({', '.join(quote_identifier(c, engine) for c in columns)}) VALUES ({', '.join(values)})"
            if engine in {"postgresql", "sqlite", "duckdb"}:
                conflict = ", ".join(quote_identifier(k, engine) for k in keys)
                if non_keys:
                    updates = ", ".join(
                        f"{quote_identifier(c, engine)} = excluded.{quote_identifier(c, engine)}"
                        for c in non_keys
                    )
                    return statement + f" ON CONFLICT ({conflict}) DO UPDATE SET {updates}"
                return statement + f" ON CONFLICT ({conflict}) DO NOTHING"
            raise _invalid(f"upsert is not supported for engine '{engine}'")
        return statement

    if action == "update":
        identity = _row_identity(op, row)
        if not identity:
            raise _invalid("update requires 'keys' or 'where'")
        identity_keys = set(identity)
        update_columns = [c for c in columns if c not in identity_keys]
        if not update_columns:
            raise _invalid("update has no columns to set outside the identity columns")
        sets = ", ".join(
            f"{quote_identifier(c, engine)} = {_sql_value(row[c], engine)}" for c in update_columns
        )
        clauses = " AND ".join(
            f"{quote_identifier(k, engine)} = {_sql_value(v, engine)}" for k, v in identity.items()
        )
        return f"UPDATE {table} SET {sets} WHERE {clauses}"

    if action == "delete":
        identity = _row_identity(op, row)
        if not identity:
            raise _invalid("delete requires 'keys' or 'where'")
        clauses = " AND ".join(
            f"{quote_identifier(k, engine)} = {_sql_value(v, engine)}" for k, v in identity.items()
        )
        return f"DELETE FROM {table} WHERE {clauses}"

    raise _invalid(f"unsupported action '{action}'")


def _check_guards(
    op: dict[str, Any],
    guards: dict[str, Any],
    action: str,
    table: str,
    row_count: int,
    *,
    engine: str,
    database: str,
) -> None:
    allowed = guards.get("allowed_tables") or guards.get("tables")
    if allowed:
        patterns = [str(item) for item in allowed] if isinstance(allowed, list) else [str(allowed)]
        if not any(fnmatch.fnmatchcase(table.lower(), pattern.lower()) for pattern in patterns):
            raise _guard(f"table '{table}' is not in allowed_tables")
    denied_actions = guards.get("deny_actions") or []
    if action in [str(item) for item in denied_actions]:
        raise _guard(f"action '{action}' is denied by the recipe guards")
    max_rows = guards.get("max_affected_rows")
    if max_rows is not None and row_count > int(max_rows):
        raise _guard(f"plan would affect {row_count} rows, above max_affected_rows={max_rows}")
    if engine not in SQL_ENGINES:
        raise _invalid(f"engine '{engine}' does not support batch writes")
    policy = security.get_policy()
    try:
        policy.check_tables(database, [table])
        policy.check_database(database, writing=True)
    except Exception as err:  # noqa: BLE001 - PolicyDeniedError and friends
        raise _guard(str(getattr(err, "detail", err))) from err


def _normalize_op(
    raw: dict[str, Any],
    *,
    defaults: dict[str, Any],
    engine: str,
    database: str,
    guards: dict[str, Any],
    template: str,
) -> tuple[dict[str, Any], list[dict[str, Any]], int, int]:
    """Build one prepared op and its preview rows; returns (op, preview, count, failed)."""
    merged = {**defaults, **raw}
    table = _check_table_name(str(merged.get("table") or ""))
    action = str(merged.get("mode") or merged.get("action") or "insert").lower()
    if action == "insert_ignore" and engine == "mysql":
        pass
    if action not in ACTIONS:
        raise _invalid(f"unsupported action '{action}'")
    keys = [str(key) for key in (merged.get("keys") or [])]
    mapping = _normalize_mapping(merged.get("mapping"))
    transform = _normalize_transform(merged.get("transform"))
    where = merged.get("where") or {}
    if not isinstance(where, dict):
        raise _invalid("'where' must be an object")
    where = {str(k): v for k, v in where.items()}
    op_guards = dict(guards)
    if isinstance(merged.get("guards"), dict):
        op_guards.update(merged["guards"])
    if action in {"update", "delete"} and op_guards.get("require_where", False):
        if not keys and not where:
            raise _guard(f"{action} requires 'keys' or a static 'where' under require_where")
    snapshot = bool(
        merged.get(
            "snapshot",
            action in {"update", "delete"}
            or template in {"library.cancel_stocks", "checklist.reconcile_payment", "data.import"},
        )
    )
    on_error = str(merged.get("on_error", "skip")).lower()
    if on_error not in {"skip", "stop"}:
        raise _invalid("'on_error' must be 'skip' or 'stop'")

    source_raw: dict[str, Any] = {}
    if isinstance(merged.get("source"), dict):
        source_raw = dict(merged["source"])
    else:
        for key in (
            "source",
            "path",
            "file",
            "format",
            "encoding",
            "delimiter",
            "has_header",
            "sheet",
        ):
            if key in merged and merged[key] is not None:
                source_raw[key] = merged[key]
        if "source" in source_raw:
            source_raw["path"] = source_raw.pop("source")
    inline_rows = None
    if "rows" in merged and merged["rows"] is not None:
        inline_rows = merged["rows"]
    if template == "user.import" and merged.get("hash_password", True):
        target_password = next(
            (
                target
                for target, source in mapping.items()
                if source.lower() in {"password", "密码", "pwd"}
            ),
            "password",
        )
        transform.setdefault(target_password, {"type": "password_hash"})

    source_meta: dict[str, Any] = {"kind": "inline" if inline_rows is not None else "file"}
    op_preview: list[dict[str, Any]] = []
    row_total = 0
    read_errors: list[dict[str, Any]] = []
    working_source = dict(source_raw)
    if inline_rows is not None:
        working_source["rows"] = inline_rows
    if not inline_rows and not (working_source.get("path") or working_source.get("file")):
        raise _invalid("an operation needs 'source' (file path) or 'rows'")
    if inline_rows is not None or source_raw.get("path") or source_raw.get("file"):
        if source_raw.get("path") or source_raw.get("file"):
            path_text = str(source_raw.get("path") or source_raw.get("file"))
            path = Path(path_text).expanduser().resolve()
            if not path.is_file():
                raise _invalid(f"source file not found: {path}")
            source_meta = {
                "kind": "file",
                "path": str(path),
                "sha256": file_sha256(path),
                "format": source_raw.get("format"),
                "options": _normalize_source_options(source_raw),
            }
        else:
            source_meta = {
                "kind": "inline",
                "rows": len(inline_rows or []),
                "sha256": _sha256_text(_json_dump(inline_rows)),
            }
    # Build a temporary op to preview and validate rows.
    temp_op: dict[str, Any] = {
        "table": table,
        "action": action,
        "keys": keys,
        "mapping": mapping,
        "transform": transform,
        "where": where,
        "snapshot": snapshot,
        "on_error": on_error,
        "source": source_meta,
    }
    if source_meta["kind"] == "file":
        preview_source = {**dict(source_meta.get("options") or {}), **source_meta}
        preview_source["path"] = source_meta["path"]
        temp_op["source"] = preview_source
    else:
        temp_op["inline_rows"] = inline_rows or []
    rows, read_errors = _load_mapped_rows(temp_op)
    if read_errors and not rows:
        raise _invalid(str(read_errors[0].get("error", "cannot read source rows")))
    row_total = len(rows)
    valid_rows: list[dict[str, Any]] = []
    row_errors: list[dict[str, Any]] = list(read_errors)
    for row_number, row in enumerate(rows, start=1):
        try:
            if isinstance(row.get("password"), dict) and "__password_hash__" in row["password"]:
                row["password"] = row["password"]["__password_hash__"]
            for key, value in list(row.items()):
                if isinstance(value, dict) and "__password_hash__" in value:
                    row[key] = value["__password_hash__"]
            if action in {"upsert", "update", "delete"} and not keys and action != "update":
                raise _invalid(f"{action} requires 'keys'")
            tenant_column = str(op_guards.get("tenant_column") or "")
            tenant_value = op_guards.get("tenant_value")
            if tenant_column and tenant_value is not None:
                if tenant_column in row and str(row[tenant_column]) != str(tenant_value):
                    raise _guard(
                        f"row {row_number} has {tenant_column}={row[tenant_column]!r}, "
                        f"outside tenant_value={tenant_value!r}"
                    )
                if tenant_column in where and str(where[tenant_column]) != str(tenant_value):
                    raise _guard(
                        f"static where has {tenant_column}={where[tenant_column]!r}, "
                        f"outside tenant_value={tenant_value!r}"
                    )
            _sql_for_row(temp_op, row, engine, database)
            if snapshot and action in {"update", "delete"}:
                identity = _row_identity(temp_op, row)
                if not identity:
                    raise _invalid(f"{action} requires 'keys' or 'where'")
            valid_rows.append(row)
            if len(op_preview) < PREVIEW_ROWS:
                sql_preview = _sql_for_row(temp_op, row, engine, database)
                op_preview.append(
                    {
                        "row": row_number,
                        "sql": sql_preview,
                        "values": {
                            k: ("***" if k.lower() in {"password", "secret", "token"} else v)
                            for k, v in row.items()
                        },
                    }
                )
        except NavicatError as err:
            row_errors.append(
                {"row": row_number, "error": err.detail or str(err), "code": err.code}
            )
            if on_error == "stop":
                break
    _check_guards(temp_op, op_guards, action, table, row_total, engine=engine, database=database)
    prepared = {
        **temp_op,
        "row_count": row_total,
        "valid_rows": len(valid_rows),
        "error_count": len(row_errors),
        "errors": row_errors[:MAX_RECORDED_ERRORS],
        "guards": op_guards,
    }
    if source_meta["kind"] == "file":
        prepared.pop("inline_rows", None)
        prepared.pop("inline_prepared", None)
    else:
        # Inline rows are stored after mapping/hashing so secrets never reach
        # the plan file; apply must not transform them a second time.
        prepared["inline_rows"] = valid_rows
        prepared["inline_prepared"] = True
    if "password" in prepared and isinstance(prepared["password"], dict):
        prepared.pop("password", None)
    return prepared, op_preview, row_total, len(row_errors)


def _template_defaults(template: BatchTemplate, recipe: dict[str, Any]) -> dict[str, Any]:
    defaults = dict(template.defaults)
    # Values explicitly present in the recipe win; absent keys fall back.
    for key, value in recipe.items():
        if key not in {"template", "params", "add", "remove", "guards"}:
            defaults[key] = value
    if isinstance(recipe.get("guards"), dict):
        defaults["guards"] = {**dict(defaults.get("guards") or {}), **recipe["guards"]}
    return defaults


class BatchService:
    """Singleton-style entry point used by the CLI, MCP and agent tools."""

    def __init__(self, store: BatchStore | None = None) -> None:
        self.store = store or BatchStore()
        self._jobs: dict[str, threading.Thread] = {}
        self._lock = threading.RLock()
        self._snapshot_state: dict[str, dict[str, Any]] = {}

    # ---- templates -----------------------------------------------------

    def templates(self) -> list[dict[str, Any]]:
        return [template.to_dict() for template in TEMPLATES.values()]

    def template_schema(self, name: str) -> dict[str, Any]:
        template = TEMPLATES.get(name)
        if template is None:
            raise _invalid(f"unknown batch template '{name}'")
        return {
            "name": template.name,
            "title": template.title,
            "description": template.description,
            "risk": template.risk,
            "example": template.example,
            "fields": template.fields,
        }

    # ---- planning ------------------------------------------------------

    def _resolve_target(self, connection_id: str, database: str) -> tuple[str, str, str]:
        info: ConnectionInfo | None = (
            local_db.get_connection(connection_id) if connection_id else None
        )
        if info is None:
            raise _invalid("connection_id is required and must name a saved connection")
        engine = str(info.engine or "").lower()
        return connection_id, engine, (database or info.database or "")

    def _normalize_ops(
        self,
        template_name: str,
        recipe: dict[str, Any],
        defaults: dict[str, Any],
        guards: dict[str, Any],
        engine: str,
        database: str,
    ) -> list[dict[str, Any]]:
        raw_ops: list[dict[str, Any]] = []
        if template_name in {"notice.add_remove_students", "agenda.add_remove_students"}:
            add = recipe.get("add")
            remove = recipe.get("remove")
            if add is None and remove is None:
                raise _invalid("this template needs 'add' and/or 'remove' rows")
            for label, payload, action in (
                ("add", add, "insert_ignore"),
                ("remove", remove, "delete"),
            ):
                if payload is None:
                    continue
                if isinstance(payload, list):
                    raw_ops.append({**defaults, "rows": payload, "mode": action})
                else:
                    raw_ops.append({**defaults, "source": payload, "mode": action})
        elif isinstance(recipe.get("ops"), list):
            for item in recipe["ops"]:
                if not isinstance(item, dict):
                    raise _invalid("each item in 'ops' must be an object")
                raw_ops.append({**defaults, **item})
        else:
            raw_ops.append(defaults)
        if not raw_ops:
            raise _invalid("the recipe contains no operations")
        prepared: list[dict[str, Any]] = []
        for raw in raw_ops:
            op, _preview, _count, _failed = _normalize_op(
                raw,
                defaults={},
                engine=engine,
                database=database,
                guards=guards,
                template=template_name,
            )
            prepared.append(op)
        return prepared

    def plan(
        self,
        recipe: str | dict[str, Any],
        *,
        params: dict[str, Any] | None = None,
        connection_id: str = "",
        database: str = "",
        actor: str = "",
    ) -> BatchPlan:
        payload = parse_recipe(recipe)
        payload = _substitute(payload, {str(k): v for k, v in (params or {}).items()})
        template_name = str(payload.get("template") or "").strip()
        if template_name not in TEMPLATES:
            raise _invalid(f"unknown batch template '{template_name or '(missing)'}'")
        template = TEMPLATES[template_name]
        connection_id, engine, database = self._resolve_target(connection_id, database)
        defaults = _template_defaults(template, payload)
        guards = dict(defaults.get("guards") or {})
        prepared_ops = self._normalize_ops(
            template_name, payload, defaults, guards, engine, database
        )
        # Ensure every prepared op carries its own resolved source rows/metadata.
        for op in prepared_ops:
            if op.get("source", {}).get("kind") == "file":
                op["source"]["path"] = str(Path(op["source"]["path"]))
        stats = {
            "ops": len(prepared_ops),
            "rowsRead": sum(int(op.get("row_count", 0)) for op in prepared_ops),
            "rowsValid": sum(int(op.get("valid_rows", 0)) for op in prepared_ops),
            "rowsFailed": sum(int(op.get("error_count", 0)) for op in prepared_ops),
            "statementsEstimate": sum(int(op.get("valid_rows", 0)) for op in prepared_ops),
        }
        preview: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        for op in prepared_ops:
            errors.extend(op.get("errors") or [])
            for row in self._preview_for_op(op, engine, database):
                preview.append(row)
                if len(preview) >= PREVIEW_ROWS:
                    break
            if len(preview) >= PREVIEW_ROWS:
                break
        safe_recipe = _redact_recipe(payload)
        safe_params = _redact_recipe(params or {})
        checksum_payload = {
            "template": template_name,
            "recipe": safe_recipe,
            "params": safe_params,
            "connectionId": connection_id,
            "engine": engine,
            "database": database,
            "ops": [{k: v for k, v in op.items() if k not in {"errors"}} for op in prepared_ops],
        }
        checksum = _sha256_text(_json_dump(checksum_payload))
        plan = BatchPlan(
            id=f"plan-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}",
            template=template_name,
            recipe=safe_recipe,
            params=dict(safe_params),
            connection_id=connection_id,
            engine=engine,
            database=database,
            actor=actor or _DEFAULT_ACTOR,
            checksum=checksum,
            prepared_ops=prepared_ops,
            preview=preview,
            stats=stats,
            errors=errors[:MAX_RECORDED_ERRORS],
        )
        try:
            plan.requires_approval = bool(security.get_policy().approval_required(RISK_HIGH))
        except Exception:  # noqa: BLE001 - policy failure is surfaced at apply
            plan.requires_approval = True
        return self.store.save(plan)

    def _preview_for_op(
        self, op: dict[str, Any], engine: str, database: str
    ) -> list[dict[str, Any]]:
        rows, _errors = _load_mapped_rows(op)
        out: list[dict[str, Any]] = []
        for number, row in enumerate(rows[:PREVIEW_ROWS], start=1):
            for key, value in list(row.items()):
                if isinstance(value, dict) and "__password_hash__" in value:
                    row[key] = value["__password_hash__"]
            try:
                sql = _sql_for_row(op, row, engine, database)
            except NavicatError as err:
                out.append({"row": number, "error": err.detail or str(err)})
                continue
            out.append(
                {
                    "row": number,
                    "sql": sql,
                    "values": {
                        k: ("***" if k.lower() in {"password", "secret", "token"} else v)
                        for k, v in row.items()
                    },
                }
            )
        return out

    def show(self, plan_id: str) -> dict[str, Any]:
        return self.store.require(plan_id).to_dict()

    def list(self, limit: int = 50) -> list[dict[str, Any]]:
        return [plan.to_summary() for plan in self.store.list(limit)]

    def preview(self, plan_id: str, limit: int = PREVIEW_ROWS) -> dict[str, Any]:
        plan = self.store.require(plan_id)
        capped = max(1, min(int(limit or PREVIEW_ROWS), 50))
        rows: list[dict[str, Any]] = []
        for op in plan.prepared_ops:
            rows.extend(self._preview_for_op(op, plan.engine, plan.database))
            if len(rows) >= capped:
                break
        return {
            "plan": plan.to_summary(),
            "preview": rows[:capped],
            "generatedSql": [row.get("sql") for row in rows[:capped] if row.get("sql")],
            "stats": plan.stats,
            "checksum": plan.checksum,
            "previewRows": len(rows[:capped]),
        }

    # ---- approval ------------------------------------------------------

    @staticmethod
    def approval_binding(plan: BatchPlan) -> str:
        return f"batch:{plan.id}\n{plan.checksum}"

    def request_approval(self, plan_id: str, actor: str = "") -> Approval:
        plan = self.store.require(plan_id)
        policy = security.get_policy()
        binding = self.approval_binding(plan)
        return security.get_approvals().create(
            connection_id=plan.connection_id,
            engine=plan.engine,
            database=plan.database,
            sql=binding,
            risk=RISK_HIGH,
            tier="full",
            reasons=[
                f"batch plan {plan.id} ({plan.template}) affecting "
                f"{plan.stats.get('rowsValid', 0)} rows"
            ],
            requested_by=actor or _DEFAULT_ACTOR,
            ttl_s=policy.approval_ttl_s,
        )

    def ensure_approval(self, plan_id: str, approval_id: str, *, actor: str = "") -> Approval:
        plan = self.store.require(plan_id)
        if not approval_id:
            pending = self.request_approval(plan_id, actor)
            raise ApprovalError(
                f"batch plan '{plan_id}' needs human approval: pending request "
                f"'{pending.id}'. Run 'opennavicat mcp approvals approve {pending.id}' "
                f"then repeat with approval_id='{pending.id}'",
                recoverable=True,
            )
        try:
            return security.get_approvals().consume(
                approval_id,
                connection_id=plan.connection_id,
                sql_hash=sql_fingerprint(self.approval_binding(plan)),
            )
        except ApprovalError:
            raise

    # ---- applying ------------------------------------------------------

    def _verify_plan(self, plan: BatchPlan) -> None:
        payload = {
            "template": plan.template,
            "recipe": plan.recipe,
            "params": plan.params,
            "connectionId": plan.connection_id,
            "engine": plan.engine,
            "database": plan.database,
            "ops": [
                {k: v for k, v in op.items() if k not in {"errors"}} for op in plan.prepared_ops
            ],
        }
        if _sha256_text(_json_dump(payload)) != plan.checksum:
            raise _guard("batch plan file was modified after it was planned")
        for op in plan.prepared_ops:
            source = op.get("source") or {}
            if source.get("kind") == "file":
                path = Path(str(source.get("path") or ""))
                if not path.is_file():
                    raise _guard(f"source file disappeared: {path}")
                if file_sha256(path) != source.get("sha256"):
                    raise _guard(f"source file changed since the plan was made: {path}")

    def _execute_sql(self, plan: BatchPlan, sql: str) -> Any:
        from open_navicat.mcp.runner import service_runner

        def call() -> Any:
            return query_engine.execute(
                plan.connection_id,
                sql,
                timeout=float(security.get_policy().timeout_s),
                database=plan.database or None,
            )

        return service_runner.submit(call)

    def _read_flag(self, plan_id: str) -> bool:
        latest = self.store.load(plan_id)
        return bool(latest and latest.cancel_requested)

    def _save_progress(self, plan: BatchPlan) -> None:
        latest = self.store.load(plan.id)
        if latest is not None:
            plan.cancel_requested = plan.cancel_requested or latest.cancel_requested
        self.store.save(plan)

    def start_apply(
        self,
        plan_id: str,
        *,
        actor: str = "",
        approval_id: str = "",
        approver: str = "",
        wait: bool = False,
    ) -> BatchPlan:
        with self._lock:
            plan = self.store.require(plan_id)
            if plan.status != "planned":
                raise _bad_state(plan_id, plan.status, "applying")
            self._verify_plan(plan)
            policy = security.get_policy()
            for op in plan.prepared_ops:
                try:
                    policy.check_tables(plan.database, [op["table"]])
                    policy.check_database(plan.database, writing=True)
                except Exception as err:  # noqa: BLE001
                    raise _guard(str(getattr(err, "detail", err))) from err
            if plan.requires_approval:
                self.ensure_approval(plan_id, approval_id, actor=actor)
                plan.approval_id = approval_id
            plan.approver = approver
            plan.status = "queued"
            plan.started_at = _now()
            plan.actor = actor or plan.actor or _DEFAULT_ACTOR
            plan.errors = []
            plan.progress = {
                "opsDone": 0,
                "opsTotal": len(plan.prepared_ops),
                "rowsDone": 0,
                "rowsTotal": plan.stats.get("rowsValid", 0),
            }
            self.store.save(plan)
            thread = threading.Thread(
                target=self._run_job,
                args=(plan_id,),
                name=f"opennavicat-batch-{plan_id}",
                daemon=True,
            )
            self._jobs[plan_id] = thread
            thread.start()
        if wait:
            thread.join()
            return self.store.require(plan_id)
        return plan

    def apply(
        self,
        plan_id: str,
        *,
        actor: str = "",
        approval_id: str = "",
        approver: str = "",
        wait: bool = True,
    ) -> BatchPlan:
        return self.start_apply(
            plan_id,
            actor=actor,
            approval_id=approval_id,
            approver=approver,
            wait=wait,
        )

    def _run_job(self, plan_id: str) -> None:
        try:
            self._execute_plan(plan_id)
        except Exception as err:  # noqa: BLE001 - job failures are persisted as status
            _log.exception("batch plan %s failed", plan_id)
            try:
                plan = self.store.require(plan_id)
                plan.status = "failed"
                plan.finished_at = _now()
                plan.errors.append(
                    {
                        "row": 0,
                        "error": str(getattr(err, "detail", err)),
                        "code": getattr(err, "code", ERR_BATCH_INVALID),
                    }
                )
                self._save_progress(plan)
                self._record_audit(plan, outcome="failed", error=getattr(err, "code", ""))
            except Exception:  # noqa: BLE001
                _log.exception("could not persist batch failure for %s", plan_id)

    def _execute_plan(self, plan_id: str) -> None:
        plan = self.store.require(plan_id)
        plan.status = "running"
        plan.started_at = plan.started_at or _now()
        self._save_progress(plan)
        totals = {
            "rowsRead": 0,
            "rowsValid": 0,
            "rowsFailed": 0,
            "rowsAffected": 0,
            "statements": 0,
        }
        op_results: list[dict[str, Any]] = []
        failure: NavicatError | None = None
        cancelled = False

        for op_index, op in enumerate(plan.prepared_ops):
            if self._read_flag(plan_id):
                cancelled = True
                break
            op_result: dict[str, Any] = {
                "index": op_index,
                "action": op["action"],
                "table": op["table"],
                "rowsRead": 0,
                "rowsValid": 0,
                "rowsFailed": 0,
                "rowsAffected": 0,
                "statements": 0,
                "errors": [],
            }
            snapshot_file = None
            snapshot_rows: list[dict[str, Any]] = []
            if op.get("snapshot") and op["action"] in {"update", "delete"}:
                snapshot_file = self.store.snapshot_path(plan_id, op_index)
            try:
                rows_iter = _iter_op_rows(op)
            except Exception as err:  # noqa: BLE001
                failure = err if isinstance(err, NavicatError) else _invalid(str(err))
                plan.errors.append(
                    {
                        "row": 0,
                        "error": str(err),
                        "code": getattr(failure, "code", ERR_BATCH_INVALID),
                    }
                )
                break

            for row_number, row in rows_iter:
                if self._read_flag(plan_id):
                    cancelled = True
                    break
                op_result["rowsRead"] += 1
                totals["rowsRead"] += 1
                try:
                    for key, value in list(row.items()):
                        if isinstance(value, dict) and "__password_hash__" in value:
                            row[key] = value["__password_hash__"]
                    if op.get("snapshot") and op["action"] in {"update", "delete"}:
                        identity = _row_identity(op, row)
                        where = " AND ".join(
                            f"{quote_identifier(k, plan.engine)} = {_sql_value(v, plan.engine)}"
                            for k, v in identity.items()
                        )
                        select_sql = f"SELECT * FROM {_quote_table(op['table'], plan.engine, plan.database)} WHERE {where}"
                        before = self._execute_sql(plan, select_sql)
                        if getattr(before, "success", False):
                            columns = [
                                str(getattr(column, "name", column))
                                for column in (getattr(before, "columns", []) or [])
                            ]
                            before_rows = []
                            for item in getattr(before, "rows", []) or []:
                                if isinstance(item, dict):
                                    before_rows.append(item)
                                else:
                                    before_rows.append(dict(zip(columns, list(item))))
                            snapshot_rows.append(
                                {"row": row_number, "where": identity, "before": before_rows[:1]}
                            )
                    sql = _sql_for_row(op, row, plan.engine, plan.database)
                    result = self._execute_sql(plan, sql)
                    op_result["statements"] += 1
                    totals["statements"] += 1
                    if getattr(result, "success", False):
                        affected = getattr(result, "affected_rows", None)
                        if affected is None:
                            affected = getattr(result, "row_count", 0) or 0
                        if op["action"] in {"update", "delete"}:
                            affected = affected if affected is not None else 0
                        op_result["rowsAffected"] += int(affected or 0)
                        totals["rowsAffected"] += int(affected or 0)
                        op_result["rowsValid"] += 1
                        totals["rowsValid"] += 1
                    else:
                        message = getattr(result, "error_message", "") or "statement failed"
                        error_item = {"row": row_number, "error": message}
                        op_result["rowsFailed"] += 1
                        totals["rowsFailed"] += 1
                        op_result["errors"].append(error_item)
                        if len(plan.errors) < MAX_RECORDED_ERRORS:
                            plan.errors.append(
                                {"op": op_index, "row": row_number, "error": message}
                            )
                        if op.get("on_error") == "stop":
                            failure = NavicatError(message, recoverable=True)
                            break
                except NavicatError as err:
                    if err.code == ERR_BATCH_GUARD:
                        failure = err
                        break
                    error_item = {
                        "row": row_number,
                        "error": err.detail or str(err),
                        "code": err.code,
                    }
                    op_result["errors"].append(error_item)
                    op_result["rowsFailed"] += 1
                    totals["rowsFailed"] += 1
                    if len(plan.errors) < MAX_RECORDED_ERRORS:
                        plan.errors.append({"op": op_index, **error_item})
                    if op.get("on_error") == "stop":
                        failure = err
                        break
                except Exception as err:  # noqa: BLE001 - per-row failures stay data
                    error_item = {"row": row_number, "error": str(err)}
                    op_result["errors"].append(error_item)
                    op_result["rowsFailed"] += 1
                    totals["rowsFailed"] += 1
                    if len(plan.errors) < MAX_RECORDED_ERRORS:
                        plan.errors.append({"op": op_index, **error_item})
                    if op.get("on_error") == "stop":
                        failure = NavicatError(str(err), recoverable=True)
                        break
                if op_result["rowsRead"] % 50 == 0:
                    plan.progress = {
                        "opsDone": op_index,
                        "opsTotal": len(plan.prepared_ops),
                        "rowsDone": totals["rowsRead"],
                        "rowsTotal": plan.stats.get("rowsValid", 0),
                    }
                    self._save_progress(plan)
            op_result["errors"] = op_result["errors"][:MAX_RECORDED_ERRORS]
            if snapshot_file is not None and snapshot_rows:
                snapshot_file.write_text(
                    json.dumps(snapshot_rows, ensure_ascii=False, indent=2, default=str) + "\n",
                    encoding="utf-8",
                )
                op_result["snapshot"] = str(snapshot_file)
            op_results.append(op_result)
            plan.result = {**plan.result, "ops": op_results, "totals": totals}
            plan.progress = {
                "opsDone": len(op_results),
                "opsTotal": len(plan.prepared_ops),
                "rowsDone": totals["rowsRead"],
                "rowsTotal": plan.stats.get("rowsValid", 0),
            }
            self._save_progress(plan)
            if failure is not None or cancelled:
                break

        plan.result = {**plan.result, "ops": op_results, "totals": totals}
        plan.finished_at = _now()
        plan.approver = plan.approver or ""
        if cancelled:
            plan.status = "cancelled"
        elif failure is not None:
            plan.status = "failed"
            plan.errors.append(
                {"row": 0, "error": failure.detail or str(failure), "code": failure.code}
            )
        elif totals["rowsFailed"] > 0:
            plan.status = "partial"
        else:
            plan.status = "succeeded"
        self._save_progress(plan)
        self._record_audit(
            plan,
            outcome=plan.status,
            error=failure.code if failure is not None else "",
        )

    def _record_audit(self, plan: BatchPlan, *, outcome: str, error: str = "") -> None:
        try:
            total = plan.result.get("totals", {}) if isinstance(plan.result, dict) else {}
            security.get_audit().record(
                action="batch_apply",
                decision="approved",
                actor=plan.actor,
                connection_id=plan.connection_id,
                engine=plan.engine,
                database=plan.database,
                sql=self.approval_binding(plan),
                risk=RISK_HIGH,
                tier="full",
                approval_id=plan.approval_id,
                approver=plan.approver,
                affected_rows=int(total.get("rowsAffected", 0)),
                duration_ms=int(
                    ((plan.finished_at or _now()) - (plan.started_at or _now())) * 1000
                ),
                outcome=outcome,
                error_code=error,
                detail=json.dumps(
                    {
                        "planId": plan.id,
                        "template": plan.template,
                        "totals": total,
                        "status": plan.status,
                    },
                    ensure_ascii=False,
                    default=str,
                ),
            )
        except Exception:  # noqa: BLE001 - audit must not hide the job result
            _log.exception("could not record audit event for batch plan %s", plan.id)

    # ---- status / cancel ----------------------------------------------

    def status(self, plan_id: str) -> dict[str, Any]:
        plan = self.store.require(plan_id)
        thread = self._jobs.get(plan_id)
        return {
            "plan": plan.to_summary(),
            "running": bool(thread and thread.is_alive()),
            "result": plan.result,
            "errors": plan.errors,
            "progress": plan.progress,
        }

    def cancel(self, plan_id: str) -> dict[str, Any]:
        plan = self.store.require(plan_id)
        if plan.status in TERMINAL_STATUSES:
            return {
                "plan": plan.to_summary(),
                "cancelled": False,
                "message": "plan already finished",
            }
        plan.cancel_requested = True
        if plan.status == "planned":
            plan.status = "cancelled"
            plan.finished_at = _now()
        self.store.save(plan)
        return {"plan": plan.to_summary(), "cancelled": True, "message": "cancellation requested"}


batch_service = BatchService()

__all__ = [
    "ACTIONS",
    "BatchPlan",
    "BatchService",
    "BatchStore",
    "BatchTemplate",
    "SQL_ENGINES",
    "STATUSES",
    "TEMPLATES",
    "TERMINAL_STATUSES",
    "batch_service",
    "file_sha256",
    "parse_recipe",
]
