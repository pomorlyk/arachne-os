from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from connectors_pack import AdapterPayloadError, AdapterVerificationError, verify_wecom_url
from core.external_connectors import (
    ConnectorBinding,
    ConnectorType,
    ExternalConnectorRegistry,
)
from core.schemas import BlackBoxTaskCard
from core.security import require_roles
from core.topology_resolver import (
    resolve_blackbox_user_and_slot,
)
from surfaces.api_routes import _rt

connector_router = APIRouter(prefix="/api/v1/connectors", tags=["connectors"])


class ConnectorBindingRequest(BaseModel):
    slot_id: str
    connector_type: ConnectorType = "HTTP_WEBHOOK"
    endpoint_url: str = ""
    hmac_secret_override: str = ""
    mention_list: list[str] = Field(default_factory=list)
    adapter_credentials: dict[str, str] = Field(default_factory=dict)
    enabled: bool = True


class AdapterConfigRequest(BaseModel):
    credentials: dict[str, str] = Field(default_factory=dict)


def _get_registry(request: Request) -> tuple[Any, ExternalConnectorRegistry]:
    rt = _rt(request)
    if rt.connectors is None:
        rt.connectors = ExternalConnectorRegistry(rt.settings)
    return rt, rt.connectors


@connector_router.get("/bindings")
async def list_connector_bindings(request: Request) -> dict[str, Any]:
    require_roles(request, "manager", "boss")
    _, registry = _get_registry(request)
    return {
        "bindings": registry.public_bindings(),
        "dispatches": registry.public_dispatches(),
        "supported_types": [
            "LOCAL_WORKBENCH",
            "HTTP_WEBHOOK",
            "WECOM_GROUP_BOT",
            "WECOM_AES_CALLBACK",
            "TAX_INVOICE",
            "ERP_SYNC",
        ],
        "health": registry.health_summary(),
        "adapters": registry.list_adapters(),
        "dead_letters": registry.public_dead_letters(),
    }


@connector_router.post("/bindings")
async def upsert_connector_binding(
    req: ConnectorBindingRequest, request: Request
) -> dict[str, Any]:
    require_roles(request, "manager", "boss")
    rt, registry = _get_registry(request)
    if req.slot_id not in rt.containers._slots:
        raise HTTPException(status_code=404, detail=f"岗位槽位不存在: {req.slot_id}")

    binding = ConnectorBinding(
        slot_id=req.slot_id,
        connector_type=req.connector_type,
        endpoint_url=req.endpoint_url,
        hmac_secret_override=req.hmac_secret_override,
        mention_list=req.mention_list,
        adapter_credentials=req.adapter_credentials,
        enabled=req.enabled,
    )
    stored = registry.bind_slot_connector(binding)
    rt.vault.append_event(
        event_kind="CONNECTOR_BINDING_UPDATED",
        subtree_root_id="root",
        actor_slot_id=req.slot_id,
        payload={
            "slot_id": stored.slot_id,
            "connector_type": stored.connector_type,
            "endpoint_url": stored.endpoint_url,
            "enabled": stored.enabled,
        },
    )
    await rt.sync_persistence()
    return {
        "binding": stored.model_dump(exclude={"hmac_secret_override", "adapter_credentials"}),
        "bindings": registry.public_bindings(),
        "dispatches": registry.public_dispatches(),
    }


@connector_router.get("/dlq")
async def list_connector_dlq(request: Request) -> dict[str, Any]:
    require_roles(request, "manager", "boss")
    _, registry = _get_registry(request)
    dlq = registry.public_dead_letters()
    return {"dead_letters": dlq, "count": len(dlq)}


@connector_router.post("/dispatches/{dispatch_id}/replay")
async def replay_connector_dlq_dispatch(dispatch_id: str, request: Request) -> dict[str, Any]:
    require_roles(request, "manager", "boss")
    rt, registry = _get_registry(request)
    dlq_entry = registry._dead_letters.get(dispatch_id)
    card_id = str(dlq_entry.get("card_id")) if dlq_entry else dispatch_id
    if card_id in rt.human_tools._cards:
        card = rt.human_tools.get_card(card_id)
        if card.status != "PENDING":
            raise HTTPException(status_code=409, detail="已结束的任务卡不能重放派发")
    res = await registry.replay_dead_letter(dispatch_id)
    rt.vault.append_event(
        event_kind="EXTERNAL_CONNECTOR_DLQ_REPLAYED",
        subtree_root_id="root",
        actor_slot_id="MANAGEMENT",
        payload={
            "dispatch_id": res["dispatch_id"],
            "card_id": res["card_id"],
            "replayed": res["replayed"],
            "dlq_status": res["dlq_status"],
            "error_sanitized": res["error_sanitized"],
        },
    )
    await rt.sync_persistence()
    return res


