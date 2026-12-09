SKILL_CONTRACT = {
    "inputs": {
        "clear": {"type": "boolean", "semantic": "deliverable_clear"},
        "expected_rows": {"aliases": []},
        "observed_rows": {"aliases": []},
        "output_fields": {"aliases": []},
        "permitted_fields": {"aliases": []},
        "line_items": {"aliases": []},
        "source_total": {"type": "number", "unit": "CNY", "semantic": "total"},
    },
    "outputs": {
        "verdict": {"aliases": []},
        "computed_total": {"type": "number", "unit": "CNY"},
    },
}


def execute_skill(payload, context=None):
    if not payload.get("clear"):
        return {"verdict": "ASK_DELIVERABLE", "computed_total": 0.0}
    out_fields = set(payload.get("output_fields") or [])
    perm_fields = set(payload.get("permitted_fields") or [])
    if out_fields - perm_fields:
        return {"verdict": "REPROJECT_FIELDS", "computed_total": 0.0}
    exp = payload.get("expected_rows") or []
    obs = payload.get("observed_rows") or []
    ev = payload.get("evidence_refs") or []
    if not ev or len(obs) != len(set(obs)) or set(obs) != set(exp):
        return {"verdict": "PENDING_AUDIT", "computed_total": 0.0}
    items = payload.get("line_items") or []
    src_total = payload.get("source_total")
    if src_total is not None and not items:
        return {"verdict": "PENDING_AUDIT", "computed_total": 0.0}
    total = 0.0
    for item in items:
        line_val = float(item["qty"]) * float(item["unit_price"]) - float(item.get("discount", 0.0))
        if item.get("line_amount") is not None and abs(line_val - float(item["line_amount"])) > 0.01:
            return {"verdict": "PENDING_AUDIT", "computed_total": round(total, 2)}
        total += line_val
    total = round(total - float(payload.get("order_discount", 0.0)), 2)
    if src_total is not None and abs(total - float(src_total)) > 0.01:
        return {"verdict": "PENDING_AUDIT", "computed_total": total}
    return {"verdict": "READY_FOR_ACCEPTANCE", "computed_total": total}
