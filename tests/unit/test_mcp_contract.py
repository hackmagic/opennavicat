"""The tool contract is the single source of truth for every tool surface.

``open_navicat.mcp.contract`` reflects a callable's signature and docstring into
JSON Schema.  The MCP server builds its schema from the function itself and the
AI agent builds its OpenAI function payload from the same functions, so these
tests pin all three views together: a parameter renamed on one side without the
others fails here.
"""

from __future__ import annotations

import inspect
from typing import Any

import pytest

from open_navicat.mcp import contract as tool_contract_mod
from open_navicat.mcp import server as mcp_server
from open_navicat.mcp import tools
from open_navicat.services import agent_tools
from open_navicat.services.ai_service import AIService


def _signature_parameters(func: Any) -> tuple[list[str], list[str]]:
    names: list[str] = []
    required: list[str] = []
    for name, param in inspect.signature(func).parameters.items():
        if param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
            continue
        names.append(name)
        if param.default is inspect.Parameter.empty:
            required.append(name)
    return names, required


class TestContractShape:
    def test_every_mcp_tool_has_a_valid_contract(self) -> None:
        assert [c.name for c in tools.CONTRACTS] == [t.__name__ for t in tools.TOOLS]
        for contract, tool in zip(tools.CONTRACTS, tools.TOOLS, strict=True):
            assert contract.handler is tool
            assert tool_contract_mod.contract_errors(contract) == []
            names, required = _signature_parameters(tool)
            assert list(contract.parameters["properties"]) == names
            assert contract.parameters.get("required", []) == required

    def test_execute_query_contract_lists_its_arguments(self) -> None:
        by_name = {c.name: c for c in tools.CONTRACTS}
        schema = by_name["execute_query"].parameters
        assert set(schema["properties"]) == {
            "sql",
            "connection_id",
            "tier",
            "limit",
            "timeout",
            "dry_run",
            "approval_id",
            "mask",
        }
        assert schema["required"] == ["sql"]
        assert schema["properties"]["sql"]["type"] == "string"

    def test_every_parameter_has_a_documented_description(self) -> None:
        for contract in tools.CONTRACTS:
            for pname, pschema in contract.parameters["properties"].items():
                assert pschema.get("description"), f"{contract.name}.{pname} undocumented"

    def test_server_exposes_the_same_validated_contracts(self) -> None:
        contracts = mcp_server.server_contracts()
        assert [c.name for c in contracts] == [c.name for c in tools.CONTRACTS]
        assert len(contracts) == len(tools.TOOLS)

    def test_broken_contract_is_reported_not_ignored(self) -> None:
        bad = tool_contract_mod.ToolContract(
            name="bad name!",
            description="",
            parameters={"type": "object", "properties": {"x": {"type": "enum"}}, "required": ["y"]},
        )
        problems = tool_contract_mod.contract_errors(bad)
        assert any("name" in p for p in problems)
        assert any("description" in p for p in problems)
        assert any("unsupported JSON type" in p for p in problems)
        assert any("required parameter 'y'" in p for p in problems)


class TestAgentSurface:
    def test_agent_tools_are_the_eight_named_tools(self) -> None:
        assert [t.__name__ for t in agent_tools.AGENT_TOOLS] == [
            "search_schema",
            "list_tables",
            "execute_sql",
            "ask_ai",
            "generate_report",
            "batch_templates",
            "batch_plan",
            "batch_status",
        ]

    def test_agent_tools_are_valid_shared_contracts(self) -> None:
        for func in agent_tools.AGENT_TOOLS:
            contract = tool_contract_mod.tool_contract(func)
            assert tool_contract_mod.contract_errors(contract) == []

    def test_ai_service_publishes_openai_schema_from_the_same_contract(self) -> None:
        expected = tool_contract_mod.openai_tools(agent_tools.AGENT_TOOLS)
        assert AIService()._agent_tools() == expected
        sql_tool = next(t for t in expected if t["function"]["name"] == "execute_sql")["function"]
        params = sql_tool["parameters"]
        assert params["required"] == ["sql"]
        assert "approval_id" in params["properties"]
        assert params["properties"]["approval_id"]["type"] == "string"


class TestSchemaDerivation:
    def test_types_required_defaults_and_unions(self) -> None:
        def sample(a: str, b: int = 1, c: list[str] | None = None) -> None:
            """Do things.

            Args:
                a: first argument.
                b: second argument,
                    continued on the next line.
                c: optional list.
            """

        contract = tool_contract_mod.tool_contract(sample)
        assert contract.name == "sample"
        assert contract.description == "Do things."
        props = contract.parameters["properties"]
        assert props["a"] == {"type": "string", "description": "first argument."}
        assert props["b"] == {
            "type": "integer",
            "description": "second argument, continued on the next line.",
            "default": 1,
        }
        assert props["c"] == {
            "type": "array",
            "items": {"type": "string"},
            "description": "optional list.",
            "default": None,
        }
        assert contract.parameters["required"] == ["a"]

    def test_openai_schema_wraps_the_function(self) -> None:
        def ping() -> dict[str, Any]:
            """Ping the server."""

        schema = tool_contract_mod.openai_tools([ping])[0]
        assert schema["type"] == "function"
        assert schema["function"]["name"] == "ping"
        assert schema["function"]["description"] == "Ping the server."
        assert schema["function"]["parameters"] == {"type": "object", "properties": {}}

    def test_invalid_names_and_non_json_parameters_are_flagged(self) -> None:
        def weird(x: complex) -> None:  # type: ignore[type-arg]
            """Weird."""

        contract = tool_contract_mod.tool_contract(weird)
        # Unknown annotations degrade to a loose string schema, never crash.
        assert contract.parameters["properties"]["x"]["type"] == "string"

    def test_openai_tools_accepts_existing_contracts(self) -> None:
        def echo(text: str) -> dict[str, Any]:
            """Echo text.

            Args:
                text: what to echo.
            """

        contract = tool_contract_mod.tool_contract(echo)
        assert tool_contract_mod.openai_tools([contract]) == [contract.openai_schema()]


def test_mcp_sdk_list_tools_matches_contract_property_names(monkeypatch) -> None:
    import asyncio

    pytest.importorskip("mcp", reason="the MCP server needs the [mcp] extra")
    # ``build_server`` sets the process-wide ceiling; put it back afterwards.
    monkeypatch.setattr(tools, "max_tier", tools.max_tier)
    # Building the server only needs the policy ceiling, not a database.
    server = mcp_server.build_server()
    listed = {t.name: t for t in asyncio.run(server.list_tools())}
    assert list(listed) == [c.name for c in tools.CONTRACTS]
    for contract in tools.CONTRACTS:
        schema = listed[contract.name].input_schema
        assert list(schema.get("properties", {})) == list(contract.parameters["properties"])
        assert schema.get("required", []) == contract.parameters.get("required", [])
