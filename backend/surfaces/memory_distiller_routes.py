from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from core.security import get_authenticated_account
from core.topology_resolver import resolve_frontline_user_and_slot
from swarm.memory_distiller import EpisodicMemoryDistiller

memory_distiller_router = APIRouter(prefix="/api/v1/memory", tags=["memory"])


def _get_distiller(request: Request) -> tuple[Any, EpisodicMemoryDistiller]:
    rt = getattr(request.app.state, "runtime", None)
    if rt is not None:
        distiller = getattr(rt, "memory_distiller", None)
        if distiller is None:
            distiller = EpisodicMemoryDistiller(state=rt)
            setattr(rt, "memory_distiller", distiller)
        return rt, distiller

    distiller = getattr(request.app.state, "memory_distiller", None)
    if distiller is None:
        distiller = EpisodicMemoryDistiller()
        setattr(request.app.state, "memory_distiller", distiller)
    return None, distiller


def _resolve_target_slot(rt: Any, explicit_slot_id: Optional[str]) -> str:
    if explicit_slot_id:
        return explicit_slot_id
    if rt is not None and hasattr(rt, "containers"):
        _, sid = resolve_frontline_user_and_slot(rt.containers)
        if sid:
            return sid
    return "SLOT_BOSS"


def _require_real_account(request: Request) -> Any:
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="记忆操作需要有效的 Bearer 登录凭证")
    rt = getattr(request.app.state, "runtime", None)
    if rt is None:
        raise HTTPException(status_code=401, detail="无法验证登录凭证")
    try:
        return rt.auth_custody.resolve_bearer_token(header)
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=401, detail="登录凭证无效") from exc


def _authorize_management_actor(
    request: Request,
    rt: Any,
    distiller: EpisodicMemoryDistiller,
    explicit_actor_id: Optional[str],
) -> tuple[Optional[str], Optional[str]]:
    """Verify caller has management role (leader/manager/boss).

    Returns (effective_actor_id, explicit_proposer_id). In demo mode when no
    caller identity was supplied, explicit_proposer_id remains None so slot
    distillation attributes proposals to the slot occupant.
    """
    account = _require_real_account(request)
    if account is not None:
        if explicit_actor_id and explicit_actor_id.strip() != account.user_id:
            raise HTTPException(status_code=403, detail="操作身份与当前登录账号不匹配")
        if account.role_view not in ("leader", "manager", "boss"):
            raise HTTPException(
                status_code=403,
                detail="仅主管、经理或老板有权执行记忆蒸馏与零损交接",
            )
        return account.user_id, account.user_id

    containers = getattr(rt, "containers", None) if rt is not None else getattr(distiller, "_containers", None)
    clean_actor = (explicit_actor_id or "").strip()
    if clean_actor:
        if containers is None:
            raise HTTPException(status_code=403, detail="仅主管、经理或老板有权执行记忆蒸馏与零损交接")
        try:
            prof = containers.get_profile(clean_actor)
        except KeyError as exc:
            raise HTTPException(
                status_code=403,
                detail="仅主管、经理或老板有权执行记忆蒸馏与零损交接",
            ) from exc
        if prof.role_view not in ("leader", "manager", "boss"):
            raise HTTPException(
                status_code=403,
                detail="仅主管、经理或老板有权执行记忆蒸馏与零损交接",
            )
        return clean_actor, clean_actor

    raise HTTPException(status_code=403, detail="请明确指定有管理权限的操作人")


class DistillSlotMemoryPayload(BaseModel):
    slot_id: Optional[str] = None
    actor_user_id: Optional[str] = None
    auto_upgrade_balls: bool = True
    mint_candidate_ball: bool = True


class CandidateBallDecisionPayload(BaseModel):
    approve: bool = True
    reviewer_user_id: str = ""
    comment: str = ""
    role_view: str = "leader"


class ZeroLossHandoverPayload(BaseModel):
    slot_id: Optional[str] = None
    actor_user_id: Optional[str] = None
    outgoing_user_id: Optional[str] = None
    incoming_user_name: str = "新接替业务专员"
    incoming_user_id: Optional[str] = None
    auto_distill_first: bool = True
    initial_password: Optional[str] = None


