"""Layer 0 Primitives, Contracts, and Deterministic Serialization Helpers."""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from enum import Enum
import hashlib
import json
from typing import Any, Literal, Optional


class BallType(str, Enum):
    SKILL = "SKILL"
    DATA = "DATA"
    REDLINE = "REDLINE"
    CANDIDATE = "CANDIDATE"
    ENDOSPORE = "ENDOSPORE"
    PROMPT_TEMPLATE = "PROMPT_TEMPLATE"


class CellState(str, Enum):
    DORMANT = "DORMANT"
    SENSING = "SENSING"
    EXPRESSION = "EXPRESSION"
    ENDOSPORE_HALT = "ENDOSPORE_HALT"
    QUORUM_WAIT = "QUORUM_WAIT"
    FISSION = "FISSION"
    CONJUGATION = "CONJUGATION"
    APOPTOSIS = "APOPTOSIS"


@dataclass(frozen=True)
class PlasmidBall:
    ball_id: str
    ball_type: BallType
    role_views: tuple[str, ...]
    holder_slots: tuple[str, ...]
    payload: Any
    version: int = 1
    status: str = "ACTIVE"
    redline_keywords: tuple[str, ...] = ()
    in_ports: tuple[str, ...] = ()
    out_ports: tuple[str, ...] = ()
    rule_polarity: Optional[str] = None


@dataclass
class UnitSlot:
    slot_id: str
    role_view: str
    owner_user_id: str
    native_ball_ids: set[str] = field(default_factory=set)
    borrowed_ttls: dict[str, float] = field(default_factory=dict)
    epoch_ver: int = 1
    active: bool = True


@dataclass(frozen=True)
class LineItem:
    row_id: str
    qty: Decimal
    unit_price: Optional[Decimal] = None
    line_amount: Optional[Decimal] = None
    pricing_mode: Literal["UNIT_PRICE", "LUMP_SUM"] = "UNIT_PRICE"
    line_discount: Decimal = Decimal("0")
    lump_sum: Optional[Decimal] = None
    tier_adjustment: Decimal = Decimal("0")


@dataclass(frozen=True)
class FrozenContract:
    clear: bool
    expected_rows: tuple[str, ...]
    observed_rows: tuple[str, ...]
    output_fields: tuple[str, ...]
    permitted_fields: tuple[str, ...]
    evidence_refs: tuple[str, ...]
    line_items: tuple[LineItem, ...] = ()
    order_discount: Decimal = Decimal("0")
    shipping: Decimal = Decimal("0")
    tax: Decimal = Decimal("0")
    source_total: Optional[Decimal] = None
    source_lineage_id: Optional[str] = None
    case_epoch: int = 1
    may_send: bool = False
    destination_changed: bool = False
    currency: str = "CNY"


def normalize_decimal(val: Any) -> Optional[Decimal]:
    if type(val) is bool or val is None:
        return None
    if isinstance(val, Decimal):
        return val if val.is_finite() else None
    if isinstance(val, (int, float)):
        try:
            d = Decimal(str(val))
            return d if d.is_finite() else None
        except InvalidOperation:
            return None
    if isinstance(val, str):
        cleaned = val.strip()
        if not cleaned:
            return None
        try:
            d = Decimal(cleaned)
            return d if d.is_finite() else None
        except InvalidOperation:
            return None
    return None


def _json_default(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, set):
        return sorted(obj)
    raise TypeError(f"Unsupported type for canonical JSON: {type(obj).__name__}")


def canonical_json_hash(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=_json_default)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
