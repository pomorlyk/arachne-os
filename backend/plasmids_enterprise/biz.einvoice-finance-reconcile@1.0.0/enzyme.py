from decimal import Decimal, InvalidOperation
import re

SKILL_CONTRACT = {
    "inputs": {
        "invoice_number": {"aliases": []},
        "approved_amount": {"type": "number", "unit": "CNY", "semantic": "approved_amount"},
        "net_amount": {"type": "number", "unit": "CNY", "semantic": "net_amount"},
        "tax_amount": {"type": "number", "unit": "CNY", "semantic": "tax_amount"},
        "billed_amount": {"type": "number", "unit": "CNY", "semantic": "billed_amount"},
    },
    "outputs": {
        "reconciled": {"type": "boolean", "semantic": "einvoice_valid"},
        "invoice_format": {"aliases": []},
        "diff_amount": {"type": "number", "unit": "CNY", "semantic": "diff_amount"},
        "reason": {"aliases": []},
    },
}

SKILL_DATA_REQUIREMENTS = {"views": []}


def execute_skill(payload, context=None):
    inv_no = str(payload.get("invoice_number") or "").strip()
    fmt = "DIGITAL_20" if re.match(r"^\d{20}$", inv_no) else ("VAT_8" if re.match(r"^\d{8}$", inv_no) else "INVALID")
    try:
        approved = Decimal(str(payload["approved_amount"])).quantize(Decimal("0.01"))
        net_amt = Decimal(str(payload["net_amount"])).quantize(Decimal("0.01"))
        tax_amt = Decimal(str(payload["tax_amount"])).quantize(Decimal("0.01"))
        billed = Decimal(str(payload["billed_amount"])).quantize(Decimal("0.01"))
    except (InvalidOperation, KeyError, TypeError, ValueError):
        return {"reconciled": False, "invoice_format": fmt, "diff_amount": 0.0, "reason": "INVALID_DECIMAL"}

    if fmt == "INVALID":
        return {"reconciled": False, "invoice_format": fmt, "diff_amount": float(abs(billed - approved)), "reason": "INVALID_INVOICE_NO"}
    if net_amt + tax_amt != billed:
        return {"reconciled": False, "invoice_format": fmt, "diff_amount": float(abs(net_amt + tax_amt - billed)), "reason": "TAX_SUM_MISMATCH"}
    diff = abs(billed - approved)
    if diff != Decimal("0.00"):
        return {"reconciled": False, "invoice_format": fmt, "diff_amount": float(diff), "reason": "APPROVED_AMOUNT_MISMATCH"}
    return {"reconciled": True, "invoice_format": fmt, "diff_amount": 0.0, "reason": "OK"}
