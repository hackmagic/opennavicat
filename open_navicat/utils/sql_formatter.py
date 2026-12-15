"""SQL formatting and beautification utilities."""

from __future__ import annotations

import re

import sqlparse
from sqlparse import tokens as T


def beautify(sql: str, keyword_case: str = "upper") -> str:
    """Format SQL with consistent indentation and keyword casing."""
    return sqlparse.format(
        sql,
        reindent=True,
        reindent_aligned=True,
        keyword_case=keyword_case,
        strip_comments=False,
    )


def minify(sql: str) -> str:
    """Remove unnecessary whitespace, returning compact SQL."""
    return sqlparse.format(
        sql,
        strip_whitespace=True,
        keyword_case="upper",
        compact=True,
    )


def extract_table_names(sql: str) -> list[str]:
    """Parse SQL and extract referenced table names."""
    parsed = sqlparse.parse(sql)
    tables: list[str] = []
    if not parsed:
        return tables
    stmt = parsed[0]
    in_from = False
    for token in stmt.tokens:
        if token.ttype is T.Keyword and token.value.upper() in (
            "FROM",
            "JOIN",
            "INTO",
            "TABLE",
            "UPDATE",
        ):
            in_from = True
            continue
        if in_from:
            if isinstance(token, sqlparse.sql.Identifier):
                tables.append(token.get_real_name() or str(token))
                in_from = False
            elif token.ttype is T.Keyword:
                in_from = False
            elif token.ttype is T.Punctuation:
                continue
    return tables


def split_statements(sql: str) -> list[str]:
    """Split a multi-statement SQL script into individual statements."""
    return [s.strip() for s in sqlparse.split(sql) if s.strip()]


def is_select(sql: str) -> bool:
    """Check if a SQL statement is a SELECT query."""
    parsed = sqlparse.parse(sql)
    if not parsed:
        return False
    stmt = parsed[0]
    return stmt.get_type() == "SELECT"


def is_ddl(sql: str) -> bool:
    """Check if a SQL statement is DDL (CREATE/ALTER/DROP)."""
    parsed = sqlparse.parse(sql)
    if not parsed:
        return False
    return parsed[0].get_type() in ("CREATE", "ALTER", "DROP", "TRUNCATE", "RENAME")


def is_dml(sql: str) -> bool:
    """Check if a SQL statement is DML (INSERT/UPDATE/DELETE)."""
    parsed = sqlparse.parse(sql)
    if not parsed:
        return False
    return parsed[0].get_type() in ("INSERT", "UPDATE", "DELETE", "REPLACE")


# ---- statement classification ---------------------------------------------

#: Verbs that only read.  ``sqlparse`` already types the common ones as
#: ``SELECT``; the table exists for the dialects it does not know
#: (``SHOW TABLES``, ``DESCRIBE users``, ``EXPLAIN ...``).
_READ_VERBS: frozenset[str] = frozenset(
    {"SELECT", "SHOW", "DESC", "DESCRIBE", "EXPLAIN", "VALUES", "TABLE", "PRAGMA"}
)

#: Verbs that change the schema or the permissions around it.
_DDL_VERBS: frozenset[str] = frozenset(
    {
        "CREATE",
        "ALTER",
        "DROP",
        "TRUNCATE",
        "RENAME",
        "GRANT",
        "REVOKE",
        "COMMENT",
        "REINDEX",
        "CLUSTER",
        "VACUUM",
        "ANALYZE",
    }
)

#: Verbs that change data, bulk-load rows or run stored code.  ``CALL``,
#: ``EXEC``, ``EXECUTE`` and ``DO`` belong here because the body of the
#: routine is invisible to a static classifier, and ``SET`` because it
#: changes session (or server) state.
_DML_VERBS: frozenset[str] = frozenset(
    {
        "INSERT",
        "UPDATE",
        "DELETE",
        "REPLACE",
        "MERGE",
        "UPSERT",
        "LOAD",
        "COPY",
        "CALL",
        "EXEC",
        "EXECUTE",
        "DO",
        "SET",
        "LOCK",
        "UNLOCK",
        "KILL",
        "FLUSH",
    }
)

