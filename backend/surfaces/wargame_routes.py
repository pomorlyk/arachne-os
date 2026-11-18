from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Optional
import uuid

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from core.schemas import CapabilityBall
from core.simulation_workspace import get_simulation_runtime
from core.topology_resolver import resolve_executive_slots
from swarm.monte_carlo_wargame import MonteCarloWargameEngine

wargame_router = APIRouter(prefix="/api/v1/wargame", tags=["wargame"])


async def _get_wargame_engine(request: Request) -> tuple[Any, MonteCarloWargameEngine]:
    rt = await get_simulation_runtime(request.app.state.runtime)
    return rt, rt.wargame_engine


class WargameSimulatePayload(BaseModel):
    scenario_id_or_custom: Optional[str] = None
    scenario_id: Optional[str] = None
    custom_scenario: Optional[str] = None
    custom_title: Optional[str] = None
    custom_description: Optional[str] = None
    shock_parameters: Optional[dict[str, float]] = None
    horizon_days: int = Field(default=30, ge=7, le=180)
    monte_carlo_paths: int = Field(default=20, ge=5, le=100)
    auto_forge_defensive_balls: bool = True


@wargame_router.get("/scenarios")
async def list_black_swan_scenarios(request: Request) -> dict[str, Any]:
    scenarios = MonteCarloWargameEngine().get_black_swan_scenarios()
    return {"count": len(scenarios), "scenarios": scenarios}


def _sync_forged_candidates_to_live_pending_pool(
    live_rt: Any, sim_rt: Any, forged_balls: list[dict[str, Any]]
) -> None:
    """将沙盘锻造的防御候选球同步写入主运行时待审候选池（status='CANDIDATE'，不自动挂载生产槽位）。"""
    if live_rt is None or not forged_balls or not hasattr(live_rt, "particles"):
        return
    live_sb = Path(live_rt.settings.sandbox_workspace_dir)
    sim_sb = Path(sim_rt.settings.sandbox_workspace_dir)
    live_sb.mkdir(parents=True, exist_ok=True)

    boss_slots, mgr_slots = resolve_executive_slots(live_rt.containers)
    proposer_id = ""
    for sid in [*boss_slots, *mgr_slots]:
        try:
            bs = live_rt.containers.get_slot(sid)
            if bs and bs.occupant_id in live_rt.containers._profiles:
                proposer_id = bs.occupant_id
                break
        except KeyError:
            continue
    if not proposer_id:
        profiles = live_rt.containers.list_profiles()
        if profiles:
            proposer_id = profiles[0].user_id

    valid_live_slots = {s.slot_id for s in live_rt.containers.list_slots()}
    fallback_target_slot = (
        boss_slots[0]
        if boss_slots
        else (
            mgr_slots[0]
            if mgr_slots
            else (next(iter(valid_live_slots), "SLOT_BOSS"))
        )
    )

    for item in forged_balls:
        bid = str(item.get("ball_id", ""))
        if not bid:
            continue
        exec_rel = item.get("executable_code_path")
        code_text = item.get("generated_code")
        if exec_rel:
            src_file = sim_sb / str(exec_rel)
            dst_file = live_sb / str(exec_rel)
            if src_file.exists():
                code_text = src_file.read_text(encoding="utf-8")
                dst_file.write_text(code_text, encoding="utf-8")
            elif code_text:
                dst_file.write_text(str(code_text), encoding="utf-8")

        raw_owners = [sid for sid in (item.get("owner_slot_ids") or []) if sid in valid_live_slots]
        raw_targets = [sid for sid in (item.get("proposed_target_slots") or []) if sid in valid_live_slots]
        resolved_target_slot = (
            raw_targets[0]
            if raw_targets
            else (raw_owners[0] if raw_owners else fallback_target_slot)
        )
        effective_owner_slots = list(dict.fromkeys([*raw_owners, resolved_target_slot]))

        if live_rt.particles.get_ball(bid) is None:
            ball = CapabilityBall(
                ball_id=bid,
                ball_type=item["ball_type"],
                title=item["title"],
                domain_tags=list(item.get("domain_tags", [])),
                sensitivity_level=int(item.get("sensitivity_level", 3)),
                owner_slot_ids=effective_owner_slots,
                content=str(item.get("content", "")),
                redline_keywords=list(item.get("redline_keywords", [])),
                executable_code_path=exec_rel,
                status="CANDIDATE",
            )
            live_rt.particles.register_ball(ball, record_to_vault=False)

        if (
            item.get("ball_type") == "SKILL"
            and code_text
            and getattr(live_rt, "arena", None) is not None
        ):
            live_rt.arena.register_candidate(
                proposal_id=f"PROP_{uuid.uuid4().hex[:8].upper()}",
                ball_id=bid,
                source_hash=hashlib.sha256(str(code_text).encode()).hexdigest(),
                source_code=str(code_text),
                proposer_id=proposer_id,
                target_slot_id=resolved_target_slot,
            )


@wargame_router.post("/simulate")
async def run_wargame_simulation_endpoint(
    payload: WargameSimulatePayload, request: Request
) -> dict[str, Any]:
    rt, engine = await _get_wargame_engine(request)
    target_scenario = (payload.scenario_id_or_custom or payload.scenario_id
                       or payload.custom_scenario or "swan_raw_material_surge")
    try:
        async with rt.simulation_operation_lock:
            result = await engine.run_wargame_simulation(
                scenario_id_or_custom=target_scenario, horizon_days=payload.horizon_days,
                monte_carlo_paths=payload.monte_carlo_paths,
                auto_forge_defensive_balls=payload.auto_forge_defensive_balls,
                custom_title=payload.custom_title, custom_description=payload.custom_description,
                shock_parameters=payload.shock_parameters)
        live_rt = getattr(request.app.state, "runtime", None)
        forged_list = result.get("forged_defensive_balls") or result.get("forged_balls") or []
        if payload.auto_forge_defensive_balls and forged_list and live_rt is not None:
            if hasattr(live_rt, "mutation_scope"):
                async with live_rt.mutation_scope():
                    _sync_forged_candidates_to_live_pending_pool(live_rt, rt, forged_list)
                    if hasattr(live_rt, "sync_persistence"):
                        await live_rt.sync_persistence()
            else:
                _sync_forged_candidates_to_live_pending_pool(live_rt, rt, forged_list)
                if hasattr(live_rt, "sync_persistence"):
                    await live_rt.sync_persistence()
        return result
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@wargame_router.get("/history")
async def get_wargame_history_endpoint(request: Request) -> dict[str, Any]:
    rt, engine = await _get_wargame_engine(request)
    return {**engine.get_history(), "run_id": rt.simulation_scope["run_id"], "scope": rt.simulation_scope}
