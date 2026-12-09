"""Strangler Fig Migration Registry mapping legacy monolith modules to Prokaryote Kernel primitives."""
from __future__ import annotations

from typing import Any

STRANGLER_MIGRATION_TABLE: tuple[dict[str, Any], ...] = (
    {
        "module": "spider_network",
        "legacy_path": "backend/swarm/spider_network.py",
        "prokaryote_replacement": "MinimalCellKernel + SKILL_DATA_REQUIREMENTS context SDK",
        "stage": "BRIDGED",
        "can_retire_after_m39": False,
    },
    {
        "module": "edge_audit_relay",
        "legacy_path": "backend/swarm/edge_audit_relay.py",
        "prokaryote_replacement": "MinimalCellKernel(CRISPRGuard) + PassiveECM.rotate_fence",
        "stage": "BRIDGED",
        "can_retire_after_m39": True,
    },
    {
        "module": "board_of_directors",
        "legacy_path": "backend/swarm/board_of_directors.py",
        "prokaryote_replacement": "PheromoneTuple quorum + MinimalCellKernel.reduce_quorum_vote",
        "stage": "BRIDGED",
        "can_retire_after_m39": True,
    },
    {
        "module": "evidence_followup",
        "legacy_path": "backend/swarm/evidence_followup.py",
        "prokaryote_replacement": "PassiveECM.wakeup_queue + ReadOnlyEventPump + colony-board-mcp",
        "stage": "BRIDGED",
        "can_retire_after_m39": True,
    },
    {
        "module": "cross_dept_router",
        "legacy_path": "backend/swarm/cross_dept_router.py",
        "prokaryote_replacement": "chemotaxis-probe-mcp + colony-board-mcp",
        "stage": "TRANSITIONAL_COMPAT",
        "can_retire_after_m39": True,
    },
    {
        "module": "dag_mission_engine",
        "legacy_path": "backend/swarm/dag_mission_engine.py",
        "prokaryote_replacement": "MinimalCellKernel.dag_within_bounds + route_fission",
        "stage": "TRANSITIONAL_COMPAT",
        "can_retire_after_m39": True,
    },
    {
        "module": "skill_pipeline_composer",
        "legacy_path": "backend/swarm/skill_pipeline_composer.py",
        "prokaryote_replacement": "MinimalCellKernel.plan_phase_b_chain + PlasmidPack",
        "stage": "REPLACED_BY_PLASMID",
        "can_retire_after_m39": True,
    },
    {
        "module": "genesis_fission",
        "legacy_path": "backend/swarm/genesis_fission.py",
        "prokaryote_replacement": "Phi_fission 5-gate + atp-ledger-mcp",
        "stage": "TRANSITIONAL_COMPAT",
        "can_retire_after_m39": True,
    },
    {
        "module": "cave_explorer",
        "legacy_path": "backend/swarm/cave_explorer.py",
        "prokaryote_replacement": "chemotaxis-probe-mcp + MinimalCellKernel.chemotaxis_probe",
        "stage": "TRANSITIONAL_COMPAT",
        "can_retire_after_m39": True,
    },
    {
        "module": "memory_distiller",
        "legacy_path": "backend/swarm/memory_distiller.py",
        "prokaryote_replacement": "CRISPRGuard.promote_endospore + worm-provenance-mcp",
        "stage": "TRANSITIONAL_COMPAT",
        "can_retire_after_m39": True,
    },
    {
        "module": "capability_lifecycle",
        "legacy_path": "backend/swarm/capability_lifecycle.py",
        "prokaryote_replacement": "core.lifecycle-health-stimulus@1.0.0",
        "stage": "REPLACED_BY_PLASMID",
        "can_retire_after_m39": True,
    },
    {
        "module": "red_blue_crucible",
        "legacy_path": "backend/swarm/red_blue_crucible.py",
        "prokaryote_replacement": "QA Simulation Package (offline verification)",
        "stage": "QA_PACKAGE",
        "can_retire_after_m39": False,
    },
    {
        "module": "day_simulator",
        "legacy_path": "backend/swarm/day_simulator.py",
        "prokaryote_replacement": "QA Simulation Package (offline verification)",
        "stage": "QA_PACKAGE",
        "can_retire_after_m39": False,
    },
    {
        "module": "monte_carlo_wargame",
        "legacy_path": "backend/swarm/monte_carlo_wargame.py",
        "prokaryote_replacement": "QA Simulation Package (offline verification)",
        "stage": "QA_PACKAGE",
        "can_retire_after_m39": False,
    },
)


def summarize_strangler_migration() -> dict[str, Any]:
    counts: dict[str, int] = {}
    for item in STRANGLER_MIGRATION_TABLE:
        st = str(item["stage"])
        counts[st] = counts.get(st, 0) + 1
    return {
        "total_modules": len(STRANGLER_MIGRATION_TABLE),
        "stage_counts": counts,
        "modules": [dict(item) for item in STRANGLER_MIGRATION_TABLE],
    }
