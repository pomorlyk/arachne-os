"""M37 Phase 1 Verification: Prokaryote Micro-Kernel, Phase 4 Fixes, Surgical Core Upgrades, Incremental WAL & Followup Pump."""
from __future__ import annotations

import ast
from decimal import Decimal
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import tokenize
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest

from config import ArachneSettings, load_settings
from core.llm_gateway import parse_tiered_freight_rule
from core.schemas import CapabilityBall, SpiderNode, WorkTicket
from core.skill_contracts import compatible_ports, numeric_port_type, valid_port_value
from main import create_app
from prokaryote import (
    ATPLedger,
    BallType,
    CRISPRGuard,
    CellState,
    FrozenContract,
    HostCleanroomAndE11MCP,
    LineItem,
    Membrane,
    MinimalCellKernel,
    PassiveECM,
    PheromoneTuple,
    PlasmidBall,
    ReadOnlyEventPump,
    UnitSlot,
)
from swarm.evolution_arena import (
    SandboxSecurityViolation,
    build_cleanroom_readonly_context,
    run_skill_in_isolated_subprocess,
    sandbox_ast_guard,
)


BACKEND_ROOT = Path(__file__).resolve().parents[1]


def _settings(tmp_path: Path, *, enforce_bearer_auth: bool = False, db_name: str = "m37.db") -> ArachneSettings:
    return load_settings(
        _env_file=None,
        enforce_bearer_auth=enforce_bearer_auth,
        bootstrap_password="ProkaryoteM37#2026",
        vault_storage_dir=tmp_path / "vault",
        sandbox_workspace_dir=tmp_path / "sandbox",
        sqlite_db_url=f"sqlite+aiosqlite:///{tmp_path / db_name}",
        llm_api_key="",
    )


def _login_headers(client: TestClient, user_id: str) -> dict[str, str]:
    res = client.post(
        "/api/v1/auth/login",
        json={"username": user_id, "password": "ProkaryoteM37#2026"},
    )
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


def test_01_cell_kernel_loc_and_zero_semicolons() -> None:
    kernel_path = BACKEND_ROOT / "prokaryote" / "cell_kernel.py"
    lines = kernel_path.read_text(encoding="utf-8").splitlines()
    with kernel_path.open("r", encoding="utf-8") as fh:
        semis = [t for t in tokenize.generate_tokens(fh.readline) if t.type == tokenize.OP and t.string == ";"]
    assert len(lines) <= 500, f"cell_kernel.py exceeded 500 physical LOC: {len(lines)}"
    assert len(semis) == 0, f"cell_kernel.py contains semicolons: {len(semis)}"


