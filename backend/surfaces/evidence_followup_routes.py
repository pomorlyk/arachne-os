from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from core.security import get_authenticated_account
from swarm.evidence_followup import (
    EvidenceConflict,
    SUBJECT_REF,
    assigned_reviewer,
    followup_view,
    get_followup_parent,
    resolve_evidence_followup,
    supplement_subject,
)


evidence_followup_router = APIRouter(prefix="/api/v1/evidence-followups")


class EvidenceSourceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_kind: Literal["DATA_BALL", "VERIFIED_ORDER_TICKET"]
    source_ref: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{1,95}$")


class EvidenceSubjectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subject_ref: str = Field(min_length=2, max_length=71)

    @field_validator("subject_ref")
    @classmethod
    def validate_subject_ref(cls, value: str) -> str:
        if not SUBJECT_REF.fullmatch(value):
            raise ValueError("事项编号仅支持字母、数字、下划线、连字符或 SHA-256 指纹")
        return value


def _account(request: Request):
    account = get_authenticated_account(request)
    if account is None or not request.headers.get("authorization"):
        raise HTTPException(status_code=401, detail="请登录后查看或处理证据补查")
    return account


@evidence_followup_router.get("")
async def list_evidence_followups(request: Request):
    rt = request.app.state.runtime
    if hasattr(rt, "_transactions"):
        async with rt._transactions.lock:
            return await _list_evidence_followups(request, rt)
    return await _list_evidence_followups(request, rt)


async def _list_evidence_followups(request: Request, rt):
    account = _account(request)
    followups = []
    for child in await rt.hot_store.list_tickets():
        if account.user_id != child.initiator_id and account.slot_id != child.assigned_approver_slot:
            continue
        parent = await get_followup_parent(rt.hot_store, child)
        if parent is not None and (
            account.user_id == parent.initiator_id or assigned_reviewer(rt, child, parent, account)
        ):
            view = followup_view(child, parent)
            view["can_resolve"] = (
                view["status"] == "OPEN" and view["subject_ref"] is not None
                and assigned_reviewer(rt, child, parent, account)
            )
            view["can_identify"] = (
                view["status"] == "OPEN" and view["subject_ref"] is None
                and account.user_id == parent.initiator_id
            )
            followups.append(view)
    return {"followups": followups}


@evidence_followup_router.post("/{followup_id}/resolve")
async def resolve_followup(followup_id: str, req: EvidenceSourceRequest, request: Request):
    rt = request.app.state.runtime
    account = _account(request)
    child = await rt.hot_store.get_ticket(followup_id)
    parent = await get_followup_parent(rt.hot_store, child) if child is not None else None
    if parent is None:
        raise HTTPException(status_code=404, detail="找不到可处理的证据补查工单")
    try:
        return await resolve_evidence_followup(
            rt, child, parent, account, source_kind=req.source_kind, source_ref=req.source_ref,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except EvidenceConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@evidence_followup_router.post("/{followup_id}/identify")
async def add_followup_subject(followup_id: str, req: EvidenceSubjectRequest, request: Request):
    rt = request.app.state.runtime
    account = _account(request)
    child = await rt.hot_store.get_ticket(followup_id)
    parent = await get_followup_parent(rt.hot_store, child) if child is not None else None
    if parent is None:
        raise HTTPException(status_code=404, detail="找不到可处理的证据补查工单")
    try:
        return await supplement_subject(rt, child, parent, account, req.subject_ref)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except EvidenceConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
