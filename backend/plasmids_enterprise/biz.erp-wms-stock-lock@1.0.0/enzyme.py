SKILL_CONTRACT = {
    "inputs": {
        "sku": {"aliases": []},
        "requested_qty": {"type": "number", "unit": "unit", "semantic": "requested_qty"},
        "safety_buffer": {"type": "number", "unit": "unit", "semantic": "safety_buffer"},
    },
    "outputs": {
        "can_lock": {"type": "boolean", "semantic": "lock_allowed"},
        "lock_qty": {"type": "number", "unit": "unit", "semantic": "lock_qty"},
        "shortage_qty": {"type": "number", "unit": "unit", "semantic": "shortage_qty"},
        "action": {"aliases": []},
    },
}

SKILL_DATA_REQUIREMENTS = {"views": ["inventory_summary"]}


def execute_skill(payload, context=None):
    ctx = context or {}
    rows = (ctx.get("views") or {}).get("inventory_summary") or []
    sku = str(payload.get("sku") or "").strip()
    available = 0.0
    for row in rows:
        if str(row.get("sku") or "").strip() == sku:
            available = float(row.get("stock_tons", row.get("available_qty", 0.0)))
            break

    req_qty = float(payload["requested_qty"])
    safety = float(payload.get("safety_buffer", 0.0))
    usable = max(0.0, round(available - safety, 4))
    if req_qty <= 0.0:
        return {"can_lock": False, "lock_qty": 0.0, "shortage_qty": 0.0, "action": "INVALID_QTY"}
    if usable >= req_qty:
        return {"can_lock": True, "lock_qty": round(req_qty, 4), "shortage_qty": 0.0, "action": "LOCK_IMMEDIATE"}
    shortage = round(req_qty - usable, 4)
    return {"can_lock": False, "lock_qty": 0.0, "shortage_qty": shortage, "action": "REPLENISH_HOLD"}
