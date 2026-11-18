from __future__ import annotations

import hashlib
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from config import load_settings
from core.blackbox_vault import BlackBoxVault
from core.external_connectors import (
    ConnectorBinding,
    HttpWebhookConnector,
    WeComGroupBotConnector,
)
from core.schemas import (
    BlackBoxTaskCard,
    CapabilityBall,
    DualEmployeeProfile,
    UnitSlot,
    WorkTicket,
)
from main import create_app
from surfaces.wargame_routes import _sync_forged_candidates_to_live_pending_pool
from swarm.capability_lifecycle import CapabilityLifecycleEngine
from swarm.evolution_arena import run_skill_in_isolated_subprocess


def _make_strict_app(tmp_path: Path, name: str = "r3_strict"):
    settings = load_settings(
        _env_file=None,
        llm_api_key="",
        enforce_bearer_auth=True,
        bootstrap_password="R3Audit#2026",
        sqlite_db_url=f"sqlite+aiosqlite:///{(tmp_path / f'{name}.db').as_posix()}",
        vault_storage_dir=tmp_path / f"{name}_vault",
        sandbox_workspace_dir=tmp_path / f"{name}_sandbox",
        connector_hmac_secret="r3-global-hmac-secret",
    )
    return create_app(settings)


def _make_demo_app(tmp_path: Path, name: str = "r3_demo"):
    settings = load_settings(
        _env_file=None,
        llm_api_key="",
        enforce_bearer_auth=False,
        bootstrap_password="123456",
        sqlite_db_url=f"sqlite+aiosqlite:///{(tmp_path / f'{name}.db').as_posix()}",
        vault_storage_dir=tmp_path / f"{name}_vault",
        sandbox_workspace_dir=tmp_path / f"{name}_sandbox",
        connector_hmac_secret="r3-global-hmac-secret",
    )
    return create_app(settings)


def _login(client: TestClient, username: str, password: str = "R3Audit#2026") -> dict[str, str]:
    res = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


def test_r3_issue_01_non_boss_lin_admin_empty_shell_and_cross_enterprise_restore(
    tmp_path: Path,
) -> None:
    app = _make_strict_app(tmp_path, "r3_01")
    with TestClient(app) as client:
        rt = app.state.runtime
        boss_headers = _login(client, "boss_lin")
        rt.cave_explorer.workspace_id = "ws_enterprise_a"
        snap_a = client.post(
            "/api/v1/snapshots/save",
            headers=boss_headers,
            json={"label": "Enterprise A"},
        )
        assert snap_a.status_code == 200, snap_a.text
        snap_a_id = snap_a.json()["snapshot_id"]

        # Deploy Enterprise B where active boss is zam_boss_lin (not boss_lin)
        dep = client.post(
            "/api/v1/genesis/deploy-enterprise",
            headers=boss_headers,
            json={
                "enterprise_name": "赞比亚跨境铜矿陆运车队",
                "business_description": "按订单金额收取6%服务费，低于9折需主管审批；严禁超载发车。",
                "reset_existing": True,
            },
        )
        assert dep.status_code == 200, dep.text
        zam_boss_id = next(
            a["user_id"] for a in dep.json()["accounts"] if a["role_view"] == "boss"
        )
        assert zam_boss_id != "boss_lin"
        zam_headers = _login(client, zam_boss_id)

        # Cross-enterprise restore by non-boss_lin admin rebinds session without 401 self-lockout
        restore_res = client.post(
            "/api/v1/snapshots/restore",
            headers=zam_headers,
            json={"snapshot_id": snap_a_id},
        )
        assert restore_res.status_code == 200, restore_res.text
        me_after_restore = client.get("/api/v1/auth/me", headers=zam_headers)
        assert me_after_restore.status_code == 200, me_after_restore.text
        assert me_after_restore.json()["role_view"] == "boss"

        # Handover boss_lin -> current_admin and reset to empty-shell as non-boss_lin admin
        handover_res = client.post(
            "/api/v1/custody/handover",
            headers=_login(client, "boss_lin"),
            json={
                "target_slot_id": "SLOT_BOSS",
                "new_user_id": "current_admin",
                "new_person_name": "新任总控",
                "handover_mode": "RESIGN_HANDOVER",
                "initial_password": "NewBossPassword#2026",
            },
        )
        assert handover_res.status_code == 200, handover_res.text
        cur_headers = _login(client, "current_admin", "NewBossPassword#2026")

        empty_res = client.post(
            "/api/v1/exploration/empty-shell",
            headers=cur_headers,
            json={"enterprise_name": "新探索壳子"},
        )
        assert empty_res.status_code == 200, empty_res.text
        me_after_empty = client.get("/api/v1/auth/me", headers=cur_headers)
        assert me_after_empty.status_code == 200, me_after_empty.text
        assert me_after_empty.json()["user_id"] == "boss_lin"
        # Inherited password hash works for new boss_lin login
        _login(client, "boss_lin", "NewBossPassword#2026")


