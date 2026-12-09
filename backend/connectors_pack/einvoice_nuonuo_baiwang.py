"""Nuonuo & Baiwang E-Invoice Protocol Adapter with Strict 8/20-Digit Tax Compliance."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import hashlib
import hmac
import json
import re
import time
from typing import TYPE_CHECKING, Any

from connectors_pack.protocol import AdapterPayloadError, AdapterVerificationError, ExternalAdapterPlugin
from core.schemas import BlackBoxTaskCard

if TYPE_CHECKING:
    from core.external_connectors import ConnectorBinding

_INVOICE_NO_RE = re.compile(r"^(?:\d{8}|\d{20})$")


def _sign_hmac(secret: str, timestamp: str, raw_body: bytes) -> str:
    msg = f"{timestamp}.".encode("utf-8") + raw_body
    return f"sha256={hmac.new(secret.encode('utf-8'), msg, hashlib.sha256).hexdigest()}"


def _verify_vendor_hmac(headers: dict[str, str], raw_body: bytes, secret: str) -> None:
    if not secret.strip():
        raise AdapterVerificationError("SIGNING_SECRET_REQUIRED", status_code=403)
    lower = {k.lower(): v for k, v in headers.items()}
    sig = str(lower.get("x-vendor-signature") or lower.get("x-arachne-signature") or "").strip()
    ts = str(lower.get("x-vendor-timestamp") or lower.get("x-arachne-timestamp") or "").strip()
    if not sig or not ts:
        raise AdapterVerificationError("MISSING_SIGNATURE", status_code=401)
    try:
        ts_int = int(ts)
    except ValueError as exc:
        raise AdapterVerificationError("INVALID_SIGNATURE", status_code=403) from exc
    if abs(int(time.time()) - ts_int) > 300:
        raise AdapterVerificationError("EXPIRED_TIMESTAMP", status_code=403)
    expected = _sign_hmac(secret, ts, raw_body)
    provided = sig if sig.startswith("sha256=") else f"sha256={sig}"
    if not hmac.compare_digest(expected, provided):
        raise AdapterVerificationError("INVALID_SIGNATURE", status_code=403)


class EInvoiceNuonuoBaiwangAdapter(ExternalAdapterPlugin):
    """Nuonuo (诺诺) & Baiwang (百望) digital e-invoice outbound & callback adapter."""

    adapter_id = "einvoice_nuonuo_baiwang"
    display_name = "诺诺 / 百望数电专票开票协议"
    connector_type = "TAX_INVOICE"
    required_credentials = ("hmac_secret",)

    def build_outbound_payload(
        self,
        card: BlackBoxTaskCard,
        *,
        binding: "ConnectorBinding",
        config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        del binding
        cfg = config or {}
        src = dict(card.minimized_payload or {})
        raw_amount = src.get("amount", "0")
        try:
            amt_dec = Decimal(str(raw_amount)).quantize(Decimal("0.01"))
        except (InvalidOperation, ValueError) as exc:
            raise AdapterPayloadError("Invalid invoice amount in minimized_payload") from exc
        return {
            "provider": str(cfg.get("provider") or "NUONUO_BAIWANG"),
            "idempotency_key": f"IDEMP_{card.card_id}",
            "card_id": card.card_id,
            "ticket_id": str(src.get("ticket_id") or card.ticket_id),
            "invoice_title": str(src.get("invoice_title") or ""),
            "tax_id": str(src.get("tax_id") or ""),
            "amount": str(amt_dec),
        }

    def verify_and_parse_inbound(
        self,
        *,
        headers: dict[str, str],
        query_params: dict[str, str],
        raw_body: bytes,
        credentials: dict[str, str],
    ) -> dict[str, Any]:
        del query_params
        _verify_vendor_hmac(headers, raw_body, str(credentials.get("hmac_secret") or ""))
        try:
            body = json.loads(raw_body.decode("utf-8") if raw_body else "{}")
        except (ValueError, UnicodeDecodeError) as exc:
            raise AdapterPayloadError("E-Invoice callback body must be valid JSON") from exc
        if not isinstance(body, dict):
            raise AdapterPayloadError("E-Invoice callback body must be a JSON object")

        invoice_no = str(body.get("invoiceNo") or body.get("fphm") or body.get("invoice_number") or "").strip()
        raw_amt = body.get("taxIncludedAmount") if body.get("taxIncludedAmount") is not None else (
            body.get("jshj") if body.get("jshj") is not None else body.get("billed_amount")
        )
        pdf_ref = str(body.get("pdfUrl") or body.get("pdf_url") or body.get("attachment_ref") or "").strip()
        card_id = str(body.get("card_id") or body.get("orderNo") or "").strip()
        ticket_id = str(body.get("ticket_id") or "").strip()
        idemp_key = str(body.get("idempotency_key") or f"INV_{card_id}_{invoice_no}").strip()

        errors: list[str] = []
        if not _INVOICE_NO_RE.match(invoice_no):
            errors.append("数电/专票号码必须为 20 位或 8 位全数字")
        try:
            amt_dec = Decimal(str(raw_amt))
            if not amt_dec.is_finite() or amt_dec <= 0:
                errors.append("价税合计金额必须为正的有限数字")
        except (InvalidOperation, TypeError, ValueError):
            errors.append("价税合计金额格式非法")
            amt_dec = Decimal("0")
        if not pdf_ref:
            errors.append("缺少数电发票 PDF / 电子回执地址")
        if errors:
            raise AdapterPayloadError(errors)

        return {
            "adapter_id": self.adapter_id,
            "card_id": card_id,
            "ticket_id": ticket_id,
            "idempotency_key": idemp_key,
            "submitted_output": {
                "invoice_number": invoice_no,
                "billed_amount": str(amt_dec),
                "attachment_ref": pdf_ref,
            },
        }
