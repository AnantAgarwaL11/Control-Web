"""Helpers for MCP tool schemas and LLM tool-call argument coercion."""

from __future__ import annotations

from typing import Any


def coerce_tool_args(args: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    """Fix common LLM mistakes e.g. includeSnapshot: \"false\" instead of false."""
    if not args or not schema:
        return args
    props = schema.get("properties") or {}
    out = dict(args)
    for key, val in list(args.items()):
        prop = props.get(key)
        if not isinstance(prop, dict):
            continue
        expected = prop.get("type")
        if isinstance(expected, list):
            non_null = [t for t in expected if t != "null"]
            expected = non_null[0] if non_null else None
        if expected == "boolean" and isinstance(val, str):
            low = val.strip().lower()
            if low in ("true", "1", "yes"):
                out[key] = True
            elif low in ("false", "0", "no"):
                out[key] = False
        elif expected == "integer" and isinstance(val, str) and val.strip().isdigit():
            out[key] = int(val.strip())
        elif expected == "number" and isinstance(val, str):
            try:
                out[key] = float(val.strip())
            except ValueError:
                pass
    return out