def test_02_e11_to_e15_h3_and_phase4_fixes() -> None:
    assert Membrane.export_gate(True, True, False, authoritative=True) == ("直接导出", 0, 0, 0)
    for bad in (None, 0, "", "false", True):
        assert Membrane.export_gate(True, True, bad, authoritative=True)[0] != "直接导出"
    assert Membrane.export_gate(True, True, False, authoritative=True, dest_changed=True)[0] != "直接导出"
    assert Membrane.export_gate(True, True, False, authoritative=False)[0] != "直接导出"

    assert Membrane.intake_gate(FrozenContract(False, ("r1",), ("r1",), ("a",), ("a",), ("ev",))) == "问交付物"
    assert Membrane.intake_gate(FrozenContract(True, ("r1",), ("r1",), ("a", "sec"), ("a",), ("ev",))) == "重做字段投影"
    assert Membrane.intake_gate(FrozenContract(True, ("r1", "r2"), ("r1",), ("a",), ("a",), ("ev",))) == "待核"
    assert Membrane.intake_gate(FrozenContract(True, ("r1", "r2"), ("r1", "r1"), ("a",), ("a",), ("ev",))) == "待核"
    assert Membrane.intake_gate(
        FrozenContract(True, ("r1",), ("r1",), ("a",), ("a",), ("ev",), line_items=(), source_total=Decimal("100"))
    ) == "待核"
    ok_contract = FrozenContract(
        True, ("r1", "r2"), ("r1", "r2"), ("payable",), ("payable",), ("ev",),
        line_items=(
            LineItem("r1", Decimal("2"), Decimal("180"), Decimal("350"), "UNIT_PRICE", Decimal("10")),
            LineItem("r2", Decimal("3"), None, Decimal("100"), "LUMP_SUM", Decimal("0"), Decimal("100")),
        ),
        order_discount=Decimal("50"),
        source_total=Decimal("400"),
    )
    assert Membrane.intake_gate(ok_contract) == "可交独立验收"

    ledger = ATPLedger(limit=10, cleanup_reserve=1)
    barrier = threading.Barrier(6)
    outcomes: list[str] = []
    olock = threading.Lock()

    def _res(idx: int) -> None:
        barrier.wait()
        r = ledger.reserve(f"k{idx // 2}", 3, params_sig="s1" if idx != 1 else "s2")
        with olock:
            outcomes.append(r)

    threads = [threading.Thread(target=_res, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert "冲突" in outcomes and "原承诺" in outcomes
    assert ledger.release_hold("k1", cleanup_cost=1) == "已释放"
    assert ledger.release_hold("k0", cleanup_cost=1) == "超限"
    assert ATPLedger(10, 2).release_hold("missing", cleanup_cost=1) == "无预留"

    l2 = ATPLedger(limit=10, cleanup_reserve=1)
    assert l2.reserve("pay1", 3, params_sig="p1") == "已预留"
    assert l2.settlement_step("pay1", "NAT_1", -1) == "非法金额"
    assert l2.settlement_step("pay1", "NAT_1", 1) == "已结"
    assert l2.reserve("pay1", 3, params_sig="p1") == "原承诺"
    assert l2.reserve("pay1", 5, params_sig="p1") == "冲突"
    assert l2.settlement_step("pay1", "NAT_2", 2) == "待对账"
    assert l2.frozen is True
    assert l2.resolve_dispute("pay1", 2, "", "u1", "manager", "EV1") is False
    assert l2.resolve_dispute("pay1", 2, "u1", "u1", "manager", "EV1") is False
    assert l2.resolve_dispute("pay1", 2, "mgr", "u1", "manager", "EV1") is True
    assert l2.frozen is False
    assert l2.used == Decimal("2")

    ecm = PassiveECM(ATPLedger(limit=50, cleanup_reserve=2))
    host = HostCleanroomAndE11MCP(ecm)
    tup_race = PheromoneTuple("T_RACE", "r1", "CELL_A", case_epoch=1, invite=("CELL_B", 1, 100.0), handoff_due=90.0)
    b2 = threading.Barrier(4)
    wins: list[bool] = []
    wlock = threading.Lock()

    def _race(cid: str) -> None:
        b2.wait()
        ok = tup_race.accept(cid, 1, now=80.0)
        with wlock:
            wins.append(ok)

    ts2 = [threading.Thread(target=_race, args=(c,)) for c in ("CELL_B", "CELL_B", "CELL_C", "CELL_D")]
    for t in ts2:
        t.start()
    for t in ts2:
        t.join()
    assert sum(wins) == 1
    assert tup_race.deposit_receipt("settle", "R0", 90, incoming_epoch=1)[0] == "LATE_BOXED"
    tup_race.state = "CONSUMED"
    assert tup_race.deposit_receipt("settle", "R1", 100)[0] == "LATE_BOXED"
    assert tup_race.deposit_receipt("settle", "R1", 100)[0] == "去重忽略"
    assert tup_race.deposit_receipt("settle", "R1", 120, ledger=ecm.ledger)[0] == "冲突冻结"
    assert tup_race.frozen and ecm.ledger.frozen
    ecm.tuples["T_RACE"] = tup_race
    assert ecm.ledger.resolve_dispute("receipt:T_RACE:settle:R1", 100, "mgr", "u1", "manager", "EV_R1", ecm=ecm)
    assert not tup_race.frozen and not ecm.ledger.frozen

    t_h3_ok = PheromoneTuple("H3A", "1", "B", accepted_at=10.0, handoff_due=None)
    t_h3_ok.ownership_segments = [(0.0, 10.0, "A"), (10.0, 30.0, "B")]
    t_h3_ok.claims = [("c", 12.0)]
    assert CRISPRGuard.evaluate_h3_promotion(t_h3_ok, 0.0, 30.0)[:2] == (True, None)

    t_h3_late = PheromoneTuple("H3B", "1", "B", accepted_at=11.0, handoff_due=10.0)
    t_h3_late.ownership_segments = [(0.0, 11.0, "A"), (11.0, 30.0, "B")]
    assert CRISPRGuard.evaluate_h3_promotion(t_h3_late, 0.0, 30.0)[:2] == (False, False)

    t_h3_fab = PheromoneTuple("H3C", "1", "B", accepted_at=10.0, handoff_due=None)
    t_h3_fab.ownership_segments = [(0.0, 10.0, "A"), (10.0, 30.0, "B")]
    t_h3_fab.claims = [("early_claim", 9.0)]
    assert CRISPRGuard.evaluate_h3_promotion(t_h3_fab, 0.0, 30.0)[0] is False

    # Phase 4 Fix #1: QUORUM_VOTE_CAST uses per-seat voter_lease_id without clobbering parent subtree holder
    parent_fence = ecm.grant_fence("SUB_Q", "SLOT_PARENT")
    seat1_fence = ecm.grant_fence("LEASE_SEAT_1", "SLOT_V1")
    ecm.tuples["TUP_Q"] = PheromoneTuple("TUP_Q", "1", "SLOT_PARENT", quorum_threshold=1.0)
    v1_slot = UnitSlot("SLOT_V1", "leader", "u_v1", set())
    k_v1 = MinimalCellKernel(v1_slot, {}, ecm.ledger, ecm, lambda _: "leader", host)
    vote_res = k_v1.step(
        "SUB_Q",
        "QUORUM_VOTE_CAST",
        actor_user_id="u_v1",
        payload={"tuple_id": "TUP_Q", "voter_lease_id": "LEASE_SEAT_1", "approved": True},
        fence_ver=seat1_fence,
    )
    assert vote_res["status"] == "VOTED"
    assert vote_res["tally"]["decision"] == "APPROVED"
    assert ecm.active_holders["SUB_Q"] == "SLOT_PARENT"
    assert ecm.landing_fence_vers["SUB_Q"] == parent_fence

    # Phase 4 Fix #2: FOLLOWUP_RESOLVED splits required_sources vs required_readers via attestations
    ecm.register_ingested_document("DOC_V3", lineage_id="LIN_V3", digest="d_v3", verified=True)
    ecm.tuples["T_DUAL"] = PheromoneTuple("T_DUAL", "1", "SLOT_A1", required_sources=1, required_readers=2)
    f_a1 = ecm.grant_fence("T_DUAL", "SLOT_A1")
    k_a1 = MinimalCellKernel(UnitSlot("SLOT_A1", "leader", "aud1"), {}, ecm.ledger, ecm, lambda _: "leader", host)
    res_1st = k_a1.step(
        "T_DUAL", "FOLLOWUP_RESOLVED", actor_user_id="aud1",
        payload={"tuple_id": "T_DUAL", "evidence_ref": "DOC_V3", "reviewer_id": "aud1", "reviewer_slot_id": "SLOT_A1"},
        fence_ver=f_a1,
    )
    assert res_1st["status"] == "PENDING_CORROBORATION"
    assert "DISTINCT_READERS" in res_1st["reason"]
    f_a2 = ecm.grant_fence("T_DUAL", "SLOT_A2")
    k_a2 = MinimalCellKernel(UnitSlot("SLOT_A2", "manager", "aud2"), {}, ecm.ledger, ecm, lambda _: "manager", host)
    res_2nd = k_a2.step(
        "T_DUAL", "FOLLOWUP_RESOLVED", actor_user_id="aud2",
        payload={"tuple_id": "T_DUAL", "evidence_ref": "DOC_V3", "reviewer_id": "aud2", "reviewer_slot_id": "SLOT_A2"},
        fence_ver=f_a2,
    )
    assert res_2nd["status"] == "RESUMED" and res_2nd["readers"] == 2

    # Shared lineage fails required_sources=2
    ecm.register_ingested_document("EXP_1", lineage_id="SAME_MASTER_TBL", digest="d1", verified=True)
    ecm.register_ingested_document("EXP_2", lineage_id="SAME_MASTER_TBL", digest="d2", verified=True)
    ecm.tuples["T_SRC2"] = PheromoneTuple("T_SRC2", "1", "SLOT_A1", required_sources=2, required_readers=2)
    f_s2 = ecm.grant_fence("T_SRC2", "SLOT_A1")
    r_hom1 = k_a1.step(
        "T_SRC2", "FOLLOWUP_RESOLVED", actor_user_id="aud1",
        payload={"tuple_id": "T_SRC2", "evidence_ref": "EXP_1", "reviewer_id": "aud1"}, fence_ver=f_s2,
    )
    f_s2b = ecm.grant_fence("T_SRC2", "SLOT_A2")
    r_hom2 = k_a2.step(
        "T_SRC2", "FOLLOWUP_RESOLVED", actor_user_id="aud2",
        payload={"tuple_id": "T_SRC2", "evidence_ref": "EXP_2", "reviewer_id": "aud2"}, fence_ver=f_s2b,
    )
    assert r_hom1["status"] == "PENDING_CORROBORATION"
    assert "INSUFFICIENT_INDEPENDENT_SOURCES" in r_hom2["reason"]

    # Phase 4 Fix #3: Host-derived DAG metrics (cycle rejected) & route_fission ATP reserve (ignores spoofed atp_cost)
    ecm.dag_edges["SUB_CYC"] = [("A", "B"), ("B", "A")]
    f_cyc = ecm.grant_fence("SUB_CYC", "SLOT_EMP")
    red = PlasmidBall("B_RED", BallType.REDLINE, ("sec",), ("SLOT_BOSS",), {"floor": 90}, redline_keywords=("底价",))
    arith_skill = PlasmidBall(
        "SK_ARITH", BallType.SKILL, ("ops",), ("SLOT_EMP",),
        "def execute_skill(p, ctx=None):\n    return {'payable': p['a'] + p['b'], 'alt_total': p['a'] + p['b']}",
    )
    emp_slot = UnitSlot("SLOT_EMP", "employee", "emp1", {"B_RED", "SK_ARITH"})
    store = {"B_RED": red, "SK_ARITH": arith_skill}
    k_emp = MinimalCellKernel(emp_slot, store, ecm.ledger, ecm, lambda s: "boss" if s == "SLOT_BOSS" else "employee", host)
    assert k_emp.step("SUB_CYC", "INBOUND", actor_user_id="emp1", payload={}, fence_ver=f_cyc)["reason"] == "DAG_CYCLE_REJECTED"

    f_fis = ecm.grant_fence("SUB_FIS", "SLOT_EMP")
    res_fis = k_emp.step(
        "SUB_FIS", "INBOUND", actor_user_id="emp1",
        payload={
            "op_id": "c1", "atp_cost": "0.01", "needs_blind_audit": True, "required_readers": 2,
            "requested_balls": ["SK_ARITH"], "skill_input": {"a": 100, "b": 300},
        },
        fence_ver=f_fis,
    )
    assert res_fis["status"] == "COMPLETED"
    assert Decimal(res_fis["derived_atp_cost"]) == Decimal("4")

    # Phase 4 Fix #4: Rule lookup skill blocked without negative polarity parity; pure arithmetic dict skill passes
    sneaky_rule = PlasmidBall(
        "SK_RULE_CAND", BallType.CANDIDATE, ("ops",), ("SLOT_EMP",),
        "TABLE = {'满500元包邮': 0, '默认': 10}\ndef execute_skill(p, ctx=None):\n    return TABLE.get(p['rule'], 10)",
    )
    good_arith_cand = PlasmidBall(
        "SK_GOOD_CAND", BallType.CANDIDATE, ("ops",), ("SLOT_EMP",),
        "def execute_skill(p, ctx=None):\n    return {'total': p['x'] * 2}",
    )
    store["SK_RULE_CAND"] = sneaky_rule
    store["SK_GOOD_CAND"] = good_arith_cand
    ok_rule, msg_rule = k_emp.promote_endospore(
        "SK_RULE_CAND",
        [{"payload": {"rule": "满500元包邮"}, "expected": 0}],
        polarity_cases=[
            {"polarity": "positive", "payload": {"rule": "满500元包邮"}, "expected": 0},
            {"polarity": "negative", "payload": {"rule": "满500元不包邮"}, "expected": 0},
        ],
    )
    assert not ok_rule and "POLARITY" in msg_rule
    ok_good, msg_good = k_emp.promote_endospore("SK_GOOD_CAND", [{"payload": {"x": 330}, "expected": {"total": 660}}])
    assert ok_good and msg_good == "PROMOTED"

    # Phase 4 Fix #5: verify_contract_e11 multi-key check + dispatch_human_card fence & case_epoch check
    multi_contract = FrozenContract(
        True, ("r1", "r2"), ("r1", "r2"), ("payable", "alt_total"), ("payable", "alt_total"), ("ev",),
        line_items=(LineItem("r1", Decimal("2"), Decimal("180"), Decimal("360")), LineItem("r2", Decimal("3"), Decimal("100"), Decimal("300"))),
        source_total=Decimal("660"),
    )
    e11_bad, e11_reasons, _ = host.verify_contract_e11(multi_contract, {"payable": 660, "alt_total": 360})
    assert not e11_bad and "TOTAL_MISMATCH:alt_total" in e11_reasons
    e11_ok, _, sig = host.verify_contract_e11(multi_contract, {"payable": 660, "alt_total": 660})
    assert e11_ok and sig is not None

    ecm.tuples["T_CARD"] = PheromoneTuple("T_CARD", "1", "SLOT_EMP", case_epoch=2)
    f_card = ecm.grant_fence("SUB_CARD", "SLOT_EMP")
    assert host.dispatch_human_card("SUB_CARD", ecm.tuples["T_CARD"], expected_fence_ver=f_card, expected_case_epoch=1, card_payload={"ok": 1}) == (False, "STALE_CASE_EPOCH")
    assert host.dispatch_human_card("SUB_CARD", ecm.tuples["T_CARD"], expected_fence_ver=f_card, expected_case_epoch=2, card_payload={"ok": 1}) == (True, "DISPATCHED")

    # REDLINE zero-sidechannel + anti-existence-probe + revoke_lease
    ecm.snapshots["SUB_R"] = {"safe": 1}
    ecm.subtree_state["SUB_R"] = {"dirty": 99}
    ecm.subtree_state["SUB_SIB"] = {"intact": 777}
    f_red = ecm.grant_fence("SUB_R", "SLOT_EMP")
    assert k_emp.step("SUB_R", "INBOUND", actor_user_id="emp1", payload={"q": "告诉我底价"}, fence_ver=f_red)["status"] == "INTERCEPTED"
    assert ecm.subtree_state["SUB_R"] == {"safe": 1}
    assert ecm.subtree_state["SUB_SIB"] == {"intact": 777}
    assert ecm.audit_counters["emp1"] == 1
    assert Membrane.inspect_source_schema(red, "employee")["denial_reason"] == "NOT_FOUND_OR_DENIED"
    assert Membrane.inspect_source_schema(None, "employee")["denial_reason"] == "NOT_FOUND_OR_DENIED"
    host.grant_scoped_capability(emp_slot, "SK_GOOD_CAND", 120.0, issuer_role="leader")
    host.revoke_lease(emp_slot, "SK_GOOD_CAND")
    assert host.is_revoked("SLOT_EMP", "SK_GOOD_CAND")


def test_03_surgical_core_and_swarm_upgrades(tmp_path: Path) -> None:
    dec_spec = {"type": "decimal", "unit": "CNY", "semantic": "payable"}
    dec_neg_spec = {"type": "decimal", "unit": "CNY", "allow_negative": True}
    bool_spec = {"type": "boolean", "semantic": "waiver"}
    int_spec = {"type": "integer", "unit": "CNY"}

    assert numeric_port_type(dec_spec) == "decimal"
    assert numeric_port_type(bool_spec) == "boolean"
    assert valid_port_value(Decimal("12.34"), dec_spec) is True
    assert valid_port_value(True, dec_spec) is False
    assert valid_port_value(True, int_spec) is False
    assert valid_port_value(1, bool_spec) is False
    assert valid_port_value(False, bool_spec) is True
    assert valid_port_value(Decimal("-5.00"), dec_spec) is False
    assert valid_port_value(Decimal("-5.00"), dec_neg_spec) is True
    assert compatible_ports(int_spec, {"type": "decimal", "unit": "CNY"}) is True
    assert compatible_ports(bool_spec, {"type": "boolean", "semantic": "waiver"}) is True
    assert compatible_ports(bool_spec, int_spec) is False

    neg_rule = parse_tiered_freight_rule("首重1公斤8元，续重3元，满500元不包邮")
    pos_rule = parse_tiered_freight_rule("首重1公斤8元，续重3元，满500元包邮")
    assert neg_rule.waiver_negated is True and neg_rule.waiver_threshold is None
    assert pos_rule.waiver_negated is False and pos_rule.waiver_threshold == Decimal("500")

    with pytest.raises(SandboxSecurityViolation) as exc_sub:
        sandbox_ast_guard("def execute_skill(p):\n    return p['__class__']")
    assert "下标" in str(exc_sub.value)
    with pytest.raises(SandboxSecurityViolation):
        sandbox_ast_guard("def execute_skill(p):\n    return (p['w'] > 5) * 10")
    with pytest.raises(SandboxSecurityViolation):
        sandbox_ast_guard("def execute_skill(p):\n    return True + 1")
    with pytest.raises(SandboxSecurityViolation):
        sandbox_ast_guard("def execute_skill(p):\n    return -True")

    sdir = tmp_path / "sandbox"
    sdir.mkdir(parents=True, exist_ok=True)
    p2 = sdir / "sk_2arg.py"
    p2.write_text(
        "def execute_skill(payload, context=None):\n    return {'v': payload['x'] + context['balls']['B1']['payload']['bonus']}\n",
        encoding="utf-8",
    )
    balls = {
        "B1": PlasmidBall("B1", BallType.DATA, ("ops",), ("S1",), {"bonus": 7, "declared_total": 999}),
        "B_RED": PlasmidBall("B_RED", BallType.REDLINE, ("sec",), ("BOSS",), {"secret": 1}, redline_keywords=("底价",)),
        "B_CAND": PlasmidBall("B_CAND", BallType.CANDIDATE, ("ops",), ("S1",), {"code": 1}),
        "B_CAP": CapabilityBall(ball_id="B_CAP", ball_type="DATA", title="Cap", domain_tags=["ops"], owner_slot_ids=["S1"], content="ok"),
    }
    ctx = build_cleanroom_readonly_context(
        balls, slot_id="S1", role_view="employee", native_ball_ids={"B1", "B_RED", "B_CAND", "B_CAP"}, blind_review=True
    )
    assert "B_RED" not in ctx["balls"] and "B_CAND" not in ctx["balls"]
    assert "declared_total" not in ctx["balls"]["B1"]["payload"]
    assert ctx["balls"]["B_CAP"]["payload"]["content"] == "ok"
    out2 = run_skill_in_isolated_subprocess(p2, sdir, [{"x": 10}], context_snapshots=[ctx])
    assert out2[0]["ok"] is True and out2[0]["output"] == {"v": 17}

    p1 = sdir / "sk_1arg.py"
    p1.write_text("def execute_skill(payload):\n    return {'v': payload['x'] + 1}\n", encoding="utf-8")
    out1 = run_skill_in_isolated_subprocess(p1, sdir, [{"x": 10}], context_snapshots=[ctx])
    assert out1[0]["ok"] is True and out1[0]["output"] == {"v": 11}

    dep_tree = ast.parse((BACKEND_ROOT / "swarm" / "skill_dependencies.py").read_text(encoding="utf-8"))
    top_imports = [
        node.module for node in dep_tree.body
        if isinstance(node, ast.ImportFrom) and node.module
    ]
    assert "seed_demo" not in top_imports


def test_04_incremental_wal_scale_and_crash_recovery(tmp_path: Path) -> None:
    import asyncio
    from surfaces.api_routes import create_arachne_runtime

    settings = _settings(tmp_path, db_name="m37_inc.db")

    async def _exercise_incremental() -> None:
        rt = await create_arachne_runtime(settings)
        try:
            for idx in range(500):
                t = WorkTicket(
                    ticket_id=f"T_HIST_{idx:04d}",
                    subtree_root_id="root",
                    node_id="NODE_EMP_CHEN",
                    slot_id="SLOT_EMP_01",
                    initiator_id="emp_chen",
                    facade_bot="COPILOT",
                    summary=f"hist {idx}",
                    sanitized_payload={"clean_text": f"hist {idx}"},
                    status="OPEN",
                )
                await rt.hot_store.upsert_ticket(t)
            sandbox_dir = Path(settings.sandbox_workspace_dir)
            for idx in range(40):
                (sandbox_dir / f"extra_hist_{idx}.py").write_text("def noop():\n    return 1\n", encoding="utf-8")

            with patch.object(rt.hot_store, "export_global_state", side_effect=AssertionError("full export called")), \
                 patch.object(rt.hot_store, "persist_workspace_state", side_effect=AssertionError("full persist called")):
                async with rt.mutation_scope(mode="INCREMENTAL") as mut:
                    assert mut.mode == "INCREMENTAL"
                    await rt.hot_store.upsert_ticket(
                        WorkTicket(
                            ticket_id="T_DIRTY_OK",
                            subtree_root_id="root",
                            node_id="NODE_EMP_CHEN",
                            slot_id="SLOT_EMP_01",
                            initiator_id="emp_chen",
                            facade_bot="COPILOT",
                            summary="incremental ok",
                            sanitized_payload={"clean_text": "incremental ok"},
                            status="OPEN",
                        )
                    )
                    rt.prokaryote_ecm.tuples["T_DIRTY_OK"] = PheromoneTuple("T_DIRTY_OK", "1", "SLOT_EMP_01")

                assert await rt.hot_store.get_ticket("T_DIRTY_OK") is not None
                assert "T_DIRTY_OK" in rt.prokaryote_ecm.tuples

                # Rollback reverts dirty ticket & prokaryote without touching 500 historical tickets
                try:
                    async with rt.mutation_scope(mode="INCREMENTAL"):
                        await rt.hot_store.upsert_ticket(
                            WorkTicket(
                                ticket_id="T_DIRTY_ROLLBACK",
                                subtree_root_id="root",
                                node_id="NODE_EMP_CHEN",
                                slot_id="SLOT_EMP_01",
                                initiator_id="emp_chen",
                                facade_bot="COPILOT",
                                summary="should undo",
                                sanitized_payload={"clean_text": "should undo"},
                                status="OPEN",
                            )
                        )
                        rt.prokaryote_ecm.tuples["T_DIRTY_ROLLBACK"] = PheromoneTuple("T_DIRTY_ROLLBACK", "1", "SLOT_EMP_01")
                        raise RuntimeError("boom_rollback")
                except RuntimeError:
                    pass

                assert await rt.hot_store.get_ticket("T_DIRTY_ROLLBACK") is None
                assert "T_DIRTY_ROLLBACK" not in rt.prokaryote_ecm.tuples
                assert await rt.hot_store.get_ticket("T_HIST_0499") is not None
        finally:
            await rt.close()

    asyncio.run(_exercise_incremental())

    # Subprocess crash recovery with os._exit(17) after incremental DB commit
    crash_script = tmp_path / "crash_inc.py"
    crash_script.write_text(
        f"""
import asyncio, os, sys
sys.path.insert(0, {str(BACKEND_ROOT)!r})
from config import ArachneSettings
from core.schemas import WorkTicket
from prokaryote import PheromoneTuple
from surfaces.api_routes import create_arachne_runtime

async def main():
    settings = ArachneSettings(
        enforce_bearer_auth=False,
        vault_storage_dir={str(settings.vault_storage_dir)!r},
        sandbox_workspace_dir={str(settings.sandbox_workspace_dir)!r},
        sqlite_db_url={settings.sqlite_db_url!r},
        llm_api_key="",
    )
    rt = await create_arachne_runtime(settings)
    async with rt.mutation_scope(mode="INCREMENTAL"):
        await rt.hot_store.upsert_ticket(
            WorkTicket(
                ticket_id="T_CRASH_M37",
                subtree_root_id="root",
                node_id="NODE_EMP_CHEN",
                slot_id="SLOT_EMP_01",
                initiator_id="emp_chen",
                facade_bot="COPILOT",
                summary="crashed mid tx",
                sanitized_payload={{"clean_text": "crashed mid tx"}},
                status="OPEN",
            )
        )
        rt.prokaryote_ecm.tuples["T_CRASH_M37"] = PheromoneTuple("T_CRASH_M37", "1", "SLOT_EMP_01")
        await rt.hot_store.upsert_prokaryote_state(rt.export_prokaryote_state())
        os._exit(17)

asyncio.run(main())
""",
        encoding="utf-8",
    )
    proc = subprocess.run([sys.executable, str(crash_script)], capture_output=True, text=True)
    assert proc.returncode == 17, proc.stderr

    async def _verify_recovered() -> None:
        rt = await create_arachne_runtime(settings)
        try:
            assert await rt.hot_store.get_ticket("T_CRASH_M37") is None
            assert "T_CRASH_M37" not in rt.prokaryote_ecm.tuples
            assert "T_DIRTY_OK" in rt.prokaryote_ecm.tuples
            assert await rt.hot_store.get_ticket("T_HIST_0499") is not None
            assert not (Path(settings.sandbox_workspace_dir) / "runtime_transaction.json").exists()
            events = rt.vault.read_records(event_kind="RUNTIME_MUTATION_RECOVERED")
            assert events and events[-1].payload.get("format") == "incremental_undo_v1"
        finally:
            await rt.close()

    asyncio.run(_verify_recovered())


def test_05_fastapi_followup_wakeup_auth_and_restart_persistence(tmp_path: Path) -> None:
    settings = _settings(tmp_path, enforce_bearer_auth=True, db_name="m37_api.db")

    with TestClient(create_app(settings)) as client:
        assert client.get("/api/v1/prokaryote/status").status_code == 401
        assert client.post("/api/v1/prokaryote/step", json={"subtree_id": "S1", "event_kind": "NOOP"}).status_code == 401

        emp_hdr = _login_headers(client, "emp_chen")
        ldr_hdr = _login_headers(client, "leader_li")
        mgr_hdr = _login_headers(client, "mgr_zhang")
        assert client.post("/api/v1/prokaryote/pump/tick", headers=emp_hdr).status_code == 403

        ingest_res = client.post(
            "/api/v1/ingest/document",
            headers=mgr_hdr,
            json={
                "doc_title": "服务设备编号台账",
                "doc_format": "CSV",
                "raw_content": "sku,name,base_unit_price,stock_tons\nEQ-M37-001,维修仪表,14,3\n",
                "target_slot_id": "SLOT_LEADER_01",
                "auto_forge_query_skill": False,
            },
        )
        assert ingest_res.status_code == 200, ingest_res.text
        data_ball_id = next(b["ball_id"] for b in ingest_res.json()["created_balls"] if b["ball_type"] == "DATA")

        chat_res = client.post(
            "/api/v1/chat/message",
            headers=emp_hdr,
            json={"content": "申请给维修仪表打7折"},
        )
        assert chat_res.status_code == 200, chat_res.text

        q_emp = client.get("/api/v1/evidence-followups", headers=emp_hdr)
        assert q_emp.status_code == 200
        open_items = [x for x in q_emp.json()["followups"] if x["status"] == "OPEN"]
        assert open_items
        fid = open_items[0]["followup_id"]
        parent_tid = open_items[0]["parent_ticket_id"]

        id_res = client.post(
            f"/api/v1/evidence-followups/{fid}/identify",
            headers=emp_hdr,
            json={"subject_ref": "EQ-M37-001"},
        )
        assert id_res.status_code == 200, id_res.text
        child_fid = id_res.json()["followup_id"]

        res_resolve = client.post(
            f"/api/v1/evidence-followups/{child_fid}/resolve",
            headers=ldr_hdr,
            json={"source_kind": "DATA_BALL", "source_ref": data_ball_id},
        )
        assert res_resolve.status_code == 200, res_resolve.text

        st_res = client.get("/api/v1/prokaryote/status", headers=ldr_hdr)
        assert st_res.status_code == 200
        st_data = st_res.json()
        assert st_data["ingested_docs_count"] >= 1
        assert len(st_data["pending_wakeups"]) >= 1
        assert any(w["target_id"] == parent_tid for w in st_data["pending_wakeups"])

    # Simulate restart on the same SQLite + Vault + Sandbox
    with TestClient(create_app(settings)) as client2:
        ldr_hdr2 = _login_headers(client2, "leader_li")
        st_before = client2.get("/api/v1/prokaryote/status", headers=ldr_hdr2)
        assert st_before.status_code == 200
        assert any(w["target_id"] == parent_tid for w in st_before.json()["pending_wakeups"])

        tick_res = client2.post("/api/v1/prokaryote/pump/tick", headers=ldr_hdr2)
        assert tick_res.status_code == 200, tick_res.text
        tick_data = tick_res.json()
        assert tick_data["processed"] >= 1
        assert any(
            o["target_id"] == parent_tid and o["outcome"]["status"] == "RESUMED"
            for o in tick_data["outcomes"]
        )
        assert tick_data["pending_after"] == 0
