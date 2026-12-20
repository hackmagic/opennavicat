"""One tool contract, shared by every tool-facing surface.

The MCP server (protocol schema), the OpenAI-compatible function-calling
payload the AI agent sends, and the documentation generator all describe the
same callable.  Deriving the JSON Schema from the function signature and
docstring here means those three can never drift apart: adding a parameter to a
tool updates its MCP schema, its OpenAI function schema and its docs at once.

No third-party dependency is involved — the schema dialect is the small subset
of JSON Schema both MCP and OpenAI accept (``object`` with typed scalar/array
properties and ``required``).
"""

from __future__ import annotations

import inspect
import json
import re
import types
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Union, get_args, get_origin, get_type_hints

__all__ = [
    "ToolContract",
    "contract_errors",
    "openai_tools",
    "tool_contract",
    "tool_contracts",
]

_JSON_TYPES: dict[Any, str] = {
    str: "string",
    bool: "boolean",
    int: "integer",
    float: "number",
    dict: "object",
    list: "array",
}

_ARGS_HEADING = re.compile(r"^(Args|Arguments|Parameters):$")
_ENDS_ARGS = re.compile(r"^(Returns|Return|Raises|Yields|Examples?|Notes?):$")


def _split_docstring(doc: str) -> tuple[str, dict[str, str]]:
    """Split a docstring into its summary text and ``Args:`` descriptions."""
    text = inspect.cleandoc(doc or "")
    if not text:
        return "", {}
    description: list[str] = []
    arg_docs: dict[str, str] = {}
    in_args = False
    current: str | None = None
    for line in text.splitlines():
        stripped = line.strip()
        indent = len(line) - len(line.lstrip())
        if _ARGS_HEADING.match(stripped):
            in_args = True
            current = None
            continue
        if _ENDS_ARGS.match(stripped):
            in_args = False
            current = None
            continue
        if in_args:
            # ``name: text`` starts a new argument at the first indentation
            # level; deeper-indented lines continue the previous one.
            match = re.match(r"^([A-Za-z_]\w*)\s*(?:\([^)]*\))?\s*:\s*(.*)$", stripped)
            if match and indent <= 4:
                current = match.group(1)
                arg_docs[current] = match.group(2).strip()
            elif current and stripped:
                arg_docs[current] = f"{arg_docs[current]} {stripped}".strip()
            continue
        if stripped:
            description.append(stripped)
        elif description:
            description.append("")
    return "\n".join(description).strip(), {k: v for k, v in arg_docs.items() if v}


def _schema_for_type(annotation: Any) -> tuple[dict[str, Any], bool]:
    """Return ``(json_schema, nullable)`` for one Python annotation."""
    if annotation is inspect.Parameter.empty or annotation is Any:
        return {}, False
    if isinstance(annotation, str):
        # ``from __future__ import annotations`` + a type ``get_type_hints``
        # could not resolve.  Match the primitive spellings we understand.
        simple = {
            "str": "string",
            "int": "integer",
            "float": "number",
            "bool": "boolean",
            "dict": "object",
            "list": "array",
        }.get(annotation)
        return ({"type": simple} if simple else {}), annotation.endswith("| None")

    origin = get_origin(annotation)
    if origin in (Union, types.UnionType):
        args = get_args(annotation)
        non_none = [a for a in args if a is not type(None)]
        nullable = len(non_none) != len(args)
        if len(non_none) == 1:
            schema, _ = _schema_for_type(non_none[0])
            return schema, nullable
        return {}, nullable
    if origin in (list, tuple, set, frozenset):
        args = get_args(annotation)
        array_schema: dict[str, Any] = {"type": "array"}
        if args:
            item, _ = _schema_for_type(args[0])
            if item:
                array_schema["items"] = item
        return array_schema, False
    if origin is dict:
        return {"type": "object"}, False
    if annotation is type(None):
        return {"type": "null"}, True
    simple = _JSON_TYPES.get(annotation)
    if simple:
        return {"type": simple}, False
    return {}, False


