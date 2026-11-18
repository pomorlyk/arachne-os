from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from core.security import get_authenticated_account
from swarm.cave_explorer import CaveExplorationEngine

exploration_router = APIRouter(tags=["cave_exploration"])


def _get_engine(request: Request) -> tuple[Any, CaveExplorationEngine]:
    rt = request.app.state.runtime
    engine = getattr(rt, "cave_explorer", None)
    if engine is None:
        engine = CaveExplorationEngine(runtime=rt)
        setattr(rt, "cave_explorer", engine)
    return rt, engine


def _extract_auth_context(request: Request) -> tuple[Optional[str], Optional[str], str]:
    account = get_authenticated_account(request)
    header = request.headers.get("authorization") or ""
    token: Optional[str] = None
    if header.lower().startswith("bearer "):
        token = header.split(" ", 1)[1].strip() or None
    user_id = account.user_id if account is not None else None
    role_view = account.role_view if account is not None else "employee"
    return token, user_id, role_view


class EmptyShellPayload(BaseModel):
    enterprise_name: str = "待探索企业"


class ScoutPayload(BaseModel):
    enterprise_name: str
    raw_org_material: str


class PlantTorchPayload(BaseModel):
    target_node_id: str
    raw_sop_text: str = ""


class WithdrawTorchPayload(BaseModel):
    target_node_id: str


@exploration_router.get("/api/v1/exploration/map")
async def get_exploration_map(request: Request) -> dict[str, Any]:
    _, engine = _get_engine(request)
    _, _, role_view = _extract_auth_context(request)
    return await engine.get_cave_map_state(role_view=role_view)


@exploration_router.post("/api/v1/exploration/empty-shell")
async def reset_to_empty_shell(
    payload: EmptyShellPayload, request: Request
) -> dict[str, Any]:
    rt, engine = _get_engine(request)
    token, user_id, role_view = _extract_auth_context(request)
    res = await engine.reset_to_empty_shell(
        enterprise_name=payload.enterprise_name,
        preserve_session_token=token,
        preserve_user_id=user_id,
        role_view=role_view,
    )
    if hasattr(rt, "sync_persistence"):
        await rt.sync_persistence(override_mode=res.get("mode"))
    return res


@exploration_router.post("/api/v1/exploration/scout")
async def scout_organization(
    payload: ScoutPayload, request: Request
) -> dict[str, Any]:
    rt, engine = _get_engine(request)
    token, user_id, role_view = _extract_auth_context(request)
    try:
        res = await engine.scout_organization_structure(
            enterprise_name=payload.enterprise_name,
            raw_org_material=payload.raw_org_material,
            preserve_session_token=token,
            preserve_user_id=user_id,
            role_view=role_view,
        )
        if hasattr(rt, "sync_persistence"):
            await rt.sync_persistence(override_mode=res.get("mode"))
        return res
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@exploration_router.post("/api/v1/exploration/plant-torch")
async def plant_torch_on_node(
    payload: PlantTorchPayload, request: Request
) -> dict[str, Any]:
    rt, engine = _get_engine(request)
    _, _, role_view = _extract_auth_context(request)
    try:
        res = await engine.plant_torch_and_weave(
            target_node_id=payload.target_node_id,
            raw_sop_text=payload.raw_sop_text,
            role_view=role_view,
        )
        if hasattr(rt, "sync_persistence"):
            await rt.sync_persistence(override_mode=res.get("mode"))
        return res
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@exploration_router.post("/api/v1/exploration/withdraw-torch")
async def withdraw_torch_from_node(
    payload: WithdrawTorchPayload, request: Request
) -> dict[str, Any]:
    rt, engine = _get_engine(request)
    _, _, role_view = _extract_auth_context(request)
    try:
        res = await engine.withdraw_torch(
            target_node_id=payload.target_node_id,
            role_view=role_view,
        )
        if hasattr(rt, "sync_persistence"):
            await rt.sync_persistence(override_mode=res.get("mode"))
        return res
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
