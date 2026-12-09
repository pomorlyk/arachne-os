"""FastAPI endpoints for the Arachne 2.0 Prokaryote Micro-Kernel & Passive ECM Wakeup Pump."""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from core.security import get_authenticated_account, require_roles
from prokaryote import (
    BallType,
    CallerIdentity,
    ContextBudgetExceededError,
    MinimalCellKernel,
    PheromoneTuple,
    PlasmidBall,
    UnitSlot,
    list_builtin_plasmid_packs,
    list_enterprise_plasmid_packs,
    summarize_strangler_migration,
    verify_plasmid_pack,
)

prokaryote_router = APIRouter(prefix="/api/v1/prokaryote", tags=["prokaryote"])


class ProkaryoteStepRequest(BaseModel):
    subtree_id: str = Field(..., min_length=1, max_length=128)
    event_kind: str = Field(..., min_length=1, max_length=64)
    slot_id: Optional[str] = None
    payload: dict[str, Any] = Field(default_factory=dict)
    fence_ver: Optional[int] = None


class ProkaryoteResumeRequest(BaseModel):
    evidence_ref: Optional[str] = None
    reviewer_slot_id: Optional[str] = None


def _build_kernel_for_slot(rt: Any, slot_id: str, actor_user_id: str, role_view: str) -> MinimalCellKernel:
    ecm = rt.prokaryote_ecm
    host = rt.prokaryote_host_e11
    try:
        core_slot = rt.containers.get_slot(slot_id)
        prok_slot = UnitSlot(
            slot_id=core_slot.slot_id,
            role_view=role_view,
            owner_user_id=core_slot.occupant_id or actor_user_id,
            native_ball_ids=set(rt.containers.get_effective_ball_ids(core_slot.slot_id)),
        )
    except KeyError:
        prok_slot = UnitSlot(slot_id=slot_id, role_view=role_view, owner_user_id=actor_user_id)

    store: dict[str, PlasmidBall] = {}
    for ball in rt.particles.list_all_balls():
        btype_raw = str(getattr(ball, "ball_type", "DATA")).upper()
        try:
            btype = BallType(btype_raw)
        except ValueError:
            btype = BallType.DATA
        store[ball.ball_id] = PlasmidBall(
            ball_id=ball.ball_id,
            ball_type=btype,
            role_views=tuple(getattr(ball, "domain_tags", ()) or ()),
            holder_slots=tuple(getattr(ball, "owner_slot_ids", ()) or ()),
            payload=getattr(ball, "content", "") or ball.ball_id,
            version=int(getattr(ball, "version", 1) or 1),
            status=str(getattr(ball, "status", "ACTIVE")),
            redline_keywords=tuple(getattr(ball, "redline_keywords", ()) or ()),
        )

    def _owner_role(sid: str) -> str:
        try:
            s = rt.containers.get_slot(sid)
            return rt.containers.get_profile(s.occupant_id).role_view
        except KeyError:
            return "employee"

    return MinimalCellKernel(prok_slot, store, ecm.ledger, ecm, _owner_role, host)


@prokaryote_router.get("/status")
async def get_prokaryote_status(request: Request) -> dict[str, Any]:
    get_authenticated_account(request)
    rt = request.app.state.runtime
    ecm = rt.prokaryote_ecm
    pending = [w for w in ecm.wakeup_queue if w.get("wakeup_id") not in ecm.processed_wakeups]
    builtin_count = len(list_builtin_plasmid_packs())
    enterprise_count = len(list_enterprise_plasmid_packs())
    storage_backend = (
        rt.hot_store.backend.status_summary()
        if hasattr(getattr(rt, "hot_store", None), "backend")
        else {"backend_name": "SQLiteStateStore", "dialect": "sqlite"}
    )
    adapter_count = (
        len(rt.connectors.list_adapters())
        if getattr(rt, "connectors", None) is not None and hasattr(rt.connectors, "list_adapters")
        else 0
    )
    return {
        "tuples": {k: {"state": t.state, "case_epoch": t.case_epoch, "frozen": t.frozen} for k, t in ecm.tuples.items()},
        "wakeup_queue_len": len(ecm.wakeup_queue),
        "pending_wakeups": pending,
        "processed_wakeups_count": len(ecm.processed_wakeups),
        "ingested_docs_count": len(ecm.ingested_documents),
        "ledger": {
            "limit": str(ecm.ledger.limit),
            "used": str(ecm.ledger.used),
            "free": str(ecm.ledger.free),
            "frozen": ecm.ledger.frozen,
        },
        "audit_counters": dict(ecm.audit_counters),
        "storage_backend": storage_backend,
        "plasmid_counts": {
            "builtin": builtin_count,
            "enterprise": enterprise_count,
            "total": builtin_count + enterprise_count,
        },
        "adapter_count": adapter_count,
        "strangler_migration": summarize_strangler_migration(),
    }