@dataclass(frozen=True)
class ToolContract:
    """The callable's public surface: name, prose and JSON Schema."""

    name: str
    description: str
    parameters: dict[str, Any] = field(default_factory=dict)
    handler: Callable[..., Any] | None = field(default=None, repr=False, compare=False)

    def openai_schema(self) -> dict[str, Any]:
        """The ``tools`` entry an OpenAI-compatible chat completion takes."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
        }


def tool_contract(
    func: Callable[..., Any],
    *,
    name: str | None = None,
    description: str | None = None,
) -> ToolContract:
    """Build a :class:`ToolContract` from a callable's signature and docstring."""
    signature = inspect.signature(func)
    try:
        hints = get_type_hints(func)
    except Exception:  # noqa: BLE001 - unresolved forward ref: fall back to raw annotation
        hints = {}
    doc_description, arg_docs = _split_docstring(getattr(func, "__doc__", "") or "")
    properties: dict[str, Any] = {}
    required: list[str] = []
    for param_name, param in signature.parameters.items():
        if param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
            continue
        annotation = hints.get(param_name, param.annotation)
        schema, nullable = _schema_for_type(annotation)
        if not schema:
            schema = {"type": "string"}
        if param_name in arg_docs:
            schema["description"] = arg_docs[param_name]
        if param.default is not inspect.Parameter.empty:
            if param.default is None:
                nullable = True
            if (
                isinstance(param.default, (str, int, float, bool, list, dict))
                or param.default is None
            ):
                schema["default"] = param.default
        properties[param_name] = schema
        if param.default is inspect.Parameter.empty and not nullable:
            required.append(param_name)

    parameters: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        parameters["required"] = required
    tool_name: str = name or str(getattr(func, "__name__", "") or "")
    summary = (description if description is not None else doc_description).strip()
    return ToolContract(
        name=tool_name,
        description=summary,
        parameters=parameters,
        handler=func,
    )


def tool_contracts(funcs: Iterable[Callable[..., Any]]) -> list[ToolContract]:
    """Contracts for a sequence of tool functions, in order."""
    return [tool_contract(func) for func in funcs]


def openai_tools(funcs: Iterable[Callable[..., Any] | ToolContract]) -> list[dict[str, Any]]:
    """OpenAI function-calling schemas for functions or pre-built contracts."""
    out: list[dict[str, Any]] = []
    for item in funcs:
        contract = item if isinstance(item, ToolContract) else tool_contract(item)
        out.append(contract.openai_schema())
    return out


def contract_errors(contract: ToolContract) -> list[str]:
    """Validate a contract, returning human-readable problems (empty = valid)."""
    problems: list[str] = []
    if not contract.name or not contract.name.replace("_", "").isalnum():
        problems.append(f"invalid tool name {contract.name!r}")
    if not contract.description:
        problems.append(f"{contract.name or '?'}: empty description")
    try:
        json.dumps(contract.parameters)
    except (TypeError, ValueError) as exc:
        problems.append(f"{contract.name}: parameters not JSON-serialisable ({exc})")
        return problems
    if contract.parameters.get("type") != "object":
        problems.append(f"{contract.name}: parameters must be an object schema")
    properties = contract.parameters.get("properties")
    if not isinstance(properties, dict):
        problems.append(f"{contract.name}: parameters.properties must be an object")
        properties = {}
    required = contract.parameters.get("required", [])
    if not isinstance(required, list):
        problems.append(f"{contract.name}: parameters.required must be a list")
        required = []
    for name in required:
        if name not in properties:
            problems.append(f"{contract.name}: required parameter {name!r} is not declared")
    for pname, schema in properties.items():
        if not isinstance(schema, dict):
            problems.append(f"{contract.name}.{pname}: schema must be an object")
            continue
        ptype = schema.get("type")
        if ptype is not None and ptype not in {
            "string",
            "integer",
            "number",
            "boolean",
            "object",
            "array",
            "null",
        }:
            problems.append(f"{contract.name}.{pname}: unsupported JSON type {ptype!r}")
    return problems
