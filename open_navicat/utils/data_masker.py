"""Data masking utility — replaces sensitive data before sending to LLM."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

MaskRules = dict[str, Callable[[str], str]]


def mask_row(row: list[Any], columns: list[str]) -> list[Any]:
    """Mask sensitive values in a single row based on column name heuristics.

    Masking never raises: a column the heuristics cannot handle is passed
    through, because one bad cell must not fail the whole result batch.
    """
    masked: list[Any] = []
    rules = _get_plugin_mask_rules()
    for col, val in zip(columns, row):
        if val is None:
            masked.append(None)
            continue
        col_lower = col.lower()
        try:
            if isinstance(val, str):
                val = _mask_string(val, col_lower, rules)
            elif isinstance(val, int) and not isinstance(val, bool):
                # Booleans are ints in Python but not numbers a masker should
                # rewrite as digits (``True`` became "xxxx" in phone columns).
                val = _mask_int(val, col_lower)
        except Exception:  # noqa: BLE001 - never let masking drop the row
            pass
        masked.append(val)
    return masked


def _get_plugin_mask_rules() -> MaskRules:
    try:
        from open_navicat.plugin.manager import plugin_manager

        return plugin_manager.get_mask_rules()
    except ImportError:
        return {}


def _mask_string(val: str, col: str, rules: MaskRules | None = None) -> str:
    # Check plugin rules first
    for pattern, handler in (rules if rules is not None else _get_plugin_mask_rules()).items():
        if pattern in col:
            try:
                return handler(val)
            except Exception:
                continue
    if "email" in col or "mail" in col:
        return re.sub(r"[^@\s]+@[^@\s]+\.[^@\s]+", "redacted@example.com", val)
    if "phone" in col or "mobile" in col or "tel" in col or "fax" in col:
        return re.sub(r"\d", "x", val)
    if "name" in col or "username" in col or "login" in col:
        if not val:
            return val
        if len(val) <= 2:
            return val[0] + "*"
        return val[0] + "*" * (len(val) - 2) + val[-1]
    if "password" in col or "secret" in col or "token" in col or "key" in col:
        return "****"
    if "address" in col or "street" in col or "city" in col:
        return "[redacted]"
    return val


def _mask_int(val: int, col: str) -> int | str:
    """Mask a numeric value.

    The masked form is a *string*: building it with ``int(...)`` raised
    ``ValueError`` and took the whole MCP / AI result batch down with it.
    """
    if col in ("id", "user_id", "customer_id", "account_id", "employee_id"):
        return val
    digits = str(val)
    if "phone" in col or "mobile" in col or "tel" in col or "fax" in col:
        return "x" * len(digits)
    if "credit" in col or "card" in col or "cvv" in col or "cvc" in col:
        return "x" if len(digits) <= 1 else digits[:1] + "x" * (len(digits) - 1)
    if "ssn" in col or "social" in col or "tax" in col:
        return "x" if len(digits) <= 1 else digits[0] + "x" * (len(digits) - 1)
    return val