@prokaryote_router.post("/step")
async def step_prokaryote_cell(body: ProkaryoteStepRequest, request: Request) -> dict[str, Any]:
    account = require_roles(request, "leader", "manager", "boss")
    if account is None:
        raise HTTPException(status_code=401, detail="需要有效登录账号执行原核步进")
    rt = request.app.state.runtime
    slot_id = body.slot_id or account.slot_id
    kernel = _build_kernel_for_slot(rt, slot_id, account.user_id, account.role_view)
    return kernel.step(
        body.subtree_id,
        body.event_kind,
        actor_user_id=kernel.slot.owner_user_id,
        payload=body.payload,
        fence_ver=body.fence_ver,
    )


@prokaryote_router.post("/pump/tick")
async def tick_prokaryote_pump(request: Request) -> dict[str, Any]:
    account = require_roles(request, "leader", "manager", "boss")
    if account is None:
        raise HTTPException(status_code=401, detail="需要有效登录账号触发事件泵")
    rt = request.app.state.runtime
    ecm = rt.prokaryote_ecm

    def _handle_wakeup(item: dict[str, Any]) -> dict[str, Any]:
        payload = dict(item.get("payload") or {})
        target_id = str(item.get("target_id") or "")
        rev_slot = str(payload.get("reviewer_slot_id") or account.slot_id)
        rev_user = str(payload.get("reviewer_id") or account.user_id)
        payload.setdefault("reviewer_id", rev_user)
        payload.setdefault("reviewer_slot_id", rev_slot)
        if target_id not in ecm.tuples:
            ecm.tuples[target_id] = PheromoneTuple(target_id, str(payload.get("parent_revision", "1")), rev_slot, state="PENDING")
        kernel = _build_kernel_for_slot(rt, rev_slot, rev_user, account.role_view)
        return kernel.step(
            target_id,
            str(item.get("event_type") or "FOLLOWUP_RESOLVED"),
            actor_user_id=kernel.slot.owner_user_id,
            payload=payload,
        )

    outcomes = rt.prokaryote_pump.tick(_handle_wakeup)
    pending_after = len([w for w in ecm.wakeup_queue if w.get("wakeup_id") not in ecm.processed_wakeups])
    return {"processed": len(outcomes), "outcomes": outcomes, "pending_after": pending_after}


@prokaryote_router.post("/followups/{parent_ticket_id}/resume")
async def resume_prokaryote_followup(
    parent_ticket_id: str,
    request: Request,
    body: Optional[ProkaryoteResumeRequest] = None,
) -> dict[str, Any]:
    account = require_roles(request, "leader", "manager", "boss")
    if account is None:
        raise HTTPException(status_code=401, detail="需要有效登录账号恢复工单")
    rt = request.app.state.runtime
    ecm = rt.prokaryote_ecm
    matching = [w for w in ecm.wakeup_queue if w.get("target_id") == parent_ticket_id and w.get("wakeup_id") not in ecm.processed_wakeups]
    if matching:
        item = matching[-1]
        payload = dict(item.get("payload") or {})
        if body and body.evidence_ref:
            payload["evidence_ref"] = body.evidence_ref
        rev_slot = (body.reviewer_slot_id if body and body.reviewer_slot_id else None) or str(payload.get("reviewer_slot_id") or account.slot_id)
        rev_user = str(payload.get("reviewer_id") or account.user_id)
        payload.setdefault("reviewer_id", rev_user)
        payload.setdefault("reviewer_slot_id", rev_slot)
        kernel = _build_kernel_for_slot(rt, rev_slot, rev_user, account.role_view)
        res = kernel.step(parent_ticket_id, "FOLLOWUP_RESOLVED", actor_user_id=kernel.slot.owner_user_id, payload=payload)
        ecm.processed_wakeups.add(str(item["wakeup_id"]))
        return {"resumed_from": "wakeup_queue", "wakeup_id": item["wakeup_id"], "result": res}

    if body and body.evidence_ref:
        slot_id = body.reviewer_slot_id or account.slot_id
        kernel = _build_kernel_for_slot(rt, slot_id, account.user_id, account.role_view)
        res = kernel.step(
            parent_ticket_id,
            "FOLLOWUP_RESOLVED",
            actor_user_id=kernel.slot.owner_user_id,
            payload={"tuple_id": parent_ticket_id, "evidence_ref": body.evidence_ref, "reviewer_id": account.user_id},
        )
        return {"resumed_from": "direct", "result": res}

    raise HTTPException(status_code=404, detail=f"未找到父工单 {parent_ticket_id} 的待唤醒补证记录")


