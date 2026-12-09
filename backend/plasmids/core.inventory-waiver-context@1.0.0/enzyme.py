SKILL_CONTRACT = {
    "inputs": {
        "sku": {"aliases": []},
        "order_amount": {"type": "number", "unit": "CNY", "semantic": "order_amount"},
        "expedite_fee": {"type": "number", "unit": "CNY", "semantic": "expedite_fee"},
    },
    "outputs": {
        "expedite_waived": {"type": "boolean", "semantic": "waiver"},
        "rebate_amount": {"type": "number", "unit": "CNY", "semantic": "rebate"},
        "net_payable": {"type": "number", "unit": "CNY", "semantic": "payable"},
    },
}

SKILL_DATA_REQUIREMENTS = {"views": ["inventory_summary", "ticket_stats"]}


def execute_skill(payload, context=None):
    ctx = context or {}
    views = ctx.get("views") or {}
    inv_rows = views.get("inventory_summary") or []
    t_stats = views.get("ticket_stats") or {}

    target_sku = str(payload.get("sku") or "").strip()
    stock_tons = 0.0
    for row in inv_rows:
        if str(row.get("sku", "")).strip() == target_sku:
            stock_tons = float(row.get("stock_tons", 0.0))
            break

    return_rate = float(t_stats.get("return_rate", 1.0)) if t_stats else 1.0
    order_amt = float(payload["order_amount"])
    exp_fee = float(payload.get("expedite_fee", 80.0))

    waived = stock_tons >= 5.0 and return_rate <= 0.05
    charged_exp = 0.0 if waived else exp_fee
    rebate = round(order_amt * 0.02, 2) if (order_amt >= 5000.0 and return_rate <= 0.05) else 0.0
    net = round(order_amt + charged_exp - rebate, 2)
    return {
        "expedite_waived": waived,
        "rebate_amount": rebate,
        "net_payable": net,
    }