def test_r3_issue_02_leave_self_return_http_chained_delegation_and_no_phantom_credential(
    tmp_path: Path,
) -> None:
    app = _make_strict_app(tmp_path, "r3_02")
    with TestClient(app) as client:
        rt = app.state.runtime
        boss_headers = _login(client, "boss_lin")
        leader_headers = _login(client, "leader_li")
        emp_headers = _login(client, "emp_chen")
        leader_slot_id = rt.containers.get_profile("leader_li").slot_id

        # 1. leader_li -> relief_1 (LEAVE_DELEGATION)
        h1 = client.post(
            "/api/v1/custody/handover",
            headers=boss_headers,
            json={
                "target_slot_id": leader_slot_id,
                "new_user_id": "relief_1",
                "new_person_name": "一代班人",
                "handover_mode": "LEAVE_DELEGATION",
                "initial_password": "Relief1#2026",
            },
        )
        assert h1.status_code == 200, h1.text

        # 2. Chained relief: relief_1 -> relief_2 (TEMP_RELIEF)
        h2 = client.post(
            "/api/v1/custody/handover",
            headers=boss_headers,
            json={
                "target_slot_id": leader_slot_id,
                "new_user_id": "relief_2",
                "new_person_name": "二代班人",
                "handover_mode": "TEMP_RELIEF",
                "initial_password": "Relief2#2026",
            },
        )
        assert h2.status_code == 200, h2.text
        assert (
            rt.auth_custody.account_directory["leader_li"]["_leave_delegation"]["delegate_user_id"]
            == "relief_2"
        )
        relief2_headers = _login(client, "relief_2", "Relief2#2026")

        # 3. Normal employee or leave holder targeting another slot/user still gets 403
        assert (
            client.post(
                "/api/v1/custody/handover",
                headers=emp_headers,
                json={
                    "target_slot_id": "SLOT_FOLLOWUP_01",
                    "new_user_id": "emp_chen",
                    "new_person_name": "陈",
                },
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/custody/handover",
                headers=leader_headers,
                json={
                    "target_slot_id": "SLOT_FOLLOWUP_01",
                    "new_user_id": "leader_li",
                    "new_person_name": "李明",
                },
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/custody/handover",
                headers=leader_headers,
                json={
                    "target_slot_id": leader_slot_id,
                    "new_user_id": "someone_else",
                    "new_person_name": "他人",
                },
            ).status_code
            == 403
        )

        # 4. Self-return via HTTP even with LEAVE_DELEGATION mode succeeds and retires relief_2 without phantom delegation
        ret = client.post(
            "/api/v1/custody/handover",
            headers=leader_headers,
            json={
                "target_slot_id": leader_slot_id,
                "new_user_id": "leader_li",
                "new_person_name": "李明",
                "handover_mode": "LEAVE_DELEGATION",
            },
        )
        assert ret.status_code == 200, ret.text
        assert rt.containers.get_profile("leader_li").role_view == "leader"
        assert rt.containers.get_slot(leader_slot_id).occupant_id == "leader_li"
        assert "_leave_delegation" not in rt.auth_custody.account_directory.get("relief_2", {})
        assert rt.auth_custody.account_directory["relief_2"]["_disabled"] is True
        assert client.get("/api/v1/auth/me", headers=relief2_headers).status_code == 401
        assert (
            client.post(
                "/api/v1/auth/login",
                json={"username": "relief_2", "password": "Relief2#2026"},
            ).status_code
            == 401
        )


