"""Field contracts used for handoffs and independent skill validation."""
from decimal import Decimal, InvalidOperation
import math
from typing import Any


_NUMERIC_TYPES = {
    "int": "integer",
    "integer": "integer",
    "float": "number",
    "number": "number",
    "decimal": "decimal",
    "bool": "boolean",
    "boolean": "boolean",
}
GENERIC_PORT_FIELDS = frozenset({"result", "value", "status", "output", "id"})


def indicates_skill_failure(value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    return (str(value.get("status", "")).strip().lower() in {"error", "failed", "rejected", "blocked", "failure"}
            or value.get("ok") is False or value.get("success") is False)


def numeric_port_type(spec: Any) -> str | None:
    if not isinstance(spec, dict):
        return None
    kind = spec.get("type")
    mapped = _NUMERIC_TYPES.get(kind) if isinstance(kind, str) else None
    if mapped is None:
        return None
    if mapped != "boolean" and (not isinstance(spec.get("unit"), str) or not spec["unit"].strip()):
        return None
    if "unit" in spec and (not isinstance(spec.get("unit"), str) or not spec["unit"].strip()):
        return None
    if "semantic" in spec and (not isinstance(spec["semantic"], str) or not spec["semantic"].strip()):
        return None
    return mapped


def compatible_ports(source: Any, target: Any) -> bool:
    kind = numeric_port_type(source)
    required = numeric_port_type(target)
    if not (kind and required):
        return False
    if source.get("unit") != target.get("unit") or source.get("semantic") != target.get("semantic"):
        return False
    if kind == "boolean" or required == "boolean":
        return kind == required
    if kind == required:
        return True
    if required == "number":
        return kind in {"integer", "number", "decimal"}
    if required == "decimal":
        return kind == "integer"
    return False


def valid_port_value(value: Any, spec: Any) -> bool:
    kind = numeric_port_type(spec)
    if kind is None:
        return False
    if kind == "boolean":
        return type(value) is bool
    if type(value) is bool:
        return False
    allow_negative = bool(spec.get("allow_negative", False))
    if kind == "decimal":
        try:
            dec = value if isinstance(value, Decimal) else Decimal(str(value)) if type(value) in (int, float) else None
        except InvalidOperation:
            return False
        if dec is None or not dec.is_finite():
            return False
        return allow_negative or dec >= Decimal("0")
    if type(value) not in (float, int):
        return False
    if not allow_negative and value < 0:
        return False
    try:
        return math.isfinite(value) and (kind != "integer" or type(value) is int)
    except OverflowError:
        return False