#: Ranking used to pick the strongest classification of a batch: a write
#: outranks an unclassifiable statement, which outranks a plain read.
_CLASS_RANK: dict[str, int] = {"select": 1, "unknown": 2, "dml": 3, "ddl": 4}

#: A data-modifying statement hidden behind a ``WITH`` prefix — sqlparse
#: still reports such a statement as ``SELECT``.
_CTE_WRITE = re.compile(
    r"\b(delete\s+from|insert\s+into|merge\s+into|update\s+[`\"\[\w])", re.IGNORECASE
)

_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

#: SELECT statements that still acquire locks or write files.  They may not be
#: cached and must invalidate cached reads like any other state-changing SQL.
_MUTATING_SELECT = re.compile(
    r"\bfor\s+(?:no\s+key\s+update|key\s+share|update|share)\b"
    r"|\block\s+in\s+share\s+mode\b"
    r"|\binto\s+(?:outfile|dumpfile)\b"
    r"|\binto\s+[`\"\[]?[A-Za-z_@#][\w@#$]*",
    re.IGNORECASE,
)


def _leading_verb(stmt: sqlparse.sql.Statement) -> str:
    """Return the leading keyword of a statement, upper-cased ('' if none).

    Leading punctuation is skipped so a parenthesised statement
    ``(SELECT 1)`` still yields ``SELECT``.
    """
    for token in stmt.tokens:
        if token.is_whitespace or token.ttype in T.Punctuation:
            continue
        if token.ttype in T.Comment or isinstance(token, sqlparse.sql.Comment):
            continue
        match = _IDENT.match(token.value)
        return match.group(0).upper() if match else ""
    return ""


def _classify_statement(sql: str) -> str:
    """Classify one statement into 'select', 'ddl', 'dml' or 'unknown'."""
    parsed = sqlparse.parse(sql)
    if not parsed:
        return "unknown"
    stmt = parsed[0]
    stmt_type = stmt.get_type()
    if stmt_type == "SELECT":
        # A CTE may end in a data-modifying statement, which sqlparse still
        # reports as SELECT — never let that read as a plain query.
        return "dml" if _CTE_WRITE.search(sql) else "select"
    if stmt_type in ("CREATE", "ALTER", "DROP", "TRUNCATE", "RENAME"):
        return "ddl"
    if stmt_type in ("INSERT", "UPDATE", "DELETE", "REPLACE", "MERGE", "UPSERT"):
        return "dml"
    # sqlparse does not know every verb (GRANT, LOAD, CALL, COPY, SET ...);
    # fall back to the leading keyword.
    verb = _leading_verb(stmt)
    if verb in _READ_VERBS:
        return "select"
    if verb in _DDL_VERBS:
        return "ddl"
    if verb in _DML_VERBS:
        return "dml"
    return "unknown"


def classify_sql(sql: str) -> str:
    """Classify a SQL script into: 'select', 'ddl', 'dml', or 'unknown'.

    The whole script is classified, not only its first statement: a batch
    that hides a write behind a read (``SELECT 1; DROP TABLE users``) is a
    write as a whole, because drivers execute every statement of the batch.
    The strongest classification of the batch wins.
    """
    statements = split_statements(sql)
    if not statements:
        return "unknown"
    return max((_classify_statement(s) for s in statements), key=_CLASS_RANK.__getitem__)


def requires_confirmation(sql: str) -> bool:
    """Fail-closed gate: only a provably read-only script may run unconfirmed.

    ``classify_sql`` cannot prove that an unrecognised statement is
    harmless, so anything it does not rate as a read needs a human in the
    loop.
    """
    return classify_sql(sql) != "select"


def is_cacheable_read(sql: str) -> bool:
    """True only for scripts proven read-only and free of locking selects."""
    return classify_sql(sql) == "select" and not _MUTATING_SELECT.search(sql)