def test_r3_issue_03_custom_dynamic_chain_compose(tmp_path: Path) -> None:
    app = _make_strict_app(tmp_path, "r3_03")
    with TestClient(app) as client:
        rt = app.state.runtime
        boss_headers = _login(client, "boss_lin")
        active_ids = [
            b.ball_id
            for b in rt.particles.list_all_balls()
            if b.status == "ACTIVE" and b.ball_type in ("DATA", "SKILL", "AUTHORITY")
        ][:2]
        assert len(active_ids) == 2

        ok_res = client.post(
            "/api/v1/pipelines/compose",
            headers=boss_headers,
            json={
                "preset_id": "custom_dynamic_chain",
                "pipeline_title": "动态多球组合测试",
                "source_skill_ball_ids": active_ids,
            },
        )
        assert ok_res.status_code == 200, ok_res.text
        assert ok_res.json()["validation_status"] == "UNVALIDATED"

        bad_res = client.post(
            "/api/v1/pipelines/compose",
            headers=boss_headers,
            json={
                "preset_id": "nonexistent_preset",
                "source_skill_ball_ids": active_ids,
            },
        )
        assert bad_res.status_code == 400


def test_r3_issue_04_restore_prior_keys_proposer_provenance_incubate_403_and_non_data_mitosis(
    tmp_path: Path,
) -> None:
    app = _make_strict_app(tmp_path, "r3_04")
    with TestClient(app) as client:
        rt = app.state.runtime
        emp_headers = _login(client, "emp_chen")
        leader_headers = _login(client, "leader_li")
        mgr_headers = _login(client, "mgr_zhang")
        boss_headers = _login(client, "boss_lin")

        # 1. /incubate maps PermissionError -> 403
        inc_forbidden = client.post(
            "/api/v1/lifecycle/incubate",
            headers=emp_headers,
            json={"raw_policy_text": "按金额5%收费"},
        )
        assert inc_forbidden.status_code == 403

        # 2. Crucible stress-test attributes proposer_id to acting user (boss_lin) & prior_keys blocks sample replay
        cand_code = "def execute_skill(payload):\n    return {'result': round(float(payload.get('amount', 0)) * 0.1, 2)}\n"
        cruc_res = client.post(
            "/api/v1/crucible/stress-test-skill",
            headers=boss_headers,
            json={
                "ball_id": "BALL_SKILL_CRUC_SELF",
                "vulnerable_code": cand_code,
                "auto_heal": True,
                "max_generations": 2,
            },
        )
        assert cruc_res.status_code == 200, cruc_res.text
        cruc_data = cruc_res.json()
        cand_bid = cruc_data["continuation"]["candidate_ball_id"]
        cand_hash = cruc_data["continuation"]["source_hash"]
        assert cand_bid

        # Synthetic samples copied from arena report must be rejected (even by independent reviewer)
        rep = next(r for r in rt.arena._reports if r.minted_ball_id == cand_bid)
        assert rep.proposer_id == "boss_lin"
        replayed = [
            {"input_payload": dict(sr.input_payload), "expected_output": sr.expected_output}
            for sr in rep.sample_results[:3]
        ]
        while len(replayed) < 3:
            replayed.append(dict(replayed[0]))
        replay_res = client.post(
            "/api/v1/lifecycle/restore",
            headers=mgr_headers,
            json={
                "ball_id": cand_bid,
                "independent_approval": True,
                "approved_source_hash": cand_hash,
                "independent_samples": replayed,
            },
        )
        assert replay_res.status_code == 400

        # Self-review by boss_lin must be rejected with 403 even with fresh samples
        fresh_samples = [
            {"input_payload": {"amount": 111}, "expected_output": 11.1},
            {"input_payload": {"amount": 222}, "expected_output": 22.2},
            {"input_payload": {"amount": 333}, "expected_output": 33.3},
        ]
        self_restore = client.post(
            "/api/v1/lifecycle/restore",
            headers=boss_headers,
            json={
                "ball_id": cand_bid,
                "independent_approval": True,
                "approved_source_hash": cand_hash,
                "independent_samples": fresh_samples,
            },
        )
        assert self_restore.status_code == 403

        # 3. skill_pipeline_composer attribution blocks proposer mgr_zhang from self-restoring composed pipeline
        active_ids = [
            b.ball_id
            for b in rt.particles.list_all_balls()
            if b.status == "ACTIVE" and b.ball_type in ("DATA", "SKILL", "AUTHORITY")
        ][:2]
        comp_res = client.post(
            "/api/v1/pipelines/compose",
            headers=mgr_headers,
            json={
                "preset_id": "custom_dynamic_chain",
                "source_skill_ball_ids": active_ids,
            },
        )
        assert comp_res.status_code == 200, comp_res.text
        pipe_bid = comp_res.json()["master_ball_id"]
        pipe_cat = client.get("/api/v1/lifecycle/catalog", headers=boss_headers).json()
        pipe_item = next(m for m in pipe_cat["modules"] if m["ball_id"] == pipe_bid)
        assert pipe_item["proposer_id"] == "mgr_zhang"

        # 4. Non-DATA (SKILL) parent ball mitosis cleans up borrowed_balls, leased-only slots & dead child_a
        parent_skill = CapabilityBall(
            ball_id="BALL_SKILL_PARENT_MIT",
            ball_type="SKILL",
            title="父技能待分裂",
            domain_tags=["计费"],
            owner_slot_ids=["SLOT_FOLLOWUP_01"],
            content="按金额的6%计提费用；低于9折审批",
            executable_code_path="skill_freight_tier_calc.py",
            status="ACTIVE",
        )
        rt.particles.register_ball(parent_skill, record_to_vault=False)
        rt.containers.attach_ball_to_slot("SLOT_FOLLOWUP_01", parent_skill.ball_id)
        rt.containers.borrow_ball(
            "SLOT_FOLLOWUP_02", "SLOT_FOLLOWUP_01", parent_skill.ball_id, ttl_seconds=600
        )

        split_res = client.post(
            "/api/v1/genesis/decompose",
            headers=mgr_headers,
            json={"actor_user_id": "mgr_zhang", "target_ball_id": parent_skill.ball_id},
        )
        assert split_res.status_code == 200, split_res.text
        split_data = split_res.json()
        prop_id = split_data["continuation"]["candidate_proposal_id"]
        src_hash = split_data["arena_report"]["source_hash"]
        child_a_id = split_data["child_balls"][0]["ball_id"]
        child_b_id = split_data["child_balls"][1]["ball_id"]

        pub = client.post(
            f"/api/v1/evolution/candidates/{prop_id}/publish",
            headers=boss_headers,
            json={
                "reviewer_id": "boss_lin",
                "approved_source_hash": src_hash,
                "independent_samples": [
                    {"input_payload": {"amount": 100}, "expected_output": 6.0},
                    {"input_payload": {"amount": 500}, "expected_output": 30.0},
                    {"input_payload": {"amount": 1000}, "expected_output": 60.0},
                ],
            },
        )
        assert pub.status_code == 200, pub.text
        assert rt.particles.get_ball(parent_skill.ball_id).status == "DEPRECATED"
        assert rt.particles.get_ball(child_a_id).status == "DEPRECATED"
        assert parent_skill.ball_id not in rt.containers.get_slot("SLOT_FOLLOWUP_01").ball_ids
        assert child_b_id in rt.containers.get_slot("SLOT_FOLLOWUP_01").ball_ids
        # Leased-only slot had lease cleared without permanent ownership escalation
        followup2 = rt.containers.get_slot("SLOT_FOLLOWUP_02")
        assert all(l.ball_id != parent_skill.ball_id for l in followup2.borrowed_balls)
        assert child_b_id not in followup2.ball_ids

        # 5. memory_distiller._candidate_balls stays in sync when approved via lifecycle.restore_module
        dist = client.post(
            "/api/v1/memory/distill",
            headers=leader_headers,
            json={"slot_id": "SLOT_FOLLOWUP_01", "mint_candidate_ball": True},
        )
        assert dist.status_code == 200
        mem_cand_id = dist.json()["candidate_balls"][0]["ball_id"]
        res_mem = client.post(
            "/api/v1/lifecycle/restore",
            headers=boss_headers,
            json={"ball_id": mem_cand_id, "independent_approval": True},
        )
        assert res_mem.status_code == 200, res_mem.text
        decision = res_mem.json()["publication_decision"]
        assert decision["accepted"] and decision["subject_id"] == mem_cand_id
        assert rt.memory_distiller._candidate_balls[mem_cand_id]["status"] == "ACTIVE"
        review_record = next(
            record for record in reversed(rt.vault.read_records())
            if record.event_kind == "MEMORY_CANDIDATE_BALL_APPROVED"
            and record.payload["ball_id"] == mem_cand_id
        )
        assert review_record.payload["gate_decision"] == decision

        # 6. ENTERPRISE_GENESIS_DEPLOYED attribution blocks deployer self-approval
        dep = client.post(
            "/api/v1/genesis/deploy-enterprise",
            headers=boss_headers,
            json={
                "enterprise_name": "归因验证公司",
                "business_description": "公开产品单价200元，按订单金额5%计算服务费。",
                "reset_existing": False,
            },
        )
        assert dep.status_code == 200, dep.text
        cand_gen = next(
            (b for b in dep.json()["initial_balls"] if b["status"] == "CANDIDATE" and b["ball_type"] == "DATA"),
            None,
        )
        if cand_gen is not None:
            lifecycle = CapabilityLifecycleEngine(rt)
            with pytest.raises(PermissionError, match="自审"):
                client.portal.call(
                    lambda: lifecycle.restore_module(
                        "boss_lin", cand_gen["ball_id"], independent_approval=True
                    )
                )