class MCPCallRequest(BaseModel):
    args: dict[str, Any] = Field(default_factory=dict)


class PlasmidExecuteRequest(BaseModel):
    payload: dict[str, Any] = Field(default_factory=dict)
    context: Optional[dict[str, Any]] = None
    slot_id: Optional[str] = None
    blind_review: bool = False


@prokaryote_router.get("/mcp/catalog")
async def get_prokaryote_mcp_catalog(request: Request) -> dict[str, Any]:
    get_authenticated_account(request)
    rt = request.app.state.runtime
    return {"servers": rt.prokaryote_mcp.list_catalog()}


@prokaryote_router.post("/mcp/{server}/{tool}")
async def call_prokaryote_mcp_tool(
    server: str, tool: str, body: MCPCallRequest, request: Request
) -> dict[str, Any]:
    if server == "chemotaxis-probe-mcp":
        account = get_authenticated_account(request)
    else:
        account = require_roles(request, "leader", "manager", "boss")
    if account is None:
        raise HTTPException(status_code=401, detail="需要有效登录账号调用 MCP 工具")
    rt = request.app.state.runtime
    caller = CallerIdentity(user_id=account.user_id, slot_id=account.slot_id, role_view=account.role_view)
    try:
        result = rt.prokaryote_mcp.dispatch(server, tool, body.args, caller=caller)
    except ContextBudgetExceededError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    return {"server": server, "tool": tool, "result": result}


@prokaryote_router.get("/plasmids")
async def list_prokaryote_plasmids(
    request: Request, scope: str = "builtin"
) -> dict[str, Any]:
    get_authenticated_account(request)
    rt = request.app.state.runtime

    def _serialize(packs: list[Any]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for pack in packs:
            verification = verify_plasmid_pack(pack, rt.prokaryote_host_e11)
            out.append({
                "plasmid_id": pack.plasmid_id,
                "version": pack.version,
                "ball_type": pack.ball_type,
                "title": pack.manifest.get("title", pack.plasmid_id),
                "untrusted_prompt": pack.untrusted_prompt,
                "skill_md_lines": pack.skill_md_lines,
                "data_requirements": pack.data_requirements,
                "verification": verification,
            })
        return out

    builtin_items = _serialize(list_builtin_plasmid_packs())
    enterprise_items = _serialize(list_enterprise_plasmid_packs())
    all_items = builtin_items + enterprise_items
    normalized_scope = scope.strip().lower()
    if normalized_scope == "all":
        selected = all_items
    elif normalized_scope == "enterprise":
        selected = enterprise_items
    else:
        selected = builtin_items
    return {
        "plasmids": selected,
        "enterprise_plasmids": enterprise_items,
        "total_plasmids": len(all_items),
        "scope": normalized_scope or "builtin",
    }


@prokaryote_router.post("/plasmids/{plasmid_id}/execute")
async def execute_prokaryote_plasmid(
    plasmid_id: str, body: PlasmidExecuteRequest, request: Request
) -> dict[str, Any]:
    account = require_roles(request, "leader", "manager", "boss")
    if account is None:
        raise HTTPException(status_code=401, detail="需要有效登录账号执行质粒")
    rt = request.app.state.runtime
    caller = CallerIdentity(user_id=account.user_id, slot_id=account.slot_id, role_view=account.role_view)
    try:
        res = rt.prokaryote_mcp.dispatch(
            "cleanroom-enzyme-mcp",
            "run_enzyme",
            {
                "plasmid_id": plasmid_id,
                "payload": body.payload,
                "context": body.context or {},
                "slot_id": body.slot_id or account.slot_id,
                "blind_review": body.blind_review,
            },
            caller=caller,
        )
    except ContextBudgetExceededError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    return {"plasmid_id": plasmid_id, "result": res}
