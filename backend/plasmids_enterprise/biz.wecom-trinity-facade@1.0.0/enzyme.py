import re

SKILL_CONTRACT = {
    "inputs": {
        "text": {"aliases": []},
        "chat_type": {"aliases": []},
        "sender_role": {"aliases": []},
    },
    "outputs": {
        "facade_bot": {"aliases": []},
        "sanitized_text": {"aliases": []},
        "pii_redacted": {"type": "boolean", "semantic": "pii_masked"},
    },
}

SKILL_DATA_REQUIREMENTS = {"views": []}


def execute_skill(payload, context=None):
    raw = str(payload.get("text") or "").strip()
    chat_type = str(payload.get("chat_type") or "SINGLE").strip().upper()
    role = str(payload.get("sender_role") or "employee").strip().lower()

    redacted = False

    def _mask_phone(m):
        nonlocal redacted
        redacted = True
        s = m.group(0)
        return s[:3] + "****" + s[-4:]

    def _mask_idcard(m):
        nonlocal redacted
        redacted = True
        s = m.group(0)
        return s[:4] + "**********" + s[-4:]

    cleaned = re.sub(r"(?<!\d)1[3-9]\d{9}(?!\d)", _mask_phone, raw)
    cleaned = re.sub(r"(?<!\d)\d{17}[\dXx](?!\d)", _mask_idcard, cleaned)

    if any(k in cleaned for k in ("审计", "合规", "红线", "回滚", "audit", "worm")):
        facade = "AUDIT"
    elif role in {"leader", "manager", "boss"} and any(k in cleaned for k in ("审批", "特批", "驳回", "approve", "govern")):
        facade = "GOVERNANCE"
    elif chat_type == "GROUP" and any(k in cleaned for k in ("审批", "特批")):
        facade = "GOVERNANCE"
    else:
        facade = "COPILOT"
    return {"facade_bot": facade, "sanitized_text": cleaned, "pii_redacted": redacted}