@connector_router.post("/adapters/{adapter_id}/config")
async def configure_external_adapter(
    adapter_id: str, body: AdapterConfigRequest, request: Request
) -> dict[str, Any]:
    require_roles(request, "manager", "boss")
    rt, registry = _get_registry(request)
    meta = registry.configure_adapter_credentials(adapter_id, body.credentials)
    rt.vault.append_event(
        event_kind="EXTERNAL_ADAPTER_CONFIGURED",
        subtree_root_id="root",
        actor_slot_id="MANAGEMENT",
        payload=meta,
    )
    await rt.sync_persistence()
    return meta


@connector_router.post("/dispatch/{card_id}/retry")
async def retry_connector_dispatch(card_id: str, request: Request) -> dict[str, Any]:
    require_roles(request, "manager", "boss")
    rt, registry = _get_registry(request)
    card = rt.human_tools.get_card(card_id)
    if card.status != "PENDING":
        raise HTTPException(status_code=409, detail="已结束的任务卡不能重新派发")
    registry.retry_dispatch(card_id)
    await rt.sync_persistence()
    return {"card_id": card_id, "status": "QUEUED"}


@dataclass(frozen=True)
class VerifiedConnectorCallback:
    runtime: Any
    registry: ExternalConnectorRegistry
    card: BlackBoxTaskCard
    actor_user_id: str
    idempotency_key: str
    submitted_output: dict[str, Any]
    cached_receipt: Optional[dict[str, Any]]


