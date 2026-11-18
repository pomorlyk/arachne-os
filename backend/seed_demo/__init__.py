from __future__ import annotations

from pathlib import Path


SEED_SKILL_SCRIPTS: dict[str, str] = {
    "skill_ball_order_checklist.py": '''from decimal import Decimal, ROUND_HALF_UP


def execute_skill(payload: dict) -> dict:
    """大客户询价导单校验与标准金额核算算子 (Cleanroom Verified)"""
    raw_qty = payload.get("quantity", payload.get("qty", 1))
    raw_price = payload.get("unit_price", payload.get("price", 0))
    raw_disc = payload.get("discount_rate", 1.0)
    if isinstance(raw_qty, bool) or isinstance(raw_price, bool) or isinstance(raw_disc, bool):
        raise ValueError("Invalid boolean numeric field")
    qty = Decimal(str(0 if raw_qty is None else raw_qty))
    unit_price = Decimal(str(0 if raw_price is None else raw_price))
    discount = Decimal(str(1.0 if raw_disc is None else raw_disc))
    if qty < 0 or unit_price < 0 or discount < 0:
        raise ValueError("Numeric inputs must be non-negative")
    if discount > Decimal("1"):
        discount = discount / Decimal("10")
    order_amount = (qty * unit_price * discount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    missing = []
    if qty <= 0:
        missing.append("quantity")
    if unit_price < 0:
        missing.append("unit_price")
    return {
        "status": "ok",
        "result": float(order_amount),
        "order_amount": float(order_amount),
        "ready_for_lock": len(missing) == 0,
        "missing_fields": missing,
    }
''',
    "skill_ball_wms_wave_lock.py": '''from decimal import Decimal, ROUND_HALF_UP


def execute_skill(payload: dict) -> dict:
    """多仓波次拣货、安全库存水位与缺口锁库核算算子 (Cleanroom Verified)"""
    raw_qty = payload.get("quantity", payload.get("qty", 0))
    raw_stock = payload.get("available_stock", payload.get("current_stock", 0))
    raw_daily = payload.get("daily_sales", 18)
    raw_lead = payload.get("lead_time_days", payload.get("lead_days", 7))
    for v in (raw_qty, raw_stock, raw_daily, raw_lead):
        if isinstance(v, bool):
            raise ValueError("Invalid boolean numeric field")
    qty = Decimal(str(0 if raw_qty is None else raw_qty))
    stock = Decimal(str(0 if raw_stock is None else raw_stock))
    daily_sales = Decimal(str(18 if raw_daily is None else raw_daily))
    lead_days = Decimal(str(7 if raw_lead is None else raw_lead))
    if qty < 0 or stock < 0 or daily_sales < 0 or lead_days < 0:
        raise ValueError("Numeric inputs must be non-negative")

    safety_stock = (daily_sales * lead_days * Decimal("1.5")).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    transfer_qty = max(Decimal("0.00"), qty - stock).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    replenish_gap = max(Decimal("0.00"), safety_stock - stock).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    return {
        "status": "ok",
        "result": float(transfer_qty),
        "safety_stock": float(safety_stock),
        "transfer_qty": float(transfer_qty),
        "replenish_gap": float(replenish_gap),
        "needs_replenish": bool(stock < safety_stock),
    }
''',
    "skill_ball_qa_aql_inspect.py": '''import math


def execute_skill(payload: dict) -> dict:
    """出厂批次 AQL 2.5 抽检放行判定算子 (Cleanroom Verified)"""
    raw_batch = payload.get("quantity", payload.get("batch_size", 100))
    raw_defects = payload.get("defect_count", 0)
    if isinstance(raw_batch, bool) or isinstance(raw_defects, bool):
        raise ValueError("Invalid boolean numeric field")
    batch_size = float(0 if raw_batch is None else raw_batch)
    defects = float(0 if raw_defects is None else raw_defects)
    if not math.isfinite(batch_size) or not math.isfinite(defects) or batch_size < 0 or defects < 0:
        raise ValueError("Inputs must be finite and non-negative")
    sample_size = max(1, min(int(math.ceil(batch_size)), max(8, int(math.ceil(batch_size * 0.1))))) if batch_size > 0 else 1
    max_allowed = max(0, int(math.floor(sample_size * 0.025)))
    approved = defects <= max_allowed
    return {
        "status": "ok",
        "result": 1.0 if approved else 0.0,
        "qa_approved": approved,
        "sample_size": sample_size,
        "max_allowed_defects": max_allowed,
    }
''',
}


def materialize_seed_skill_scripts(sandbox_dir: Path) -> None:
    """Ensure built-in seed SKILL python scripts exist in sandbox_dir."""
    sandbox_dir.mkdir(parents=True, exist_ok=True)
    for filename, code in SEED_SKILL_SCRIPTS.items():
        target = sandbox_dir / filename
        if not target.exists():
            target.write_text(code, encoding="utf-8")


def ensure_seed_skill_script(executable_code_path: str | None, sandbox_dir: Path) -> None:
    """Materialize a single seed SKILL script into sandbox_dir if missing."""
    if not executable_code_path:
        return
    name = Path(executable_code_path).name
    if name in SEED_SKILL_SCRIPTS:
        sandbox_dir.mkdir(parents=True, exist_ok=True)
        target = sandbox_dir / name
        if not target.exists():
            target.write_text(SEED_SKILL_SCRIPTS[name], encoding="utf-8")