@memory_distiller_router.post("/distill")
async def distill_slot_memory_endpoint(
    payload: DistillSlotMemoryPayload, request: Request
) -> dict[str, Any]:
    rt, distiller = _get_distiller(request)
    effective_actor_id, explicit_proposer_id = _authorize_management_actor(
        request, rt, distiller, payload.actor_user_id
    )
    target_sid = _resolve_target_slot(rt, payload.slot_id)
    _assert_actor_slot_scope(rt, distiller, effective_actor_id, target_sid)
    try:
        res = await distiller.distill_slot_memory(
            slot_id=target_sid,
            auto_upgrade_balls=payload.auto_upgrade_balls,
            mint_candidate_ball=payload.mint_candidate_ball,
            proposer_user_id=explicit_proposer_id,
        )
        if rt is not None and hasattr(rt, "sync_persistence"):
            await rt.sync_persistence()
        return res
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@memory_distiller_router.post("/zero-loss-handover")
async def zero_loss_handover_endpoint(
    payload: ZeroLossHandoverPayload, request: Request
) -> dict[str, Any]:
    rt, distiller = _get_distiller(request)
    effective_actor_id, _ = _authorize_management_actor(
        request, rt, distiller, payload.actor_user_id
    )
    target_sid = _resolve_target_slot(rt, payload.slot_id)
    _assert_actor_slot_scope(rt, distiller, effective_actor_id, target_sid)
    try:
        res = await distiller.execute_zero_loss_handover(
            slot_id=target_sid,
            outgoing_user_id=payload.outgoing_user_id,
            incoming_user_name=payload.incoming_user_name,
            incoming_user_id=payload.incoming_user_id,
            auto_distill_first=payload.auto_distill_first,
            actor_user_id=effective_actor_id,
            initial_password=payload.initial_password,
        )
        if rt is not None and hasattr(rt, "sync_persistence"):
            await rt.sync_persistence()
        return res
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _allowed_slots_for_account(rt: Any, account: Any) -> Optional[set[str]]:
    if account is None or account.role_view == "boss":
        return None
    if rt is None or not hasattr(rt, "containers"):
        return set()
    boss_slots = {
        p.slot_id for p in rt.containers.list_profiles() if p.role_view == "boss"
    } | {"SLOT_BOSS"}
    if account.role_view == "manager":
        try:
            own = rt.containers.get_profile(account.user_id)
            department = rt.containers.get_slot(own.slot_id).department
        except KeyError:
            return set()
        return {s.slot_id for s in rt.containers.list_slots()
                if s.department == department and s.slot_id not in boss_slots}
    if account.role_view == "leader":
        allowed: set[str] = set()
        try:
            allowed.add(rt.containers.get_profile(account.user_id).slot_id)
        except KeyError:
            pass
        auth_svc = getattr(rt, "auth_custody", None)
        if auth_svc is not None:
            for sub in auth_svc.get_subordinate_profiles(account.user_id):
                allowed.add(sub.slot_id)
            for uid, meta in getattr(auth_svc, "account_directory", {}).items():
                if isinstance(meta, dict) and meta.get("supervisor_id") == account.user_id:
                    try:
                        allowed.add(rt.containers.get_profile(uid).slot_id)
                    except KeyError:
                        pass
        return allowed - boss_slots
    return set()



def _assert_actor_slot_scope(rt: Any, distiller: EpisodicMemoryDistiller,
                             actor_id: Optional[str], target_sid: str) -> None:
    containers = getattr(distiller, "_containers", None)
    if not actor_id or containers is None or rt is None:
        raise HTTPException(status_code=403, detail="缺少岗位管理身份或授权范围")
    try:
        actor = containers.get_profile(actor_id)
        containers.get_slot(target_sid)
    except KeyError as exc:
        raise HTTPException(status_code=403, detail="岗位或操作人无法验证") from exc
    directory = getattr(getattr(rt, "auth_custody", None), "account_directory", {})
    meta = directory.get(actor_id, {})
    if isinstance(meta, dict) and (meta.get("_disabled") or meta.get("is_active") is False):
        raise HTTPException(status_code=403, detail="操作人账号已停用")
    allowed = _allowed_slots_for_account(rt, actor)
    if allowed is not None and target_sid not in allowed:
        raise HTTPException(status_code=403, detail="当前账号无权管理目标岗位")

def _is_ultra_secret_ball(rt: Any, ball_id: Optional[str]) -> bool:
    if not ball_id or rt is None or not hasattr(rt, "particles"):
        return False
    ball = rt.particles.get_ball(ball_id)
    return ball is not None and (ball.ball_type == "REDLINE" or ball.sensitivity_level >= 5)


