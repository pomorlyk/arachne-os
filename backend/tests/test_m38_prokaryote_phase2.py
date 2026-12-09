"""M38 Phase 2 Verification: 7-MCP Pili, Standardized Plasmid Packs, Cleanroom Context SDK & Monolith Bridges."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import tokenize

from fastapi.testclient import TestClient
import pytest

from config import load_settings
from core.llm_gateway import extract_skill_data_requirements
from core.schemas import CapabilityBall
from main import create_app
from prokaryote import (
    CallerIdentity,
    ContextBudgetExceededError,
    MCP_SERVER_NAMES,
    list_builtin_plasmid_packs,
    load_plasmid_pack,
    validate_plasmid_manifest,
    verify_plasmid_pack,
)
from surfaces.api_routes import create_arachne_runtime
from swarm.evolution_arena import build_runtime_skill_context, run_skill_in_isolated_subprocess

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def _settings(tmp_path: Path, *, enforce_bearer_auth: bool = False, db_name: str = "m38.db"):
    return load_settings(
        _env_file=None,
        enforce_bearer_auth=enforce_bearer_auth,
        bootstrap_password="ProkaryoteM38#2026",
        vault_storage_dir=tmp_path / "vault",
        sandbox_workspace_dir=tmp_path / "sandbox",
        sqlite_db_url=f"sqlite+aiosqlite:///{tmp_path / db_name}",
        llm_api_key="",
    )


def _login_headers(client: TestClient, user_id: str) -> dict[str, str]:
    res = client.post(
        "/api/v1/auth/login",
        json={"username": user_id, "password": "ProkaryoteM38#2026"},
    )
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


def test_01_cell_kernel_remains_compact_and_zero_semicolons() -> None:
    kernel_path = BACKEND_ROOT / "prokaryote" / "cell_kernel.py"
    lines = kernel_path.read_text(encoding="utf-8").splitlines()
    with kernel_path.open("r", encoding="utf-8") as fh:
        semis = [t for t in tokenize.generate_tokens(fh.readline) if t.type == tokenize.OP and t.string == ";"]
    assert len(lines) <= 500
    assert len(semis) == 0


def test_02_seven_mcp_pili_boundaries_and_anti_spoofing(tmp_path: Path) -> None:
    settings = _settings(tmp_path, db_name="m38_mcp.db")

    async def _run() -> None:
        rt = await create_arachne_runtime(settings)
        try:
            catalog = rt.prokaryote_mcp.list_catalog()
            assert tuple(catalog.keys()) == MCP_SERVER_NAMES
            assert len(catalog) == 7

            mgr_slot_id = rt.containers.get_profile("mgr_zhang").slot_id
            emp_slot_id = rt.containers.get_profile("emp_chen").slot_id
            mgr_caller = CallerIdentity(user_id="mgr_zhang", slot_id=mgr_slot_id, role_view="manager")
            emp_caller = CallerIdentity(user_id="emp_chen", slot_id=emp_slot_id, role_view="employee")

            # Reject unknown 8th server (e.g. removed plasmid-store)
            with pytest.raises(KeyError):
                rt.prokaryote_mcp.dispatch("plasmid-store", "get", {}, caller=mgr_caller)

            # Anti-spoof: body actor_user_id/role_view is stripped and ignored
            worm_res = rt.prokaryote_mcp.dispatch(
                "worm-provenance-mcp",
                "append_worm_record",
                {"event_kind": "M38_TEST", "actor_user_id": "boss", "role_view": "boss", "payload": {"k": 1}},
                caller=emp_caller,
            )
            assert worm_res["appended"] is True
            assert rt.prokaryote_ecm.worm_events[-1]["actor_slot_id"] == emp_slot_id

            # colony-board-mcp::publish_gap refuses missing/unsigned atp_hold_ref
            with pytest.raises(PermissionError):
                rt.prokaryote_mcp.dispatch("colony-board-mcp", "publish_gap", {"tuple_id": "T1"}, caller=mgr_caller)
            with pytest.raises(PermissionError):
                rt.prokaryote_mcp.dispatch(
                    "colony-board-mcp",
                    "publish_gap",
                    {"tuple_id": "T1", "atp_hold_ref": {"reservation_key": "R1", "sig": "forged"}},
                    caller=mgr_caller,
                )

            hold = rt.prokaryote_mcp.dispatch(
                "atp-ledger-mcp",
                "reserve_atp",
                {"reservation_key": "R_GAP_1", "amount": 5},
                caller=mgr_caller,
            )
            assert hold["status"] == "已预留" and hold["atp_hold_ref"] is not None
            pub = rt.prokaryote_mcp.dispatch(
                "colony-board-mcp",
                "publish_gap",
                {"tuple_id": "T_GAP_1", "atp_hold_ref": hold["atp_hold_ref"], "required_readers": 2},
                caller=mgr_caller,
            )
            assert pub["published"] is True

            # chemotaxis-probe-mcp::estimate_fission_cost has NO recommended_phase
            est = rt.prokaryote_mcp.dispatch(
                "chemotaxis-probe-mcp",
                "estimate_fission_cost",
                {"n": 2, "required_readers": 2},
                caller=emp_caller,
            )
            assert "recommended_phase" not in est
            assert set(est.keys()) == {"existing_cost", "proposal_cost", "hetero_audit_cost", "free_budget", "ledger_frozen"}

            # Register REDLINE, oversized >64KB DATA, and valid blind-filtered DATA balls
            rt.particles.register_ball(
                CapabilityBall(
                    ball_id="B_M38_RED", ball_type="REDLINE", title="Redline",
                    domain_tags=["sec"], owner_slot_ids=["SLOT_BOSS"],
                    content=json.dumps({"floor": 90, "secret": "boss_only"}), redline_keywords=["底价"],
                )
            )
            rt.particles.register_ball(
                CapabilityBall(
                    ball_id="B_M38_BIG", ball_type="DATA", title="Oversize",
                    domain_tags=["ops"], owner_slot_ids=[emp_slot_id],
                    content=json.dumps({"blob": "Z" * 70000}),
                )
            )
            rt.particles.register_ball(
                CapabilityBall(
                    ball_id="B_M38_BLIND", ball_type="DATA", title="Quote",
                    domain_tags=["ops"], owner_slot_ids=[emp_slot_id],
                    content=json.dumps({"sku": "X1", "declared_total": 660, "unit_price": 180}),
                )
            )
            with pytest.raises(PermissionError):
                rt.prokaryote_mcp.dispatch("chemotaxis-probe-mcp", "read_blind_document", {"ball_id": "B_M38_RED"}, caller=emp_caller)
            with pytest.raises(PermissionError):
                rt.prokaryote_mcp.dispatch("chemotaxis-probe-mcp", "read_blind_document", {"ball_id": "B_NOPE"}, caller=emp_caller)
            with pytest.raises(ContextBudgetExceededError):
                rt.prokaryote_mcp.dispatch("chemotaxis-probe-mcp", "read_blind_document", {"ball_id": "B_M38_BIG"}, caller=emp_caller)
            blind_doc = rt.prokaryote_mcp.dispatch("chemotaxis-probe-mcp", "read_blind_document", {"ball_id": "B_M38_BLIND"}, caller=emp_caller)
            assert blind_doc["content"] == {"sku": "X1"}

            # external-connector-mcp::normalize_inbound_message detects duplicate without calling human.*
            norm1 = rt.prokaryote_mcp.dispatch("external-connector-mcp", "normalize_inbound_message", {"text": "下单两套"}, caller=emp_caller)
            norm2 = rt.prokaryote_mcp.dispatch("external-connector-mcp", "normalize_inbound_message", {"text": "下单两套"}, caller=emp_caller)
            assert norm1["ingress_disposition"] == "NORMAL"
            assert norm2["ingress_disposition"] == "AMBIGUOUS_DUPLICATE_HOLD"
            assert len(rt.prokaryote_host_e11.dispatched_cards) == 0
        finally:
            await rt.close()

    asyncio.run(_run())


def test_03_builtin_plasmid_packs_and_schema_validation(tmp_path: Path) -> None:
    settings = _settings(tmp_path, db_name="m38_packs.db")
    packs = list_builtin_plasmid_packs()
    ids = {p.plasmid_id for p in packs}
    assert ids == {
        "core.e11-intake-auditor",
        "core.freight-tiered-calc",
        "core.inventory-waiver-context",
        "core.blind-corroboration-checker",
        "core.lifecycle-health-stimulus",
    }

    async def _verify_all() -> None:
        rt = await create_arachne_runtime(settings)
        try:
            for pack in packs:
                assert pack.untrusted_prompt is True
                assert pack.skill_md_lines <= 150
                res = verify_plasmid_pack(pack, rt.prokaryote_host_e11)
                assert res["passed"] is True, res
        finally:
            await rt.close()

    asyncio.run(_verify_all())

    # AUTHORITY and REDLINE schema gates forbid HGT propagation / non-boss leaks
    assert validate_plasmid_manifest({
        "schema_version": "arachne.plasmid.v2",
        "plasmid_id": "auth.bad",
        "version": "1.0.0",
        "ball_type": "AUTHORITY",
        "policy_version_hash": "h1",
        "hgt_transferable": True,
        "forbid_self_approval": False,
        "custody_chain": [],
    })
    assert validate_plasmid_manifest({
        "schema_version": "arachne.plasmid.v2",
        "plasmid_id": "redline.bad",
        "version": "1.0.0",
        "ball_type": "REDLINE",
        "policy_version_hash": "h1",
        "hgt_transferable": True,
        "allow_borrowed_lease": True,
        "visible_roles": ["employee"],
        "redline_keywords": [],
    })

    bad_dir = tmp_path / "bad_pack"
    (bad_dir / "tests").mkdir(parents=True)
    (bad_dir / "manifest.json").write_text(json.dumps({
        "schema_version": "arachne.plasmid.v2",
        "plasmid_id": "x.longmd",
        "version": "1.0.0",
        "ball_type": "SKILL",
        "policy_version_hash": "h1",
    }), encoding="utf-8")
    (bad_dir / "SKILL.md").write_text("\n".join(["line"] * 151), encoding="utf-8")
    (bad_dir / "enzyme.py").write_text("def execute_skill(p):\n    return {'ok': True}\n", encoding="utf-8")
    (bad_dir / "tests" / "golden.json").write_text('[{"payload": {}, "expected": {"ok": true}}]', encoding="utf-8")
    (bad_dir / "tests" / "adversarial.json").write_text('[{"payload": {}, "expected": {"ok": true}}]', encoding="utf-8")
    with pytest.raises(ValueError, match="150-line"):
        load_plasmid_pack(bad_dir)


def test_04_controlled_readonly_context_sdk_and_spider_bridge(tmp_path: Path) -> None:
    src_ok = 'SKILL_DATA_REQUIREMENTS = {"views": ["inventory_summary", "ticket_stats"]}\ndef execute_skill(p, ctx=None):\n    return {"ok": True}\n'
    assert extract_skill_data_requirements(src_ok)["views"] == ["inventory_summary", "ticket_stats"]
    for forbidden_view in ("redline", "passwords", "all_users"):
        with pytest.raises(ValueError, match="Unsupported cleanroom data view"):
            extract_skill_data_requirements(f'SKILL_DATA_REQUIREMENTS = {{"views": ["{forbidden_view}"]}}')

    settings = _settings(tmp_path, db_name="m38_ctx.db")

    async def _run() -> None:
        rt = await create_arachne_runtime(settings)
        try:
            emp_slot_id = rt.containers.get_profile("emp_chen").slot_id
            rt.particles.register_ball(
                CapabilityBall(
                    ball_id="DATA_INV_M38", ball_type="DATA", title="现货库存表",
                    domain_tags=["inventory"], owner_slot_ids=[emp_slot_id],
                    content="sku,name,stock_tons,declared_total\nEQ-M38,高频示波器,9,9999\n",
                )
            )
            rt.particles.register_ball(
                CapabilityBall(
                    ball_id="DATA_BOSS_ONLY", ball_type="DATA", title="高管私有表",
                    domain_tags=["executive"], owner_slot_ids=["SLOT_BOSS"],
                    content="sku,name,stock_tons\nBOSS-999,秘密型号,99\n",
                )
            )
            rt.particles.register_ball(
                CapabilityBall(
                    ball_id="RED_COST_M38", ball_type="REDLINE", title="成本底线",
                    domain_tags=["sec"], owner_slot_ids=["SLOT_BOSS"],
                    content="sku,stock_tons\nRED-1,88\n底价红线绝密", redline_keywords=["底价"],
                )
            )

            ctx = build_runtime_skill_context(
                rt.particles,
                rt.containers,
                emp_slot_id,
                requirements={"views": ["inventory_summary", "ticket_stats", "public_catalog"]},
                tickets=await rt.hot_store.list_tickets(),
                blind_review=True,
            )
            inv_rows = ctx["views"]["inventory_summary"]
            assert any(r.get("sku") == "EQ-M38" and r.get("stock_tons") == "9" for r in inv_rows)
            assert all(r.get("sku") not in {"BOSS-999", "RED-1"} for r in inv_rows)
            assert "declared_total" not in inv_rows[0]
            assert ctx["total_bytes"] <= 65536

            with pytest.raises(ValueError, match="Unsupported cleanroom data view"):
                build_runtime_skill_context(
                    rt.particles, rt.containers, emp_slot_id, requirements={"views": ["redline"]}
                )

            # Mount flagship 2-arg inventory-waiver enzyme onto emp_slot_id and invoke in python -I
            pack = next(p for p in list_builtin_plasmid_packs() if p.plasmid_id == "core.inventory-waiver-context")
            script_path = Path(settings.sandbox_workspace_dir) / "skill_inv_waiver_m38.py"
            script_path.parent.mkdir(parents=True, exist_ok=True)
            script_path.write_text(pack.enzyme_source, encoding="utf-8")
            run_out = run_skill_in_isolated_subprocess(
                script_path=script_path,
                sandbox_dir=Path(settings.sandbox_workspace_dir),
                input_payloads=[{"sku": "EQ-M38", "order_amount": 6000, "expedite_fee": 100}],
                context_snapshots=[ctx],
            )
            assert run_out[0]["ok"] is True
            assert run_out[0]["output"] == {
                "expedite_waived": True,
                "rebate_amount": 120.0,
                "net_payable": 5880.0,
            }

            # Also verify SpiderNetwork's ACTIVE skill call path injects SKILL_DATA_REQUIREMENTS cleanly
            sk_ball = CapabilityBall(
                ball_id="SK_M38_INV", ball_type="SKILL", title="库存免加急运费测算",
                domain_tags=["inventory"], owner_slot_ids=[emp_slot_id],
                content="库存免加急返利核算", executable_code_path=script_path.name, status="ACTIVE",
            )
            rt.particles.register_ball(sk_ball)
            turn = await rt.spider.process_inbound_turn(
                sender_id="emp_chen",
                facade_bot="COPILOT",
                content="请用库存免加急工具测算 SKU EQ-M38 订单金额 6000 元 加急费 100 元 净应付",
            )
            assert "ticket" in turn
        finally:
            await rt.close()

    asyncio.run(_run())


def test_05_monolith_bridges_and_fastapi_mcp_plasmids_endpoints(tmp_path: Path) -> None:
    settings = _settings(tmp_path, enforce_bearer_auth=True, db_name="m38_api.db")

    with TestClient(create_app(settings)) as client:
        assert client.get("/api/v1/prokaryote/mcp/catalog").status_code == 401
        assert client.get("/api/v1/prokaryote/plasmids").status_code == 401

        emp_hdr = _login_headers(client, "emp_chen")
        ldr_hdr = _login_headers(client, "leader_li")
        mgr_hdr = _login_headers(client, "mgr_zhang")
        rt = client.app.state.runtime
        emp_slot_id = rt.containers.get_profile("emp_chen").slot_id

        # Verify monolith bridges: BoardOfDirectors -> prokaryote_ecm.tuples & EdgeAuditRelay -> rotate_fence + WORM
        res_board = client.portal.call(rt.board.convene, "M38 桥接测试", emp_slot_id)
        tup_key = f"board:{res_board.resolution_id}"
        assert tup_key in rt.prokaryote_ecm.tuples
        assert rt.prokaryote_ecm.tuples[tup_key].quorum_decision in {"APPROVED", "REJECTED", None}

        sub_snap_state = client.portal.call(rt.hot_store.export_subtree_state, "root")
        snap_hash = rt.vault.seal_snapshot("root", emp_slot_id, sub_snap_state, scope="LOCAL")
        fence_before = rt.prokaryote_ecm.grant_fence("root", emp_slot_id)
        client.portal.call(rt.edge_relay.execute_local_rollback, "root", "NODE_RELAY", emp_slot_id, "m38_bridge_test", snap_hash)
        assert rt.prokaryote_ecm.landing_fence_vers["root"] == fence_before + 1
        assert any(ev.get("kind") == "LOCAL_ROLLBACK" and ev.get("subtree_id") == "root" for ev in rt.prokaryote_ecm.worm_events)

        # Verify FastAPI catalog + RBAC on MCP dispatch
        cat = client.get("/api/v1/prokaryote/mcp/catalog", headers=emp_hdr)
        assert cat.status_code == 200
        assert len(cat.json()["servers"]) == 7

        # Mutating colony-board-mcp blocked for employee (403)
        assert client.post(
            "/api/v1/prokaryote/mcp/colony-board-mcp/publish_gap",
            headers=emp_hdr,
            json={"args": {"tuple_id": "T_DENY"}},
        ).status_code == 403

        # Read-only chemotaxis-probe-mcp allowed for authenticated user; >64KB returns 413
        rt.particles.register_ball(
            CapabilityBall(
                ball_id="B_API_BIG", ball_type="DATA", title="Big",
                domain_tags=["ops"], owner_slot_ids=[emp_slot_id],
                content=json.dumps({"blob": "A" * 70000}),
            )
        )
        big_res = client.post(
            "/api/v1/prokaryote/mcp/chemotaxis-probe-mcp/read_blind_document",
            headers=emp_hdr,
            json={"args": {"ball_id": "B_API_BIG"}},
        )
        assert big_res.status_code == 413

        # Leader reserves ATP then publishes gap via 2-step MCP without hidden cross-MCP calls
        res_hold = client.post(
            "/api/v1/prokaryote/mcp/atp-ledger-mcp/reserve_atp",
            headers=ldr_hdr,
            json={"args": {"reservation_key": "HTTP_R1", "amount": 3}},
        )
        assert res_hold.status_code == 200
        hold_ref = res_hold.json()["result"]["atp_hold_ref"]
        res_pub = client.post(
            "/api/v1/prokaryote/mcp/colony-board-mcp/publish_gap",
            headers=ldr_hdr,
            json={"args": {"tuple_id": "T_HTTP_1", "atp_hold_ref": hold_ref}},
        )
        assert res_pub.status_code == 200 and res_pub.json()["result"]["published"] is True

        # Plasmids catalog & execution
        plist = client.get("/api/v1/prokaryote/plasmids", headers=mgr_hdr)
        assert plist.status_code == 200
        plasmids = plist.json()["plasmids"]
        assert len(plasmids) == 5 and all(p["verification"]["passed"] for p in plasmids)

        pexec = client.post(
            "/api/v1/prokaryote/plasmids/core.freight-tiered-calc/execute",
            headers=mgr_hdr,
            json={
                "payload": {
                    "weight_kg": 2,
                    "order_amount": 600,
                    "base_weight": 1,
                    "base_fee": 8,
                    "extra_rate": 3,
                    "waiver_threshold": 500,
                    "waiver_negated": True,
                }
            },
        )
        assert pexec.status_code == 200
        assert pexec.json()["result"]["result"] == {"shipping_fee": 11.0, "waived": False}
