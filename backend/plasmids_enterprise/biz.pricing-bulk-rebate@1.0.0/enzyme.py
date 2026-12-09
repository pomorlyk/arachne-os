from decimal import Decimal

SKILL_CONTRACT = {
    "inputs": {
        "qty": {"type": "number", "unit": "unit", "semantic": "order_qty"},
        "unit_price": {"type": "number", "unit": "CNY/unit", "semantic": "unit_price"},
        "tier_qty": {"type": "number", "unit": "unit", "semantic": "tier_threshold"},
        "rebate_rate": {"type": "number", "unit": "ratio", "semantic": "rebate_rate"},
        "rebate_excluded": {"type": "boolean", "semantic": "rebate_polarity"},
    },
    "outputs": {
        "gross_amount": {"type": "number", "unit": "CNY", "semantic": "gross_amount"},
        "rebate_amount": {"type": "number", "unit": "CNY", "semantic": "rebate_amount"},
        "net_amount": {"type": "number", "unit": "CNY", "semantic": "net_amount"},
        "rebate_applied": {"type": "boolean", "semantic": "rebate_applied"},
    },
}

SKILL_DATA_REQUIREMENTS = {"views": []}


def execute_skill(payload, context=None):
    qty = Decimal(str(payload["qty"]))
    unit_price = Decimal(str(payload["unit_price"]))
    tier_qty = Decimal(str(payload.get("tier_qty", 10)))
    rate = Decimal(str(payload.get("rebate_rate", "0.05")))
    excluded = bool(payload.get("rebate_excluded", False))

    gross = (qty * unit_price).quantize(Decimal("0.01"))
    applied = (not excluded) and (qty >= tier_qty) and (rate > Decimal("0"))
    rebate = (gross * rate).quantize(Decimal("0.01")) if applied else Decimal("0.00")
    net = (gross - rebate).quantize(Decimal("0.01"))
    return {
        "gross_amount": float(gross),
        "rebate_amount": float(rebate),
        "net_amount": float(net),
        "rebate_applied": applied,
    }
