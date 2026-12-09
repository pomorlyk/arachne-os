from __future__ import annotations

from abc import ABC, abstractmethod
from copy import deepcopy
import asyncio
import hashlib
import hmac
import json
import re
import time
from typing import Any, Literal, Optional
from urllib.parse import urlsplit, urlunsplit

import httpx
from pydantic import BaseModel, Field

from config import ArachneSettings
from connectors_pack import create_default_adapter_registry
from core.schemas import BlackBoxTaskCard, utc_now_iso

ConnectorType = Literal[
    "LOCAL_WORKBENCH",
    "HTTP_WEBHOOK",
    "WECOM_GROUP_BOT",
    "WECOM_AES_CALLBACK",
    "TAX_INVOICE",
    "ERP_SYNC",
]


class ConnectorBinding(BaseModel):
    slot_id: str
    connector_type: ConnectorType = "LOCAL_WORKBENCH"
    endpoint_url: str = ""
    hmac_secret_override: str = ""
    mention_list: list[str] = Field(default_factory=list)
    adapter_credentials: dict[str, str] = Field(default_factory=dict)
    enabled: bool = True
    updated_at: str = Field(default_factory=utc_now_iso)


def _sanitize_error_message(text: Any) -> str:
    raw = str(text or "")
    if not raw or "://" not in raw:
        return raw

    def _clean_url(match: re.Match[str]) -> str:
        url = match.group(0)
        trailing = ""
        while url and url[-1] in ".,;:!?)'\"]":
            trailing = url[-1] + trailing
            url = url[:-1]
        try:
            parts = urlsplit(url)
            if parts.scheme not in ("http", "https") or not parts.hostname:
                return match.group(0)
            host = parts.hostname
            if ":" in host:
                host = f"[{host}]"
            port_part = f":{parts.port}" if parts.port else ""
            cleaned = urlunsplit((parts.scheme, f"{host}{port_part}", parts.path, "", ""))
            return f"{cleaned}{trailing}"
        except Exception:
            return match.group(0)

    return re.sub(r"https?://[^\s'\"<>]+", _clean_url, raw)


def compute_arachne_hmac_signature(
    secret: str, timestamp: str, raw_body: bytes
) -> str:
    """计算标准 Arachne Webhook HMAC-SHA256 签名：sha256=hex(HMAC(secret, '<ts>.<body>'))。"""
    msg = f"{timestamp}.".encode("utf-8") + raw_body
    digest = hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


class BaseExternalConnector(ABC):
    """外部系统（ERP / WMS / 金税 / 企微机器人）标准连接器抽象协议。"""

    @abstractmethod
    async def dispatch_card(
        self, card: BlackBoxTaskCard, binding: ConnectorBinding
    ) -> dict[str, Any]:
        ...


class LocalWorkbenchConnector(BaseExternalConnector):
    """兼容现有零配置演示工作台的内置本地回执连接器。"""

    async def dispatch_card(
        self, card: BlackBoxTaskCard, binding: ConnectorBinding
    ) -> dict[str, Any]:
        return {
            "dispatched": True,
            "channel": "LOCAL_WORKBENCH",
            "card_id": card.card_id,
            "ticket_id": card.ticket_id,
            "slot_id": card.target_slot_id,
            "idempotency_key": f"IDEMP_{card.card_id}",
            "attempts": 1,
            "dispatched_at": card.created_at,
        }