def test_r3_issue_05_memory_rbac_leader_list_filtering_and_demo_guard(tmp_path: Path) -> None:
    strict_app = _make_strict_app(tmp_path, "r3_05_strict")
    with TestClient(strict_app) as client:
        rt = strict_app.state.runtime
        emp_headers = _login(client, "emp_chen")
        leader_headers = _login(client, "leader_li")
        boss_headers = _login(client, "boss_lin")

        # Distill for leader subordinate SLOT_FOLLOWUP_01 and unrelated SLOT_WMS_01 and SLOT_BOSS
        assert (
            client.post(
                "/api/v1/memory/distill",
                headers=boss_headers,
                json={"slot_id": "SLOT_FOLLOWUP_01", "mint_candidate_ball": True},
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/v1/memory/distill",
                headers=boss_headers,
                json={"slot_id": "SLOT_WMS_01", "mint_candidate_ball": True},
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/v1/memory/distill",
                headers=boss_headers,
                json={"slot_id": "SLOT_BOSS", "mint_candidate_ball": True},
            ).status_code
            == 200
        )

        # Employee still blocked with 403
        assert client.get("/api/v1/memory/crystals", headers=emp_headers).status_code == 403
        assert client.get("/api/v1/memory/candidate-balls", headers=emp_headers).status_code == 403

        # Leader allowed with 200, filtered only to own/subordinate slots (never SLOT_BOSS or SLOT_WMS_01)
        crys_res = client.get("/api/v1/memory/crystals", headers=leader_headers)
        assert crys_res.status_code == 200, crys_res.text
        crys_slots = {c["slot_id"] for c in crys_res.json()["crystals"]}
        assert "SLOT_FOLLOWUP_01" in crys_slots
        assert "SLOT_WMS_01" not in crys_slots
        assert "SLOT_BOSS" not in crys_slots

        cand_res = client.get("/api/v1/memory/candidate-balls", headers=leader_headers)
        assert cand_res.status_code == 200, cand_res.text
        cand_slots = {c["target_slot_id"] for c in cand_res.json()["candidate_balls"]}
        assert "SLOT_FOLLOWUP_01" in cand_slots
        assert "SLOT_WMS_01" not in cand_slots
        assert "SLOT_BOSS" not in cand_slots

        # Zero-loss handover preserves PENDING_LEGAL_BLACKBOX tickets and attributes proposer_id
        legal_tkt = WorkTicket(
            ticket_id="TKT_LEGAL_R3_01",
            subtree_root_id="root",
            node_id="node_followup_01",
            initiator_id="emp_chen",
            slot_id="SLOT_FOLLOWUP_01",
            facade_bot="GOVERNANCE",
            status="PENDING_LEGAL_BLACKBOX",
            summary="法务黑盒审查",
            sanitized_payload={"raw": "法务黑盒审查"},
        )
        client.portal.call(rt.hot_store.upsert_ticket, legal_tkt)
        ho = client.post(
            "/api/v1/memory/zero-loss-handover",
            headers=boss_headers,
            json={
                "slot_id": "SLOT_FOLLOWUP_01",
                "incoming_user_name": "新人小吴",
                "incoming_user_id": "emp_wu_new",
                "auto_distill_first": True,
            },
        )
        assert ho.status_code == 200, ho.text
        assert any(t["ticket_id"] == "TKT_LEGAL_R3_01" for t in ho.json()["active_tickets"])

    demo_app = _make_demo_app(tmp_path, "r3_05_demo")
    with TestClient(demo_app) as client:
        leader = _login(client, "leader_li", "123456")
        employee = _login(client, "emp_chen", "123456")
        d_res = client.post(
            "/api/v1/memory/distill",
            headers=leader,
            json={"slot_id": "SLOT_FOLLOWUP_01", "actor_user_id": "leader_li", "mint_candidate_ball": True},
        )
        assert d_res.status_code == 200
        cand_id = d_res.json()["candidate_balls"][0]["ball_id"]

        # Unknown fake reviewer_user_id -> 403
        assert (
            client.post(
                f"/api/v1/memory/candidate-balls/{cand_id}/decide",
                headers=leader,
                json={"approve": True, "reviewer_user_id": "boss_root", "role_view": "boss"},
            ).status_code
            == 403
        )
        # Employee claiming boss role -> 403
        assert (
            client.post(
                f"/api/v1/memory/candidate-balls/{cand_id}/decide",
                headers=employee,
                json={"approve": True, "reviewer_user_id": "emp_chen", "role_view": "boss"},
            ).status_code
            == 403
        )


