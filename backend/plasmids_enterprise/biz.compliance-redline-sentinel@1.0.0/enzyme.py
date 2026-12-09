import re

SKILL_CONTRACT = {
    "inputs": {
        "text": {"aliases": []},
        "legal_seal_no": {"aliases": []},
    },
    "outputs": {
        "high_voltage": {"type": "boolean", "semantic": "high_voltage_triggered"},
        "categories": {"aliases": []},
        "seal_valid": {"type": "boolean", "semantic": "legal_seal_valid"},
        "gate_action": {"aliases": []},
    },
}

SKILL_DATA_REQUIREMENTS = {"views": []}


def execute_skill(payload, context=None):
    text = str(payload.get("text") or "").strip()
    seal = str(payload.get("legal_seal_no") or "").strip()
    categories = []

    if any(k in text for k in ("特批", "破价", "低价", "底价", "折")):
        categories.append("PRICE_OVERRIDE")
    if any(k in text for k in ("赔款", "赔偿", "补偿", "赔付", "罚金")):
        categories.append("COMPENSATION")
    if any(k in text for k in ("违约", "免责", "法律", "协议", "担保", "无限责任")):
        categories.append("LEGAL_COMMITMENT")
    if any(k in text for k in ("调岗", "离职", "薪资", "人事", "解约")):
        categories.append("HR_CHANGE")

    high_voltage = len(categories) > 0
    seal_valid = bool(re.match(r"^LEG-[A-Za-z0-9_-]{3,}$", seal))
    if not high_voltage:
        action = "PASS_STANDARD"
    elif "LEGAL_COMMITMENT" in categories and not seal_valid:
        action = "SUSPEND_FOR_LEGAL_SEAL"
    else:
        action = "ESCALATE_BLACKBOX"

    return {
        "high_voltage": high_voltage,
        "categories": categories,
        "seal_valid": seal_valid,
        "gate_action": action,
    }
