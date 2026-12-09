import math

SKILL_CONTRACT = {
    "inputs": {
        "weight_kg": {"type": "number", "unit": "kg", "semantic": "weight"},
        "order_amount": {"type": "number", "unit": "CNY", "semantic": "order_amount"},
        "base_weight": {"type": "number", "unit": "kg", "semantic": "base_weight"},
        "base_fee": {"type": "number", "unit": "CNY", "semantic": "base_fee"},
        "extra_rate": {"type": "number", "unit": "CNY/kg", "semantic": "extra_rate"},
        "waiver_threshold": {"type": "number", "unit": "CNY", "semantic": "threshold"},
        "waiver_negated": {"type": "boolean", "semantic": "waiver_polarity"},
    },
    "outputs": {
        "shipping_fee": {"type": "number", "unit": "CNY", "semantic": "freight"},
        "waived": {"type": "boolean", "semantic": "waiver_applied"},
    },
}


def execute_skill(payload, context=None):
    w = float(payload["weight_kg"])
    amt = float(payload.get("order_amount", 0.0))
    bw = float(payload.get("base_weight", 1.0))
    bf = float(payload.get("base_fee", 8.0))
    er = float(payload.get("extra_rate", 3.0))
    thresh = payload.get("waiver_threshold")
    negated = bool(payload.get("waiver_negated", False))

    extra_kg = max(0.0, math.ceil(w - bw))
    fee = round(bf + extra_kg * er, 2)
    waived = False
    if not negated and thresh is not None and amt >= float(thresh):
        fee = 0.0
        waived = True
    return {"shipping_fee": fee, "waived": waived}