class HttpWebhookConnector(BaseExternalConnector):
    """
    生产级 HTTP Webhook 外部连接器：
    - 仅向外投递经 InputMinimizer 裁剪的 minimized_payload，附带幂等键；
    - 使用 X-Arachne-Timestamp 与 X-Arachne-Signature (HMAC-SHA256) 防篡改防重放；
    - 支持可配置指数退避重试。
    """

    def __init__(
        self,
        *,
        default_secret: str,
        timeout_seconds: float = 5.0,
        max_retries: int = 3,
        transport: Optional[httpx.AsyncBaseTransport] = None,
        channel_name: str = "HTTP_WEBHOOK",
        outbound_builder: Any = None,
    ) -> None:
        self._default_secret = default_secret
        self._timeout_seconds = max(0.5, timeout_seconds)
        self._max_retries = max(1, max_retries)
        self._transport = transport
        self._channel_name = channel_name
        self._outbound_builder = outbound_builder

    async def dispatch_card(
        self, card: BlackBoxTaskCard, binding: ConnectorBinding
    ) -> dict[str, Any]:
        endpoint = binding.endpoint_url.strip()
        idemp_key = f"IDEMP_{card.card_id}"
        if not endpoint:
            return {
                "dispatched": False,
                "channel": self._channel_name,
                "card_id": card.card_id,
                "slot_id": card.target_slot_id,
                "idempotency_key": idemp_key,
                "reason": "empty_endpoint_url",
                "attempts": 0,
            }

        if self._outbound_builder is not None:
            outbound = self._outbound_builder(card, binding)
        else:
            outbound = {
                "event": "BLACKBOX_CARD_DISPATCHED",
                "idempotency_key": idemp_key,
                "card_id": card.card_id,
                "ticket_id": card.ticket_id,
                "contract_id": card.contract_id,
                "target_slot_id": card.target_slot_id,
                "card_kind": card.card_kind,
                "minimized_payload": card.minimized_payload,
                "callback_path": f"/api/v1/connectors/callback/{card.card_id}",
                "dispatched_at": card.created_at,
            }
        raw_body = json.dumps(
            outbound, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        secret = binding.hmac_secret_override.strip() or self._default_secret

        last_error = ""
        last_status: Optional[int] = None
        attempts = 0
        for attempt in range(self._max_retries):
            attempts = attempt + 1
            ts = str(int(time.time()))
            sig = compute_arachne_hmac_signature(secret, ts, raw_body)
            headers = {
                "Content-Type": "application/json",
                "X-Arachne-Timestamp": ts,
                "X-Arachne-Idempotency-Key": idemp_key,
                "X-Arachne-Signature": sig,
            }
            try:
                async with httpx.AsyncClient(
                    timeout=self._timeout_seconds,
                    transport=self._transport,
                ) as client:
                    resp = await client.post(
                        endpoint, content=raw_body, headers=headers
                    )
                    last_status = resp.status_code
                    if 200 <= resp.status_code < 300:
                        return {
                            "dispatched": True,
                            "channel": self._channel_name,
                            "card_id": card.card_id,
                            "slot_id": card.target_slot_id,
                            "idempotency_key": idemp_key,
                            "endpoint_url": _sanitize_error_message(endpoint),
                            "status_code": resp.status_code,
                            "attempts": attempts,
                            "dispatched_at": utc_now_iso(),
                        }
                    last_error = f"HTTP {resp.status_code}"
                    if resp.status_code < 500 and resp.status_code != 429:
                        break
            except Exception as exc:
                last_error = _sanitize_error_message(exc)

            if attempt + 1 < self._max_retries:
                await asyncio.sleep(0.05 * (2**attempt))

        return {
            "dispatched": False,
            "channel": self._channel_name,
            "card_id": card.card_id,
            "slot_id": card.target_slot_id,
            "idempotency_key": idemp_key,
            "endpoint_url": _sanitize_error_message(endpoint),
            "status_code": last_status,
            "attempts": attempts,
            "error": last_error,
            "dispatched_at": utc_now_iso(),
        }


class WeComGroupBotConnector(BaseExternalConnector):
    """企业微信群 Webhook 机器人卡片投递与 @ 提醒连接器。"""

    def __init__(
        self,
        *,
        timeout_seconds: float = 5.0,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        self._timeout_seconds = max(0.5, timeout_seconds)
        self._transport = transport

    async def dispatch_card(
        self, card: BlackBoxTaskCard, binding: ConnectorBinding
    ) -> dict[str, Any]:
        endpoint = binding.endpoint_url.strip()
        idemp_key = f"IDEMP_{card.card_id}"
        if not endpoint:
            return {
                "dispatched": False,
                "channel": "WECOM_GROUP_BOT",
                "card_id": card.card_id,
                "slot_id": card.target_slot_id,
                "idempotency_key": idemp_key,
                "reason": "empty_endpoint_url",
                "attempts": 0,
            }

        mentions = " ".join(f"@{m}" for m in binding.mention_list) if binding.mention_list else ""
        md_content = (
            f"### ⚡ Arachne-OS 协同任务卡 `{card.card_id}`\n"
            f"> 类型: `{card.card_kind}` | 目标工位: `{card.target_slot_id}` {mentions}\n"
            f"> 最小输入载荷: `{json.dumps(card.minimized_payload, ensure_ascii=False)}`"
        )
        body: dict[str, Any] = {
            "msgtype": "markdown",
            "markdown": {"content": md_content},
        }
        if binding.mention_list:
            body["markdown"]["mentioned_list"] = list(binding.mention_list)

        try:
            async with httpx.AsyncClient(
                timeout=self._timeout_seconds,
                transport=self._transport,
            ) as client:
                resp = await client.post(endpoint, json=body)
                try:
                    response_body = resp.json()
                except ValueError:
                    response_body = {}
                accepted = 200 <= resp.status_code < 300 and response_body.get("errcode") == 0
                return {
                    "dispatched": accepted,
                    "channel": "WECOM_GROUP_BOT",
                    "card_id": card.card_id,
                    "slot_id": card.target_slot_id,
                    "idempotency_key": idemp_key,
                    "status_code": resp.status_code,
                    "attempts": 1,
                    "dispatched_at": utc_now_iso(),
                    "provider_error": response_body.get("errcode"),
                    "error": "" if accepted else _sanitize_error_message(response_body.get("errmsg") or f"HTTP {resp.status_code}"),
                }
        except Exception as exc:
            return {
                "dispatched": False,
                "channel": "WECOM_GROUP_BOT",
                "card_id": card.card_id,
                "slot_id": card.target_slot_id,
                "idempotency_key": idemp_key,
                "error": _sanitize_error_message(exc),
                "attempts": 1,
                "dispatched_at": utc_now_iso(),
            }


class ExternalConnectorRegistry:
    """
    管理按工位槽位 (slot_id) 绑定的外部系统连接器、出站卡片投递、
    入站回调 HMAC-SHA256 验签及幂等去重账本。
    """

    def __init__(
        self,
        settings: ArachneSettings,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        self._settings = settings
        self._transport = transport
        self._bindings: dict[str, ConnectorBinding] = {}
        self._callback_receipts: dict[str, dict[str, Any]] = {}
        self._dispatch_history: list[dict[str, Any]] = []
        self._outbox: dict[str, dict[str, Any]] = {}
        self._dead_letters: dict[str, dict[str, Any]] = {}
        self._adapter_credentials: dict[str, dict[str, str]] = {}
        self._adapter_registry = create_default_adapter_registry()
        self._runtime: Any = None

    def bind_runtime(self, runtime: Any) -> None:
        self._runtime = runtime

    def public_bindings(self) -> list[dict[str, Any]]:
        return [
            b.model_dump(exclude={"hmac_secret_override", "adapter_credentials"})
            for b in self._bindings.values()
        ]

    def set_http_transport(
        self, transport: Optional[httpx.AsyncBaseTransport]
    ) -> None:
        self._transport = transport

    def bind_slot_connector(self, binding: ConnectorBinding) -> ConnectorBinding:
        if binding.enabled and binding.connector_type != "LOCAL_WORKBENCH":
            endpoint = urlsplit(binding.endpoint_url.strip())
            if endpoint.scheme not in ("https", "http") or not endpoint.hostname or endpoint.username or endpoint.password:
                raise ValueError("外部连接器需要有效的 HTTP(S) endpoint URL")
            if binding.connector_type == "HTTP_WEBHOOK" and not (
                binding.hmac_secret_override.strip() or self._settings.connector_hmac_secret.strip()
            ):
                raise ValueError("HTTP Webhook 必须配置独立签名密钥 secret")
        stored = binding.model_copy(update={"updated_at": utc_now_iso()})
        self._bindings[stored.slot_id] = stored
        plugin = self._adapter_registry.find_by_connector_type(stored.connector_type)
        if plugin is not None and stored.adapter_credentials:
            clean_creds = {
                str(k).strip(): str(v).strip()
                for k, v in stored.adapter_credentials.items()
                if str(v).strip()
            }
            if clean_creds:
                self._adapter_credentials.setdefault(plugin.adapter_id, {}).update(clean_creds)
        return stored

    def get_binding(self, slot_id: str) -> ConnectorBinding:
        if slot_id in self._bindings:
            return self._bindings[slot_id]
        return ConnectorBinding(slot_id=slot_id, connector_type="LOCAL_WORKBENCH")

    def list_bindings(self) -> list[ConnectorBinding]:
        return list(self._bindings.values())

    def list_adapters(self) -> list[dict[str, Any]]:
        return self._adapter_registry.list_public_metadata(self._adapter_credentials)

    def _resolve_adapter_id(self, adapter_id: str) -> str:
        aliases = {
            "wecom": "wecom_aes_callback",
            "einvoice": "einvoice_nuonuo_baiwang",
            "erp": "erp_kingdee_wdt",
        }
        normalized = aliases.get(adapter_id.strip().lower(), adapter_id.strip())
        return self._adapter_registry.get(normalized).adapter_id

    def configure_adapter_credentials(
        self, adapter_id: str, credentials: dict[str, str]
    ) -> dict[str, Any]:
        resolved_id = self._resolve_adapter_id(adapter_id)
        plugin = self._adapter_registry.get(resolved_id)
        clean = {
            str(k).strip(): str(v).strip()
            for k, v in (credentials or {}).items()
            if str(k).strip() and str(v).strip()
        }
        missing = [req for req in plugin.required_credentials if not clean.get(req)]
        if missing:
            raise ValueError(f"适配器 {resolved_id} 缺少必要凭证字段: {', '.join(missing)}")
        self._adapter_credentials[resolved_id] = clean
        return {
            "adapter_id": resolved_id,
            "configured": True,
            "credential_keys": sorted(clean.keys()),
        }

    def get_adapter_credentials(self, adapter_id: str) -> dict[str, str]:
        resolved_id = self._resolve_adapter_id(adapter_id)
        creds = dict(self._adapter_credentials.get(resolved_id) or {})
        if not creds.get("hmac_secret") and self._settings.connector_hmac_secret.strip():
            creds["hmac_secret"] = self._settings.connector_hmac_secret.strip()
        return creds

    def verify_adapter_callback(
        self,
        adapter_id: str,
        *,
        headers: dict[str, str],
        query_params: dict[str, str],
        raw_body: bytes,
        credentials: Optional[dict[str, str]] = None,
    ) -> dict[str, Any]:
        resolved_id = self._resolve_adapter_id(adapter_id)
        plugin = self._adapter_registry.get(resolved_id)
        creds = dict(credentials) if credentials is not None else self.get_adapter_credentials(resolved_id)
        return plugin.verify_and_parse_inbound(
            headers=headers,
            query_params=query_params,
            raw_body=raw_body,
            credentials=creds,
        )

    def _build_connector(self, connector_type: ConnectorType) -> BaseExternalConnector:
        if connector_type == "HTTP_WEBHOOK":
            return HttpWebhookConnector(
                default_secret=self._settings.connector_hmac_secret,
                timeout_seconds=self._settings.connector_http_timeout_seconds,
                max_retries=self._settings.connector_max_retries,
                transport=self._transport,
                channel_name="HTTP_WEBHOOK",
            )
        if connector_type in ("WECOM_AES_CALLBACK", "TAX_INVOICE", "ERP_SYNC"):
            plugin = self._adapter_registry.find_by_connector_type(connector_type)
            builder = (
                (lambda c, b, p=plugin: p.build_outbound_payload(c, binding=b))
                if plugin is not None
                else None
            )
            return HttpWebhookConnector(
                default_secret=self._settings.connector_hmac_secret,
                timeout_seconds=self._settings.connector_http_timeout_seconds,
                max_retries=self._settings.connector_max_retries,
                transport=self._transport,
                channel_name=connector_type,
                outbound_builder=builder,
            )
        if connector_type == "WECOM_GROUP_BOT":
            return WeComGroupBotConnector(
                timeout_seconds=self._settings.connector_http_timeout_seconds,
                transport=self._transport,
            )
        return LocalWorkbenchConnector()

    def _record_dead_letter(
        self,
        card: BlackBoxTaskCard,
        connector_type: str,
        receipt: dict[str, Any],
        *,
        is_replay: bool = False,
    ) -> None:
        now_iso = utc_now_iso()
        err_clean = _sanitize_error_message(
            receipt.get("error") or receipt.get("reason") or "dispatch_failed"
        )
        attempts = int(receipt.get("attempts") or 0)
        existing = self._dead_letters.get(card.card_id)
        if existing is None:
            self._dead_letters[card.card_id] = {
                "dispatch_id": card.card_id,
                "card_id": card.card_id,
                "ticket_id": card.ticket_id,
                "slot_id": card.target_slot_id,
                "connector_type": connector_type,
                "status": "DEAD_LETTER",
                "attempts": attempts,
                "replayed_count": 1 if is_replay else 0,
                "error_sanitized": err_clean,
                "created_at": now_iso,
                "updated_at": now_iso,
                "last_replayed_at": now_iso if is_replay else None,
                "card": card.model_dump(mode="json"),
            }
        else:
            existing["status"] = "DEAD_LETTER"
            existing["connector_type"] = connector_type
            existing["attempts"] = int(existing.get("attempts") or 0) + attempts
            if is_replay:
                existing["replayed_count"] = int(existing.get("replayed_count") or 0) + 1
                existing["last_replayed_at"] = now_iso
            existing["error_sanitized"] = err_clean
            existing["updated_at"] = now_iso
            existing["card"] = card.model_dump(mode="json")

    def _mark_dead_letter_replayed(
        self, card_id: str, receipt: dict[str, Any]
    ) -> None:
        entry = self._dead_letters.get(card_id)
        if entry is None:
            return
        now_iso = utc_now_iso()
        entry["status"] = "REPLAYED"
        entry["replayed_count"] = int(entry.get("replayed_count") or 0) + 1
        entry["attempts"] = int(entry.get("attempts") or 0) + int(receipt.get("attempts") or 1)
        entry["error_sanitized"] = ""
        entry["last_replayed_at"] = now_iso
        entry["updated_at"] = now_iso

    async def dispatch_card_for_slot(
        self, card: BlackBoxTaskCard
    ) -> dict[str, Any]:
        previous = self._outbox.get(card.card_id)
        if previous and previous.get("status") == "SENT":
            return {**previous["receipt"], "idempotent_replay": True}
        from core.runtime_transactions import active_mutation
        active = active_mutation.get()
        if self._runtime is not None and active is not None and active[0] is self._runtime:
            self._outbox.setdefault(card.card_id, {"card": card.model_dump(mode="json"), "status": "PENDING"})
            return {
                "dispatched": False, "status": "QUEUED", "card_id": card.card_id,
                "idempotency_key": f"IDEMP_{card.card_id}",
            }
        return await self._send_card(card)

    async def _send_card(
        self, card: BlackBoxTaskCard, *, is_replay: bool = False
    ) -> dict[str, Any]:
        binding = self.get_binding(card.target_slot_id)
        if not binding.enabled:
            receipt = {
                "dispatched": False,
                "channel": binding.connector_type,
                "card_id": card.card_id,
                "slot_id": card.target_slot_id,
                "reason": "binding_disabled",
            }
        else:
            adapter = self._build_connector(binding.connector_type)
            receipt = await adapter.dispatch_card(card, binding)
        self._dispatch_history.append(receipt)
        self._outbox[card.card_id] = {
            "card": card.model_dump(mode="json"),
            "status": "SENT" if receipt.get("dispatched") else "FAILED",
            "receipt": receipt,
        }
        if receipt.get("dispatched"):
            self._mark_dead_letter_replayed(card.card_id, receipt)
        elif receipt.get("reason") != "binding_disabled":
            self._record_dead_letter(
                card,
                str(receipt.get("channel") or binding.connector_type),
                receipt,
                is_replay=is_replay,
            )
        if len(self._dispatch_history) > 200:
            self._dispatch_history = self._dispatch_history[-200:]
        return receipt

    async def flush_outbox(self) -> None:
        for item in list(self._outbox.values()):
            if item.get("status") != "PENDING":
                continue
            await self._send_card(BlackBoxTaskCard(**item["card"]))
            if self._runtime is not None:
                await self._runtime.sync_persistence()

    def was_dispatched(self, card_id: str) -> bool:
        item = self._outbox.get(card_id, {})
        channel = item.get("receipt", {}).get("channel")
        return item.get("status") == "SENT" and channel in (
            "HTTP_WEBHOOK", "WECOM_AES_CALLBACK", "TAX_INVOICE", "ERP_SYNC"
        )

    def retry_dispatch(self, card_id: str) -> None:
        item = self._outbox.get(card_id)
        if item is None:
            raise KeyError("找不到对应的派发记录")
        if item.get("status") != "FAILED":
            raise ValueError("只能重试已失败的外部派发")
        item["status"] = "PENDING"
        item["updated_at"] = utc_now_iso()

    def public_dead_letters(self) -> list[dict[str, Any]]:
        """返回脱敏后的死信队列摘要，绝不包含明文凭证或带令牌 URL。"""
        items: list[dict[str, Any]] = []
        for entry in self._dead_letters.values():
            items.append({
                "dispatch_id": str(entry.get("dispatch_id") or entry.get("card_id") or ""),
                "card_id": str(entry.get("card_id") or ""),
                "ticket_id": str(entry.get("ticket_id") or ""),
                "slot_id": str(entry.get("slot_id") or ""),
                "connector_type": str(entry.get("connector_type") or ""),
                "status": str(entry.get("status") or "DEAD_LETTER"),
                "attempts": int(entry.get("attempts") or 0),
                "replayed_count": int(entry.get("replayed_count") or 0),
                "error_sanitized": _sanitize_error_message(entry.get("error_sanitized") or ""),
                "created_at": str(entry.get("created_at") or ""),
                "updated_at": str(entry.get("updated_at") or ""),
                "last_replayed_at": entry.get("last_replayed_at"),
            })
        items.sort(key=lambda item: item["updated_at"], reverse=True)
        return items

    async def replay_dead_letter(self, dispatch_id: str) -> dict[str, Any]:
        target_key: Optional[str] = None
        if dispatch_id in self._dead_letters:
            target_key = dispatch_id
        else:
            for key, item in self._dead_letters.items():
                if item.get("dispatch_id") == dispatch_id or item.get("card_id") == dispatch_id:
                    target_key = key
                    break
        if target_key is None:
            outbox_item = self._outbox.get(dispatch_id)
            if outbox_item is not None and outbox_item.get("status") == "SENT":
                raise ValueError("该派发已成功送达，无需重复重放")
            raise KeyError(f"找不到对应的死信派发记录: {dispatch_id}")

        entry = self._dead_letters[target_key]
        if entry.get("status") == "REPLAYED":
            raise ValueError("该死信记录已完成重放送达")
        card = BlackBoxTaskCard(**entry["card"])
        receipt = await self._send_card(card, is_replay=True)
        updated = self._dead_letters[target_key]
        return {
            "replayed": bool(receipt.get("dispatched")),
            "dispatch_id": str(updated.get("dispatch_id") or card.card_id),
            "card_id": card.card_id,
            "dlq_status": str(updated.get("status") or "DEAD_LETTER"),
            "replayed_count": int(updated.get("replayed_count") or 0),
            "error_sanitized": _sanitize_error_message(updated.get("error_sanitized") or ""),
            "receipt": receipt,
        }

    def verify_callback_signature(
        self,
        slot_id: str,
        timestamp: str,
        signature: str,
        raw_body: bytes,
        *,
        max_skew_seconds: int = 300,
    ) -> tuple[bool, str]:
        binding = self._bindings.get(slot_id)
        if binding is None or not binding.enabled or binding.connector_type != "HTTP_WEBHOOK":
            return (False, "EXTERNAL_BINDING_REQUIRED")
        secret = binding.hmac_secret_override.strip() or self._settings.connector_hmac_secret.strip()
        if not secret:
            return (False, "SIGNING_SECRET_REQUIRED")
        if not timestamp.strip() or not signature.strip():
            return (False, "MISSING_SIGNATURE")
        try:
            ts_int = int(timestamp.strip())
        except ValueError:
            return (False, "INVALID_SIGNATURE")
        if abs(int(time.time()) - ts_int) > max_skew_seconds:
            return (False, "EXPIRED_TIMESTAMP")

        expected = compute_arachne_hmac_signature(secret, timestamp.strip(), raw_body)
        provided = signature.strip()
        if not provided.startswith("sha256="):
            provided = f"sha256={provided}"
        if not hmac.compare_digest(expected, provided):
            return (False, "INVALID_SIGNATURE")
        return (True, "OK")

    def get_idempotent_receipt(
        self, card_id: str, idempotency_key: str
    ) -> Optional[dict[str, Any]]:
        key = f"{card_id}:{idempotency_key}"
        if key in self._callback_receipts:
            return dict(self._callback_receipts[key])
        return None

    def record_idempotent_receipt(
        self,
        card_id: str,
        idempotency_key: str,
        response_payload: dict[str, Any],
    ) -> None:
        key = f"{card_id}:{idempotency_key}"
        self._callback_receipts[key] = dict(response_payload)

    def export_state(self) -> dict[str, Any]:
        return deepcopy({
            "bindings": [b.model_dump() for b in self._bindings.values()],
            "callback_receipts": dict(self._callback_receipts),
            "dispatch_history": list(self._dispatch_history[-50:]),
            "outbox": self._outbox,
            "dead_letters": self._dead_letters,
            "adapter_credentials": self._adapter_credentials,
        })

    def restore_state(self, state: Optional[dict[str, Any]]) -> None:
        state = state or {}
        self._bindings = {}
        for raw_b in state.get("bindings", []):
            binding = ConnectorBinding(**raw_b)
            self._bindings[binding.slot_id] = binding
        self._callback_receipts = deepcopy(state.get("callback_receipts") or {})
        self._dispatch_history = deepcopy(state.get("dispatch_history") or [])
        self._outbox = deepcopy(state.get("outbox") or {})
        self._dead_letters = deepcopy(state.get("dead_letters") or {})
        self._adapter_credentials = deepcopy(state.get("adapter_credentials") or {})

    def public_dispatches(self) -> list[dict[str, Any]]:
        """汇总脱敏后的外部投递队列记录，严禁暴露密钥或端点凭证。"""
        items: list[dict[str, Any]] = []
        for outbox_card_id, entry in self._outbox.items():
            if not isinstance(entry, dict):
                continue
            card_data = entry.get("card") if isinstance(entry.get("card"), dict) else {}
            receipt = entry.get("receipt") if isinstance(entry.get("receipt"), dict) else {}
            card_id = str(
                card_data.get("card_id") or receipt.get("card_id") or outbox_card_id or ""
            )
            slot_id = str(
                card_data.get("target_slot_id") or receipt.get("slot_id") or ""
            )
            connector_type = str(
                receipt.get("channel")
                or (
                    self.get_binding(slot_id).connector_type
                    if slot_id
                    else "LOCAL_WORKBENCH"
                )
            )
            raw_status = str(entry.get("status") or "").upper()
            status = (
                raw_status
                if raw_status in ("PENDING", "SENT", "FAILED")
                else "PENDING"
            )
            attempts = int(receipt.get("attempts") or 0)
            last_error = (
                ""
                if status == "SENT"
                else _sanitize_error_message(receipt.get("error") or receipt.get("reason") or "")
            )
            updated_at = str(
                entry.get("updated_at")
                or receipt.get("dispatched_at")
                or card_data.get("created_at")
                or ""
            )
            items.append(
                {
                    "card_id": card_id,
                    "slot_id": slot_id,
                    "connector_type": connector_type,
                    "status": status,
                    "attempts": attempts,
                    "last_error": last_error,
                    "updated_at": updated_at,
                }
            )
        items.sort(key=lambda item: item["updated_at"], reverse=True)
        return items

    def health_summary(self) -> dict[str, Any]:
        counts: dict[str, int] = {}
        for b in self._bindings.values():
            counts[b.connector_type] = counts.get(b.connector_type, 0) + 1
        return {
            "total_bindings": len(self._bindings),
            "bindings_by_type": counts,
            "recent_dispatches_count": len(self._dispatch_history),
            "idempotent_callbacks_recorded": len(self._callback_receipts),
            "hmac_configured": bool(self._settings.connector_hmac_secret),
            "pending_dispatches": sum(x.get("status") == "PENDING" for x in self._outbox.values()),
            "failed_dispatches": sum(x.get("status") == "FAILED" for x in self._outbox.values()),
            "dead_letter_count": sum(
                x.get("status") == "DEAD_LETTER" for x in self._dead_letters.values()
            ),
        }

