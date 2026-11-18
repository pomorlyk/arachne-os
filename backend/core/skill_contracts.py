"""Numeric field contracts used for handoffs and independent skill validation."""
import math
from typing import Any


_NUMERIC_TYPES = {"int": "integer", "integer": "integer", "float": "number", "number": "number"}
GENERIC_PORT_FIELDS = frozenset({"result", "value", "status", "output", "id"})


def indicates_skill_failure(value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    return (str(value.get("status", "")).strip().lower() in {"error", "failed", "rejected", "blocked", "failure"}
            or value.get("ok") is False or value.get("success") is False)


def numeric_port_type(spec: Any) -> str | None:
    if not isinstance(spec, dict) or not isinstance(spec.get("unit"), str) or not spec["unit"].strip():
        return None
    kind = spec.get("type")
    if "semantic" in spec and (not isinstance(spec["semantic"], str) or not spec["semantic"].strip()):
        return None
    return _NUMERIC_TYPES.get(kind) if isinstance(kind, str) else None


def compatible_ports(source: Any, target: Any) -> bool:
    kind = numeric_port_type(source)
    required = numeric_port_type(target)
    return bool(kind and required and source["unit"] == target["unit"]
                and source.get("semantic") == target.get("semantic")
                and (kind == required or required == "number"))


def valid_port_value(value: Any, spec: Any) -> bool:
    kind = numeric_port_type(spec)
    if kind is None or type(value) not in (float, int) or value < 0:
        return False
    try:
        return math.isfinite(value) and (kind != "integer" or type(value) is int)
    except OverflowError:
        return False
