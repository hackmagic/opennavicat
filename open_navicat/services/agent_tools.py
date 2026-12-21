"""Tool surface the AI agent offers to the LLM.

The definitions live here as plain functions so the JSON Schema the model
receives is generated from their signatures and docstrings by
:mod:`open_navicat.mcp.contract` — the same contract the MCP server uses.  The
handlers are never called directly: :meth:`open_navicat.services.ai_service.AIService.agent`
dispatches by tool name, keeping the agent loop (and its gated execution) in
one place.
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "AGENT_TOOLS",
    "ask_ai",
    "batch_plan",
    "batch_status",
    "batch_templates",
    "execute_sql",
    "generate_report",
    "list_tables",
    "search_schema",
]


def search_schema(table: str) -> dict[str, Any]:
    """Get the schema (columns, types, indexes) of a table.

    Args:
        table: Table name to describe.
    """
    raise NotImplementedError("the agent dispatches this tool by name")


def list_tables() -> dict[str, Any]:
    """List all tables in the current database."""
    raise NotImplementedError("the agent dispatches this tool by name")


def execute_sql(sql: str, approval_id: str = "") -> dict[str, Any]:
    """Execute a SQL query and return results.

    Args:
        sql: SQL statement to execute (one statement per call).
        approval_id: id of a write a human approved with
            ``opennavicat mcp approvals approve <id>``.
    """
    raise NotImplementedError("the agent dispatches this tool by name")


def ask_ai(question: str) -> dict[str, Any]:
    """Ask a general database knowledge question (syntax, best practices, etc.).

    Args:
        question: Question about databases or SQL.
    """
    raise NotImplementedError("the agent dispatches this tool by name")


def generate_report(data: str, question: str) -> dict[str, Any]:
    """Generate a natural-language report from query results.

    Args:
        data: Query results as JSON or formatted text.
        question: The original question the data answers.
    """
    raise NotImplementedError("the agent dispatches this tool by name")


def batch_templates(template: str = "") -> dict[str, Any]:
    """List guarded data-batch recipe templates.

    Args:
        template: exact template name; omit to list every template.
    """
    raise NotImplementedError("the agent dispatches this tool by name")


def batch_plan(
    recipe: str,
    params: dict[str, Any] | None = None,
    database: str = "",
) -> dict[str, Any]:
    """Validate a batch recipe and create a reviewable plan without writing data.

    Args:
        recipe: JSON recipe string using a template from batch_templates.
        params: optional ``{{name}}`` substitution values.
        database: target database; defaults to the current database.
    """
    raise NotImplementedError("the agent dispatches this tool by name")


def batch_status(plan_id: str) -> dict[str, Any]:
    """Check the status, progress and errors of a saved batch plan.

    Args:
        plan_id: plan identifier returned by batch_plan.
    """
    raise NotImplementedError("the agent dispatches this tool by name")


#: Tools the agent exposes, in definition order.
AGENT_TOOLS: tuple[Any, ...] = (
    search_schema,
    list_tables,
    execute_sql,
    ask_ai,
    generate_report,
    batch_templates,
    batch_plan,
    batch_status,
)