async def prepare_connector_callback(
    card_id: str, request: Request
) -> VerifiedConnectorCallback:
    """Read-only callback authorization, run under the runtime mutation lock.

    Keep the signed bytes intact and pass the verified inputs to the handler so
    authorization and execution use the same state within that lock.
    """
    rt = _rt(request)
    try:
        card = rt.human_tools.get_card(card_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    registry = rt.connectors
    if registry is None:
        raise HTTPException(
            status_code=403, detail="外部连接器回调验签未通过: EXTERNAL_BINDING_REQUIRED"
        )

    raw_body = await request.body()
    ts = request.headers.get("X-Arachne-Timestamp", "")
    sig = request.headers.get("X-Arachne-Signature", "")

    valid_sig, reason = registry.verify_callback_signature(
        slot_id=card.target_slot_id,
        timestamp=ts,
        signature=sig,
        raw_body=raw_body,
    )
    if not valid_sig:
        status_code = 401 if reason == "MISSING_SIGNATURE" else 403
        raise HTTPException(
            status_code=status_code,
            detail=f"外部连接器回调验签未通过: {reason}",
        )
    if not registry.was_dispatched(card_id):
        raise HTTPException(status_code=409, detail="尚无成功送达的外部请求，无法确认其回调")

    try:
        body: dict[str, Any] = json.loads(raw_body.decode("utf-8")) if raw_body else {}
    except Exception as exc:
        raise HTTPException(status_code=400, detail="回调请求体不是合法 JSON") from exc
    if not isinstance(body, dict) or body.get("card_id") != card_id or body.get("ticket_id") != card.ticket_id:
        raise HTTPException(status_code=403, detail="签名回调必须包含匹配的 card_id 和 ticket_id")

    idemp_key = (
        request.headers.get("X-Arachne-Idempotency-Key", "").strip()
        or str(body.get("idempotency_key") or "").strip()
        or f"CB_{card_id}"
    )

    raw_output = body.get("submitted_output")
    if isinstance(raw_output, dict):
        submitted_output = dict(raw_output)
    else:
        submitted_output = {
            k: v
            for k, v in body.items()
            if k not in ("idempotency_key", "actor_user_id", "submitted_output")
        }

    try:
        target_slot = rt.containers.get_slot(card.target_slot_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    actor_user_id = target_slot.occupant_id
    if not actor_user_id or (body.get("actor_user_id") and body["actor_user_id"] != actor_user_id):
        raise HTTPException(status_code=403, detail="回调操作人必须匹配已绑定的目标岗位")
    cached = registry.get_idempotent_receipt(card_id, idemp_key)
    if cached is not None:
        if card.submitted_output != submitted_output:
            raise HTTPException(status_code=409, detail="相同幂等键不能提交不同结果")
    verified = VerifiedConnectorCallback(
        runtime=rt, registry=registry, card=card, actor_user_id=actor_user_id,
        idempotency_key=idemp_key, submitted_output=submitted_output,
        cached_receipt=cached,
    )
    request.state.verified_connector_callback = verified
    return verified


@connector_router.post("/callback/{card_id}")
async def receive_connector_callback(card_id: str, request: Request) -> Any:
    verified = getattr(request.state, "verified_connector_callback", None)
    if verified is None or verified.card.card_id != card_id:
        verified = await prepare_connector_callback(card_id, request)
    rt, registry, card = verified.runtime, verified.registry, verified.card
    actor_user_id = verified.actor_user_id
    idemp_key = verified.idempotency_key
    submitted_output = verified.submitted_output
    if verified.cached_receipt is not None:
        return {**verified.cached_receipt, "idempotent_replay": True}

    await rt.spider.rehydrate_slot_nodes(
        [card.target_slot_id], reason="connector_callback"
    )
    res = await rt.spider.handle_human_tool_submission(
        actor_user_id=actor_user_id,
        card_id=card_id,
        submitted_output=submitted_output,
    )
    if not res["accepted"]:
        await rt.sync_persistence()
        return JSONResponse(
            status_code=422,
            content={
                "accepted": False,
                "validation_errors": res["validation_errors"],
                "card": res["card"].model_dump(),
                "ticket": res["ticket"].model_dump(),
            },
        )

    next_card = res.get("next_card")
    next_dispatch = await _dispatch_next_card_if_any(rt, registry, res, next_card)

    rt.vault.append_event(
        event_kind="EXTERNAL_CONNECTOR_CALLBACK_COMPLETED",
        subtree_root_id=res["ticket"].subtree_root_id,
        actor_slot_id=card.target_slot_id,
        payload={
            "card_id": card_id,
            "ticket_id": res["ticket"].ticket_id,
            "ticket_status": res["ticket"].status,
            "idempotency_key": idemp_key,
            "actor_user_id": actor_user_id,
        },
    )

    response_payload = {
        "accepted": True,
        "idempotent_replay": False,
        "idempotency_key": idemp_key,
        "card": res["card"].model_dump(),
        "ticket": res["ticket"].model_dump(),
        "next_card": next_card.model_dump() if next_card else None,
        "next_dispatch": next_dispatch,
    }
    registry.record_idempotent_receipt(card_id, idemp_key, response_payload)
    await rt.sync_persistence()
    return response_payload


async def _dispatch_next_card_if_any(
    rt: Any,
    registry: ExternalConnectorRegistry,
    res: dict[str, Any],
    next_card: Optional[BlackBoxTaskCard],
) -> Optional[dict[str, Any]]:
    if next_card is None or res.get("idempotent_replay"):
        return None
    fallback_fin_uid, _ = resolve_blackbox_user_and_slot(rt.containers)
    target_uid = fallback_fin_uid
    try:
        slot_obj = rt.containers.get_slot(next_card.target_slot_id)
        if slot_obj.occupant_id:
            target_uid = slot_obj.occupant_id
    except KeyError:
        pass
    if target_uid:
        await rt.wecom.push_interactive_card(
            target_user_id=target_uid,
            facade_bot="GOVERNANCE",
            card=next_card,
        )
    return await registry.dispatch_card_for_slot(next_card)


@connector_router.get("/adapters/wecom/callback")
async def verify_wecom_adapter_callback(request: Request) -> PlainTextResponse:
    _, registry = _get_registry(request)
    creds = registry.get_adapter_credentials("wecom_aes_callback")
    token = str(creds.get("token") or "").strip()
    aes_key = str(creds.get("encoding_aes_key") or "").strip()
    corp_id = str(creds.get("corp_id") or "").strip()
    if not (token and aes_key and corp_id):
        raise HTTPException(status_code=403, detail="WECOM_CREDENTIALS_NOT_CONFIGURED")
    qp = dict(request.query_params)
    try:
        plaintext = verify_wecom_url(
            msg_signature=str(qp.get("msg_signature") or ""),
            timestamp=str(qp.get("timestamp") or ""),
            nonce=str(qp.get("nonce") or ""),
            echostr=str(qp.get("echostr") or ""),
            token=token,
            encoding_aes_key=aes_key,
            corp_id=corp_id,
        )
    except AdapterVerificationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.reason) from exc
    return PlainTextResponse(content=plaintext, status_code=200)


@connector_router.post("/adapters/{adapter_id}/callback")
async def receive_adapter_callback(adapter_id: str, request: Request) -> Any:
    rt, registry = _get_registry(request)
    raw_body = await request.body()
    try:
        parsed = registry.verify_adapter_callback(
            adapter_id,
            headers=dict(request.headers),
            query_params=dict(request.query_params),
            raw_body=raw_body,
        )
    except AdapterVerificationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.reason) from exc
    except AdapterPayloadError as exc:
        return JSONResponse(
            status_code=422,
            content={"accepted": False, "validation_errors": exc.errors},
        )

    card_id = str(parsed.get("card_id") or "").strip()
    idemp_scope = card_id or f"ADAPTER_{parsed['adapter_id']}"
    idemp_key = str(parsed.get("idempotency_key") or "DEFAULT").strip()
    cached = registry.get_idempotent_receipt(idemp_scope, idemp_key)
    if cached is not None:
        if card_id and card_id in rt.human_tools._cards:
            existing_card = rt.human_tools.get_card(card_id)
            if existing_card.submitted_output != parsed.get("submitted_output"):
                raise HTTPException(status_code=409, detail="相同幂等键不能提交不同结果")
        elif cached.get("erp_status") != parsed.get("erp_status"):
            raise HTTPException(status_code=409, detail="相同幂等键不能提交不同结果")
        return {**cached, "idempotent_replay": True}

    if card_id and card_id in rt.human_tools._cards:
        card = rt.human_tools.get_card(card_id)
        if parsed.get("ticket_id") and parsed["ticket_id"] != card.ticket_id:
            raise HTTPException(status_code=403, detail="回调 ticket_id 与任务卡不匹配")
        try:
            target_slot = rt.containers.get_slot(card.target_slot_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        actor_user_id = target_slot.occupant_id
        if not actor_user_id or (
            parsed.get("actor_user_id") and parsed["actor_user_id"] != actor_user_id
        ):
            raise HTTPException(status_code=403, detail="回调操作人必须匹配目标岗位")
        submitted_output = parsed.get("submitted_output")
        if not isinstance(submitted_output, dict) or not submitted_output:
            return JSONResponse(
                status_code=422,
                content={"accepted": False, "validation_errors": ["回调缺少可提交的黑盒输出字段"]},
            )
        await rt.spider.rehydrate_slot_nodes(
            [card.target_slot_id], reason=f"adapter_{parsed['adapter_id']}_callback"
        )
        res = await rt.spider.handle_human_tool_submission(
            actor_user_id=actor_user_id,
            card_id=card_id,
            submitted_output=submitted_output,
        )
        if not res["accepted"]:
            await rt.sync_persistence()
            return JSONResponse(
                status_code=422,
                content={
                    "accepted": False,
                    "validation_errors": res["validation_errors"],
                    "card": res["card"].model_dump(),
                    "ticket": res["ticket"].model_dump(),
                },
            )
        next_card = res.get("next_card")
        next_dispatch = await _dispatch_next_card_if_any(rt, registry, res, next_card)
        rt.vault.append_event(
            event_kind="EXTERNAL_ADAPTER_CALLBACK_COMPLETED",
            subtree_root_id=res["ticket"].subtree_root_id,
            actor_slot_id=card.target_slot_id,
            payload={
                "adapter_id": parsed["adapter_id"],
                "card_id": card_id,
                "ticket_id": res["ticket"].ticket_id,
                "ticket_status": res["ticket"].status,
                "idempotency_key": idemp_key,
            },
        )
        response_payload = {
            "accepted": True,
            "idempotent_replay": False,
            "adapter_id": parsed["adapter_id"],
            "idempotency_key": idemp_key,
            "card": res["card"].model_dump(),
            "ticket": res["ticket"].model_dump(),
            "next_card": next_card.model_dump() if next_card else None,
            "next_dispatch": next_dispatch,
        }
        registry.record_idempotent_receipt(idemp_scope, idemp_key, response_payload)
        await rt.sync_persistence()
        return response_payload

    if card_id.startswith("CARD_"):
        raise HTTPException(status_code=404, detail=f"BlackBoxTaskCard {card_id} not found")

    rt.vault.append_event(
        event_kind="EXTERNAL_ADAPTER_CALLBACK_COMPLETED",
        subtree_root_id="root",
        actor_slot_id="EXTERNAL_ADAPTER",
        payload={
            "adapter_id": parsed["adapter_id"],
            "idempotency_key": idemp_key,
            "erp_status": parsed.get("erp_status"),
            "bill_no": parsed.get("bill_no"),
            "event_type": parsed.get("event_type"),
        },
    )
    response_payload = {
        "accepted": True,
        "idempotent_replay": False,
        **parsed,
    }
    registry.record_idempotent_receipt(idemp_scope, idemp_key, response_payload)
    await rt.sync_persistence()
    return response_payload