def test_r3_issue_06_ingest_document_manager_no_floor_price_leak(tmp_path: Path) -> None:
    app = _make_strict_app(tmp_path, "r3_06")
    with TestClient(app) as client:
        mgr_headers = _login(client, "mgr_zhang")
        boss_headers = _login(client, "boss_lin")

        csv_body = (
            "sku,product_name,base_unit_price,cost_floor_price,stock_tons\n"
            "ITEM-01,工业阀门,4200,2877,150\n"
            "ITEM-02,高压泵组,9800,6644,80\n"
        )
        mgr_res = client.post(
            "/api/v1/ingest/document",
            headers=mgr_headers,
            json={
                "doc_title": "敏感台账",
                "doc_format": "CSV",
                "raw_content": csv_body,
                "auto_forge_query_skill": True,
            },
        )
        assert mgr_res.status_code == 200, mgr_res.text
        mgr_data = mgr_res.json()
        assert "cost_floor_price" not in mgr_data["schema_profile"]["numeric_columns"]
        assert "cost_floor_price" in mgr_data["schema_profile"]["sensitive_columns"]
        assert "2877" not in mgr_res.text
        assert "6644" not in mgr_res.text

        boss_res = client.post(
            "/api/v1/ingest/document",
            headers=boss_headers,
            json={
                "doc_title": "敏感台账_老板",
                "doc_format": "CSV",
                "raw_content": csv_body,
                "auto_forge_query_skill": False,
            },
        )
        assert boss_res.status_code == 200, boss_res.text
        boss_redline = next(
            b for b in boss_res.json()["created_balls"] if b["ball_type"] == "REDLINE"
        )
        assert "2877" in boss_redline["content"]


