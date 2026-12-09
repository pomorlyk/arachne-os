"""Kingdee & Wangdiantong (WDT) ERP/WMS Inventory Lock & Dispatch Adapter."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import json
from typing import TYPE_CHECKING, Any

from connectors_pack.einvoice_nuonuo_baiwang import _verify_vendor_hmac
from connectors_pack.protocol import AdapterPayloadError, ExternalAdapterPlugin
from core.schemas import BlackBoxTaskCard

if TYPE_CHECKING:
    from core.external_connectors import ConnectorBinding

_STATUS_MAP = {
    "LOCKED": "LOCKED",
    "STOCK_LOCKED": "LOCKED",
    "COMMITTED": "LOCKED",
    "SHIPPED": "SHIPPED",
    "OUTBOUND": "SHIPPED",
    "REJECTED": "REJECTED",
    "FAILED": "REJECTED",
    "INSUFFICIENT": "REJECTED",
}


class ERPKingdeeWDTAdapter(ExternalAdapterPlugin):
    """Kingdee Cloud / Wangdiantong ERP/WMS stock lock & fulfillment adapter."""

    adapter_id = "erp_kingdee_wdt"
    display_name = "金蝶 / 旺店通 ERP 库存锁库协议"
    connector_type = "ERP_SYNC"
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
        raw_qty = src.get("qty") or src.get("quantity") or 0
        try:
            qty_dec = Decimal(str(raw_qty))
            if not qty_dec.is_finite() or qty_dec < 0:
                raise AdapterPayloadError("ERP lock quantity must be finite non-negative")
        except (InvalidOperation, ValueError) as exc:
            raise AdapterPayloadError("ERP lock quantity must be numeric") from exc
        return {
            "provider": str(cfg.get("provider") or "KINGDEE_WDT"),
            "idempotency_key": f"IDEMP_{card.card_id}",
            "card_id": card.card_id,
            "ticket_id": card.ticket_id,
            "order_ref": str(src.get("order_ref") or card.ticket_id),
            "sku": str(src.get("sku") or ""),
            "qty": str(qty_dec),
            "warehouse_code": str(src.get("warehouse_code") or cfg.get("warehouse_code") or "WH_MAIN"),
            "e11_sig": str(cfg.get("e11_sig") or ""),
            "landing_fence_ver": cfg.get("landing_fence_ver"),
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
            raise AdapterPayloadError("ERP callback body must be valid JSON") from exc
        if not isinstance(body, dict):
            raise AdapterPayloadError("ERP callback body must be a JSON object")

        bill_no = str(body.get("BillNo") or body.get("trade_no") or body.get("order_ref") or "").strip()
        raw_status = str(body.get("LockStatus") or body.get("stock_status") or body.get("erp_status") or "").strip().upper()
        norm_status = _STATUS_MAP.get(raw_status)
        if not bill_no or not norm_status:
            raise AdapterPayloadError("Missing BillNo/trade_no or invalid ERP LockStatus")

        raw_qty = body.get("LockedQty") if body.get("LockedQty") is not None else (
            body.get("lock_qty") if body.get("lock_qty") is not None else body.get("qty")
        )
        try:
            qty_dec = Decimal(str(raw_qty))
            if not qty_dec.is_finite() or qty_dec < 0:
                raise AdapterPayloadError("locked_qty must be finite non-negative decimal")
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise AdapterPayloadError("locked_qty must be valid decimal") from exc

        warehouse = str(body.get("WarehouseCode") or body.get("warehouse_no") or body.get("warehouse_code") or "WH_MAIN").strip()
        card_id = str(body.get("card_id") or "").strip()
        ticket_id = str(body.get("ticket_id") or "").strip()
        idemp_key = str(body.get("idempotency_key") or f"ERP_{bill_no}_{norm_status}").strip()

        return {
            "adapter_id": self.adapter_id,
            "card_id": card_id,
            "ticket_id": ticket_id,
            "idempotency_key": idemp_key,
            "bill_no": bill_no,
            "erp_status": norm_status,
            "locked_qty": str(qty_dec),
            "warehouse_code": warehouse,
            "receipt_ref": f"ERP_RCPT_{bill_no}",
            "submitted_output": dict(body.get("submitted_output") or {}) if isinstance(body.get("submitted_output"), dict) else {},
        }
