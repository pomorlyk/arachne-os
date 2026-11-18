from __future__ import annotations

from typing import Any, Literal, Optional
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from core.simulation_workspace import get_simulation_runtime, get_simulation_status_readonly

sim_telemetry_router = APIRouter(tags=["simulation_and_telemetry"])


class LLMConfigUpdateRequest(BaseModel):
    mode: Literal["DETERMINISTIC", "LIVE"] = "DETERMINISTIC"
    provider: Optional[str] = None
    api_key: Optional[str] = None
    keep_existing_key: bool = True
    base_url: Optional[str] = None
    model_l2_fast: Optional[str] = None
    model_l3_reasoner: Optional[str] = None


class LLMProbeRequest(BaseModel):
    mode: Optional[Literal["DETERMINISTIC", "LIVE"]] = None
    provider: Optional[str] = None
    api_key: Optional[str] = None
    keep_existing_key: bool = True
    base_url: Optional[str] = None
    model_l2_fast: Optional[str] = None


def _rt(request: Request) -> Any:
    return request.app.state.runtime


@sim_telemetry_router.get("/api/v1/simulation/status")
async def get_simulation_status(request: Request) -> dict[str, Any]:
    return await get_simulation_status_readonly(_rt(request))


@sim_telemetry_router.post("/api/v1/simulation/step")
async def step_day_simulation(request: Request) -> dict[str, Any]:
    rt = await get_simulation_runtime(_rt(request))
    async with rt.simulation_operation_lock:
        return await rt.day_sim.step_next()


@sim_telemetry_router.post("/api/v1/simulation/run-full-day")
async def run_full_day_simulation(request: Request) -> dict[str, Any]:
    rt = await get_simulation_runtime(_rt(request))
    async with rt.simulation_operation_lock:
        return await rt.day_sim.run_full_day()


@sim_telemetry_router.post("/api/v1/simulation/reset")
async def reset_day_simulation(request: Request) -> dict[str, Any]:
    rt = await get_simulation_runtime(_rt(request), reset=True)
    return rt.day_sim.get_status()


@sim_telemetry_router.get("/api/v1/llm/telemetry")
async def get_llm_telemetry(request: Request) -> dict[str, Any]:
    return _rt(request).llm_gateway.get_telemetry_snapshot()


@sim_telemetry_router.get("/api/v1/llm/config")
async def get_llm_config(request: Request) -> dict[str, Any]:
    return _rt(request).llm_gateway.get_public_config()


@sim_telemetry_router.post("/api/v1/llm/config")
async def update_llm_config(payload: LLMConfigUpdateRequest, request: Request) -> dict[str, Any]:
    rt = _rt(request)
    try:
        return await rt.llm_gateway.reconfigure(
            mode=payload.mode,
            provider=payload.provider,
            api_key=payload.api_key,
            keep_existing_key=payload.keep_existing_key,
            base_url=payload.base_url,
            model_l2_fast=payload.model_l2_fast,
            model_l3_reasoner=payload.model_l3_reasoner,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@sim_telemetry_router.post("/api/v1/llm/probe")
async def probe_llm_connection(payload: LLMProbeRequest, request: Request) -> dict[str, Any]:
    rt = _rt(request)
    try:
        return await rt.llm_gateway.probe_connection(
            mode=payload.mode,
            provider=payload.provider,
            api_key=payload.api_key,
            keep_existing_key=payload.keep_existing_key,
            base_url=payload.base_url,
            model_l2_fast=payload.model_l2_fast,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