def test_r3_issue_07_connector_last_error_strips_url_secrets(tmp_path: Path) -> None:
    app = _make_strict_app(tmp_path, "r3_07")
    with TestClient(app) as client:
        rt = app.state.runtime
        boss_headers = _login(client, "boss_lin")

        def raise_secret_err(req: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError(
                "Connection failed for https://admin:topsecret@qyapi.weixin.qq.com/cgi-bin/webhook/send?key=SECRET_KEY_998877"
            )

        rt.connectors.set_http_transport(httpx.MockTransport(raise_secret_err))
        rt.connectors._bindings["SLOT_FINANCE_BOX"] = ConnectorBinding(
            slot_id="SLOT_FINANCE_BOX",
            connector_type="WECOM_GROUP_BOT",
            endpoint_url="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=SECRET_KEY_998877",
            enabled=True,
        )
        card = BlackBoxTaskCard(
            card_id="CARD_SEC_ERR_01",
            ticket_id="TKT_SEC_ERR_01",
            contract_id="CTR_01",
            target_slot_id="SLOT_FINANCE_BOX",
            card_kind="FINANCE_INVOICE",
            minimized_payload={"amount": 1000},
        )
        receipt = client.portal.call(rt.connectors.dispatch_card_for_slot, card)
        assert "SECRET_KEY_998877" not in receipt["error"]
        assert "topsecret" not in receipt["error"]
        assert "qyapi.weixin.qq.com/cgi-bin/webhook/send" in receipt["error"]

        list_res = client.get("/api/v1/connectors/bindings", headers=boss_headers)
        assert list_res.status_code == 200
        disp = next(d for d in list_res.json()["dispatches"] if d["card_id"] == "CARD_SEC_ERR_01")
        assert "SECRET_KEY_998877" not in disp["last_error"]
        assert "topsecret" not in disp["last_error"]
        assert "qyapi.weixin.qq.com/cgi-bin/webhook/send" in disp["last_error"]


def test_r3_issue_08_chinese_headers_freetext_and_dynamic_thresholds(tmp_path: Path) -> None:
    app = _make_demo_app(tmp_path, "r3_08")
    with TestClient(app) as client:
        rt = app.state.runtime
        sandbox_dir = Path(rt.settings.sandbox_workspace_dir)

        # 1. Chinese CSV headers
        cn_csv = (
            "型号,品名,公开单价,拿货底价,当前库存,安全库存,最低毛利率\n"
            "CN-VALVE-01,高压控制阀,2500,1750,200,50,18%\n"
        )
        csv_res = client.post(
            "/api/v1/ingest/document",
            json={
                "doc_title": "中文台账",
                "doc_format": "CSV",
                "raw_content": cn_csv,
                "auto_forge_query_skill": True,
            },
        )
        assert csv_res.status_code == 200, csv_res.text
        preview0 = csv_res.json()["schema_profile"]["records_preview"][0]
        assert preview0["sku"] == "CN-VALVE-01"
        assert preview0["base_unit_price"] == 2500.0
        assert preview0["stock_tons"] == 200.0
        assert preview0["min_margin_rate"] == 0.18

        # 2. Free-text contract without table activates dynamic rates & thresholds
        md_txt = (
            "# 定制服务协议\n"
            "单价：2000元，拿货底价：1400元，现货库存：300件，最低毛利率 15%。\n"
            "单笔提货满 10 件享受 5% 返利；标准账期 30 天，逾期日息 0.1%，违约金最高不超过 15%。\n"
            "标准折扣不低于 8.5 折。\n"
        )
        md_res = client.post(
            "/api/v1/ingest/document",
            json={
                "doc_title": "定制合同",
                "doc_format": "CONTRACT_MD",
                "raw_content": md_txt,
                "auto_forge_query_skill": True,
            },
        )
        assert md_res.status_code == 200, md_res.text
        md_data = md_res.json()
        assert md_data["schema_profile"]["records_preview"][0]["base_unit_price"] == 2000.0

        skill_ball = next(b for b in md_data["created_balls"] if b["ball_type"] == "SKILL")
        out = run_skill_in_isolated_subprocess(
            script_path=sandbox_dir / skill_ball["executable_code_path"],
            sandbox_dir=sandbox_dir,
            input_payloads=[{"quantity": 10, "discount_rate": 0.90, "overdue_days": 20}],
        )[0]["output"]
        # gross = 10 * 2000 * 0.9 = 18000; 5% rebate = 900; 20 * 0.001 * 18000 = 360; net = 17460
        assert out["gross_amount"] == 18000.0
        assert out["rebate_rate"] == 0.05
        assert out["overdue_penalty"] == 360.0
        assert out["net_settlement_amount"] == 17460.0
        assert out["approval_required"] is False


def test_r3_issue_09_vault_epoch_isolation_and_orphan_skill_cleanup(tmp_path: Path) -> None:
    # Legacy vault without WORKSPACE_EPOCH_STARTED still returns benchmarks
    legacy_vault = BlackBoxVault(tmp_path / "legacy_vault")
    legacy_vault.append_event(
        "GOLDEN_BENCHMARK_SEALED",
        "root",
        "SLOT_BOSS",
        {"domain_tags": ["运费"], "input_payload": {"weight_kg": 4}, "expected_output": 14.0},
    )
    assert len(legacy_vault.list_golden_benchmarks("运费")) == 1

    app = _make_strict_app(tmp_path, "r3_09")
    with TestClient(app) as client:
        rt = app.state.runtime
        boss_headers = _login(client, "boss_lin")
        sandbox_dir = Path(rt.settings.sandbox_workspace_dir)
        sandbox_dir.mkdir(parents=True, exist_ok=True)
        orphan = sandbox_dir / "skill_orphan_old_enterprise.py"
        orphan.write_text("def execute_skill(p):\n    return {}\n", encoding="utf-8")

        rt.vault.append_event(
            "GOLDEN_BENCHMARK_SEALED",
            "root",
            "SLOT_BOSS",
            {"case_id": "R3_TEST_SHIP_BENCH", "domain_tags": ["运费"], "input_payload": {"weight_kg": 4}, "expected_output": 14.0},
        )
        assert any(
            b.get("case_id") == "R3_TEST_SHIP_BENCH"
            for b in rt.vault.list_golden_benchmarks("运费")
        )

        empty_res = client.post(
            "/api/v1/exploration/empty-shell",
            headers=boss_headers,
            json={"enterprise_name": "全新隔离企业"},
        )
        assert empty_res.status_code == 200, empty_res.text
        assert not orphan.exists()
        assert rt.vault.list_golden_benchmarks("运费") == []
        assert rt.vault.list_golden_benchmarks() == []


def test_r3_issue_10_human_tool_422_preserves_rework_rate(tmp_path: Path) -> None:
    app = _make_strict_app(tmp_path, "r3_10")
    with TestClient(app) as client:
        rt = app.state.runtime
        emp_headers = _login(client, "emp_chen")
        leader_headers = _login(client, "leader_li")
        fin_headers = _login(client, "fin_wang")

        hv_res = client.post(
            "/api/v1/chat/message",
            headers=emp_headers,
            json={
                "sender_id": "emp_chen",
                "facade_bot": "GOVERNANCE",
                "content": "客户这笔订单原金额12800元，要求打6折并赔偿500元",
            },
        )
        assert hv_res.status_code == 200, hv_res.text
        leader_card_id = hv_res.json()["spawned_card"]["card_id"]

        app_res = client.post(
            "/api/v1/human-tool/submit",
            headers=leader_headers,
            json={
                "actor_user_id": "leader_li",
                "card_id": leader_card_id,
                "submitted_output": {
                    "decision": "APPROVE",
                    "approved_amount": 7180.0,
                    "comment": "特批",
                },
            },
        )
        assert app_res.status_code == 200, app_res.text
        fin_card_id = app_res.json()["next_card"]["card_id"]

        rework_before = rt.containers.get_profile("fin_wang").management_view.rework_rate
        bad_res = client.post(
            "/api/v1/human-tool/submit",
            headers=fin_headers,
            json={
                "actor_user_id": "fin_wang",
                "card_id": fin_card_id,
                "submitted_output": {
                    "invoice_number": "BAD-NO",
                    "billed_amount": 7180.0,
                    "attachment_ref": "a.pdf",
                },
            },
        )
        assert bad_res.status_code == 422
        assert rt.containers.get_profile("fin_wang").management_view.rework_rate > rework_before
        assert len(rt.human_tools.get_card(fin_card_id).validation_errors) >= 1


def test_r3_issue_11_wargame_mutation_scope_and_empty_target_slots_fallback(
    tmp_path: Path,
) -> None:
    app = _make_strict_app(tmp_path, "r3_11")
    with TestClient(app) as client:
        rt = app.state.runtime
        boss_headers = _login(client, "boss_lin")

        _sync_forged_candidates_to_live_pending_pool(
            rt,
            rt,
            [
                {
                    "ball_id": "BALL_WG_EMPTY_SLOTS_01",
                    "ball_type": "SKILL",
                    "title": "空目标槽位兜底算子",
                    "owner_slot_ids": [],
                    "proposed_target_slots": [],
                    "executable_code_path": "wg_empty.py",
                    "generated_code": "def execute_skill(payload):\n    return {'result': 1}\n",
                }
            ],
        )
        ball = rt.particles.get_ball("BALL_WG_EMPTY_SLOTS_01")
        assert ball is not None
        assert ball.owner_slot_ids == ["SLOT_BOSS"]
        assert any(
            c.get("ball_id") == "BALL_WG_EMPTY_SLOTS_01" and c.get("target_slot_id") == "SLOT_BOSS"
            for c in rt.arena._candidates.values()
        )

        wg_res = client.post(
            "/api/v1/wargame/simulate",
            headers=boss_headers,
            json={
                "scenario_id": "swan_raw_material_surge",
                "horizon_days": 14,
                "monte_carlo_paths": 5,
                "auto_forge_defensive_balls": True,
            },
        )
        assert wg_res.status_code == 200, wg_res.text