@memory_distiller_router.get("/crystals")
async def list_memory_crystals_endpoint(
    request: Request,
    slot_id: Optional[str] = Query(default=None),
) -> dict[str, Any]:
    rt, distiller = _get_distiller(request)
    account = get_authenticated_account(request)
    res = distiller.list_crystals(slot_id=slot_id)
    allowed_slots = _allowed_slots_for_account(rt, account)
    if allowed_slots is not None:
        filtered_crystals = [
            c
            for c in res.get("crystals", [])
            if c.get("slot_id") in allowed_slots
            and not _is_ultra_secret_ball(rt, c.get("upgraded_ball_id"))
        ]
        res["crystals"] = filtered_crystals
        res["total_crystals"] = len(filtered_crystals)
        res["distillation_runs"] = [
            r
            for r in res.get("distillation_runs", [])
            if r.get("slot_id") in allowed_slots
        ]
        res["handover_records"] = [
            h
            for h in res.get("handover_records", [])
            if h.get("slot_id") in allowed_slots
        ]
    return res


@memory_distiller_router.get("/candidate-balls")
async def list_candidate_balls_endpoint(
    request: Request,
    slot_id: Optional[str] = Query(default=None),
) -> dict[str, Any]:
    rt, distiller = _get_distiller(request)
    account = get_authenticated_account(request)
    res = distiller.list_candidate_balls(slot_id=slot_id)
    allowed_slots = _allowed_slots_for_account(rt, account)
    if allowed_slots is not None:
        filtered_items = [
            it
            for it in res.get("candidate_balls", [])
            if it.get("target_slot_id") in allowed_slots
            and it.get("ball_type") != "REDLINE"
            and not _is_ultra_secret_ball(rt, it.get("ball_id"))
        ]
        res["candidate_balls"] = filtered_items
        res["total"] = len(filtered_items)
        res["pending_count"] = sum(
            1 for it in filtered_items if it.get("status") == "CANDIDATE"
        )
    return res


@memory_distiller_router.post("/candidate-balls/{ball_id}/decide")
async def decide_candidate_ball_endpoint(
    ball_id: str,
    payload: CandidateBallDecisionPayload,
    request: Request,
) -> dict[str, Any]:
    rt, distiller = _get_distiller(request)
    account = _require_real_account(request)
    if account is not None:
        effective_role = account.role_view
        effective_reviewer = account.user_id
    else:
        clean_reviewer = (payload.reviewer_user_id or "").strip()
        auth_svc = getattr(rt, "auth_custody", None) if rt is not None else None
        containers = (
            getattr(rt, "containers", None)
            if rt is not None
            else getattr(distiller, "_containers", None)
        )
        if clean_reviewer:
            if auth_svc is not None:
                meta = getattr(auth_svc, "account_directory", {}).get(clean_reviewer, {})
                if isinstance(meta, dict) and (
                    meta.get("_disabled") or meta.get("is_active") is False
                ):
                    raise HTTPException(
                        status_code=403,
                        detail=f"账号 {clean_reviewer} 已停用或交接封存，无权审批",
                    )
            if containers is None:
                raise HTTPException(
                    status_code=403,
                    detail="未知审批人账号，拒绝审批",
                )
            try:
                prof = containers.get_profile(clean_reviewer)
            except KeyError as exc:
                raise HTTPException(
                    status_code=403,
                    detail=f"未知审批人账号 {clean_reviewer}，拒绝审批",
                ) from exc
            effective_role = prof.role_view
            effective_reviewer = prof.user_id
        else:
            raise HTTPException(status_code=403, detail="请明确指定有管理权限的审核人")
    if effective_role not in ("boss", "manager", "leader"):
        raise HTTPException(
            status_code=403,
            detail="仅分管组长、部门经理或总控有权审核挂载蒸馏候选知识球",
        )
    ball = distiller._particles.get_ball(ball_id)
    if ball is None:
        raise HTTPException(status_code=404, detail="候选模块不存在")
    candidate_meta = distiller._candidate_balls.get(ball_id, {})
    target_sid = str(candidate_meta.get("target_slot_id") or "")
    if not target_sid:
        owners = [sid for sid in ball.owner_slot_ids if sid != "SLOT_BOSS"]
        target_sid = owners[0] if len(owners) == 1 else ""
    _assert_actor_slot_scope(rt, distiller, effective_reviewer, target_sid)
    try:
        res = await distiller.decide_candidate_ball(
            ball_id=ball_id,
            approve=payload.approve,
            reviewer_user_id=effective_reviewer,
            comment=payload.comment,
        )
        if rt is not None and hasattr(rt, "sync_persistence"):
            await rt.sync_persistence()
        return res
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
