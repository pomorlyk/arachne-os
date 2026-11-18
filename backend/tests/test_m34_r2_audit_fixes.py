from __future__ import annotations

import hashlib
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from config import ArachneSettings, load_settings
from core.schemas import BlackBoxTaskCard, CapabilityBall, DualEmployeeProfile, UnitSlot
from main import create_app


def _make_strict_app(tmp_path: Path, name: str = "r2_strict"):
    settings = load_settings(
        _env_file=None,
        llm_api_key="",
        enforce_bearer_auth=True,
        bootstrap_password="R2Audit#2026",
        sqlite_db_url=f"sqlite+aiosqlite:///{(tmp_path / f'{name}.db').as_posix()}",
        vault_storage_dir=tmp_path / f"{name}_vault",
        sandbox_workspace_dir=tmp_path / f"{name}_sandbox",
        connector_hmac_secret="global-secret-never-leak-2026",
    )
    return create_app(settings)


def _make_demo_app(tmp_path: Path, name: str = "r2_demo"):
    settings = load_settings(
        _env_file=None,
        llm_api_key="",
        enforce_bearer_auth=False,
        bootstrap_password="123456",
        sqlite_db_url=f"sqlite+aiosqlite:///{(tmp_path / f'{name}.db').as_posix()}",
        vault_storage_dir=tmp_path / f"{name}_vault",
        sandbox_workspace_dir=tmp_path / f"{name}_sandbox",
        connector_hmac_secret="global-secret-never-leak-2026",
    )
    return create_app(settings)


def _login(client: TestClient, username: str, password: str = "R2Audit#2026") -> dict[str, str]:
    res = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


def test_r2_issue_01_connector_dispatches_sanitized_and_never_leaks_secrets(tmp_path: Path) -> None:
    app = _make_strict_app(tmp_path, "conn_dispatches")
    with TestClient(app) as client:
        rt = app.state.runtime
        boss_headers = _login(client, "boss_lin")

        bind_res = client.post(
            "/api/v1/connectors/bindings",
            headers=boss_headers,
            json={
                "slot_id": "SLOT_FINANCE_BOX",
                "connector_type": "HTTP_WEBHOOK",
                "endpoint_url": "https://erp.example.invalid/hook",
                "hmac_secret_override": "slot-secret-should-never-echo-999",
                "enabled": True,
            },
        )
        assert bind_res.status_code == 200, bind_res.text
        bind_json = bind_res.json()
        assert "dispatches" in bind_json
        assert "slot-secret-should-never-echo-999" not in bind_res.text
        assert "global-secret-never-leak-2026" not in bind_res.text
        assert "hmac_secret_override" not in bind_res.text

        # Simulate one FAILED dispatch, one SENT dispatch, and one PENDING outbox entry
        fail_transport = httpx.MockTransport(
            lambda req: httpx.Response(500, json={"err": "downstream down"})
        )
        rt.connectors.set_http_transport(fail_transport)
        card_fail = BlackBoxTaskCard(
            card_id="CARD_FAIL_01",
            ticket_id="TKT_FAIL_01",
            contract_id="CTR_01",
            target_slot_id="SLOT_FINANCE_BOX",
            card_kind="FINANCE_INVOICE",
            minimized_payload={"amount": 1000},
        )
        client.portal.call(rt.connectors.dispatch_card_for_slot, card_fail)

        ok_transport = httpx.MockTransport(
            lambda req: httpx.Response(200, json={"ok": True})
        )
        rt.connectors.set_http_transport(ok_transport)
        card_ok = BlackBoxTaskCard(
            card_id="CARD_OK_01",
            ticket_id="TKT_OK_01",
            contract_id="CTR_02",
            target_slot_id="SLOT_FINANCE_BOX",
            card_kind="FINANCE_INVOICE",
            minimized_payload={"amount": 2000},
        )
        client.portal.call(rt.connectors.dispatch_card_for_slot, card_ok)

        rt.connectors._outbox["CARD_PENDING_01"] = {
            "card": {
                "card_id": "CARD_PENDING_01",
                "target_slot_id": "SLOT_FINANCE_BOX",
                "created_at": "2026-11-17T00:00:00Z",
            },
            "status": "PENDING",
        }

        list_res = client.get("/api/v1/connectors/bindings", headers=boss_headers)
        assert list_res.status_code == 200, list_res.text
        body = list_res.json()
        assert "slot-secret-should-never-echo-999" not in list_res.text
        assert "global-secret-never-leak-2026" not in list_res.text
        assert "hmac_secret_override" not in list_res.text

        by_id = {d["card_id"]: d for d in body["dispatches"]}
        assert set(by_id.keys()) == {"CARD_FAIL_01", "CARD_OK_01", "CARD_PENDING_01"}
        for d in by_id.values():
            assert set(d.keys()) == {
                "card_id",
                "slot_id",
                "connector_type",
                "status",
                "attempts",
                "last_error",
                "updated_at",
            }
        assert by_id["CARD_FAIL_01"]["status"] == "FAILED"
        assert by_id["CARD_FAIL_01"]["attempts"] >= 1
        assert "HTTP 500" in by_id["CARD_FAIL_01"]["last_error"]
        assert by_id["CARD_OK_01"]["status"] == "SENT"
        assert by_id["CARD_OK_01"]["last_error"] == ""
        assert by_id["CARD_PENDING_01"]["status"] == "PENDING"
        assert by_id["CARD_PENDING_01"]["connector_type"] == "HTTP_WEBHOOK"


def test_r2_issue_03_capability_center_proposer_source_hash_and_anti_self_review(tmp_path: Path) -> None:
    app = _make_strict_app(tmp_path, "cap_self_review")
    with TestClient(app) as client:
        rt = app.state.runtime
        emp_headers = _login(client, "emp_chen")
        leader_headers = _login(client, "leader_li")
        mgr_headers = _login(client, "mgr_zhang")
        boss_headers = _login(client, "boss_lin")

        sandbox_dir = Path(rt.settings.sandbox_workspace_dir)
        sandbox_dir.mkdir(parents=True, exist_ok=True)
        code = "def execute_skill(payload):\n    return {'result': round(float(payload.get('amount', 0)) * 0.08, 2)}\n"
        expected_hash = hashlib.sha256(code.encode()).hexdigest()
        script_name = "skill_cand_incubated_01.py"
        (sandbox_dir / script_name).write_text(code, encoding="utf-8")

        cand_ball = CapabilityBall(
            ball_id="BALL_SKILL_INCUBATED_SELF_REVIEW",
            ball_type="SKILL",
            title="候选佣金精算脚本",
            domain_tags=["报价"],
            owner_slot_ids=["SLOT_LEADER_01"],
            content="按金额8%自动计算渠道服务费",
            executable_code_path=script_name,
            status="CANDIDATE",
        )
        rt.particles.register_ball(cand_ball, record_to_vault=False)
        rt.vault.append_event(
            event_kind="MODULE_INCUBATED",
            subtree_root_id="root",
            actor_slot_id="SLOT_LEADER_01",
            payload={
                "ball_id": cand_ball.ball_id,
                "actor_user_id": "leader_li",
            },
        )

        # Employee catalog still hides unmounted candidate content/source_hash/path
        emp_cat = client.get("/api/v1/lifecycle/catalog", headers=emp_headers)
        assert emp_cat.status_code == 200
        emp_item = next(m for m in emp_cat.json()["modules"] if m["ball_id"] == cand_ball.ball_id)
        assert "content" not in emp_item
        assert "source_hash" not in emp_item
        assert "executable_code_path" not in emp_item

        # Leader/Manager catalog retains content, source_hash, proposer_id for review
        for hdrs in (leader_headers, mgr_headers):
            cat = client.get("/api/v1/lifecycle/catalog", headers=hdrs)
            assert cat.status_code == 200
            item = next(m for m in cat.json()["modules"] if m["ball_id"] == cand_ball.ball_id)
            assert item["proposer_id"] == "leader_li"
            assert item["source_hash"] == expected_hash
            assert item["content"] == "按金额8%自动计算渠道服务费"
            assert "executable_code_path" not in item

        samples = [
            {"input_payload": {"amount": 100}, "expected_output": 8.0},
            {"input_payload": {"amount": 250}, "expected_output": 20.0},
            {"input_payload": {"amount": 500}, "expected_output": 40.0},
        ]

        # Proposer (leader_li) attempting self-review restore directly or via HTTP must be rejected
        from swarm.capability_lifecycle import CapabilityLifecycleEngine

        lifecycle = CapabilityLifecycleEngine(rt)
        with pytest.raises(PermissionError, match="自审"):
            client.portal.call(
                lambda: lifecycle.restore_module(
                    "leader_li",
                    cand_ball.ball_id,
                    independent_approval=True,
                    approved_source_hash=expected_hash,
                    independent_samples=samples,
                )
            )

        # Independent reviewer (mgr_zhang) succeeds with 200
        indep_restore = client.post(
            "/api/v1/lifecycle/restore",
            headers=mgr_headers,
            json={
                "actor_user_id": "mgr_zhang",
                "ball_id": cand_ball.ball_id,
                "independent_approval": True,
                "approved_source_hash": expected_hash,
                "independent_samples": samples,
            },
        )
        assert indep_restore.status_code == 200, indep_restore.text
        assert indep_restore.json()["restored_ball"]["status"] == "ACTIVE"

        # Mitosis candidate provenance via HTTP prevents manager self-review restore with 403
        mitosis_child = CapabilityBall(
            ball_id="BALL_DATA_MITOSIS_CHILD_REVIEW",
            ball_type="DATA",
            title="裂变候选子球",
            owner_slot_ids=["SLOT_FOLLOWUP_01"],
            content="裂变待审规则",
            status="CANDIDATE",
        )
        rt.particles.register_ball(mitosis_child, record_to_vault=False)
        rt.vault.append_event(
            event_kind="BALL_MITOSIS_COMPLETED",
            subtree_root_id="root",
            actor_slot_id="SLOT_DEPT_MGR",
            payload={
                "actor_user_id": "mgr_zhang",
                "parent_ball_id": "BALL_PARENT_X",
                "child_ball_ids": [mitosis_child.ball_id],
            },
        )
        mitosis_self = client.post(
            "/api/v1/lifecycle/restore",
            headers=mgr_headers,
            json={
                "actor_user_id": "mgr_zhang",
                "ball_id": mitosis_child.ball_id,
                "independent_approval": True,
            },
        )
        assert mitosis_self.status_code == 403
        assert "自审" in mitosis_self.text

        # Independent boss reviewer can approve mitosis child
        mitosis_boss = client.post(
            "/api/v1/lifecycle/restore",
            headers=boss_headers,
            json={
                "actor_user_id": "boss_lin",
                "ball_id": mitosis_child.ball_id,
                "independent_approval": True,
            },
        )
        assert mitosis_boss.status_code == 200, mitosis_boss.text
        assert mitosis_boss.json()["restored_ball"]["status"] == "ACTIVE"


def test_r2_issue_05_memory_distiller_anti_self_review_and_rbac(tmp_path: Path) -> None:
    strict_app = _make_strict_app(tmp_path, "mem_strict")
    with TestClient(strict_app) as client:
        emp_headers = _login(client, "emp_chen")
        leader_headers = _login(client, "leader_li")
        mgr_headers = _login(client, "mgr_zhang")
        boss_headers = _login(client, "boss_lin")

        # Unauthenticated rejected with 401
        assert client.post("/api/v1/memory/distill", json={"slot_id": "SLOT_FOLLOWUP_01"}).status_code == 401
        assert client.post("/api/v1/memory/zero-loss-handover", json={"slot_id": "SLOT_FOLLOWUP_01"}).status_code == 401

        # Employee role rejected with 403
        assert (
            client.post(
                "/api/v1/memory/distill",
                headers=emp_headers,
                json={"slot_id": "SLOT_FOLLOWUP_01"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/memory/zero-loss-handover",
                headers=emp_headers,
                json={"slot_id": "SLOT_FOLLOWUP_01", "incoming_user_name": "冒充交接"},
            ).status_code
            == 403
        )

        # Leader distills candidate ball -> proposer_id is recorded as leader_li
        distill_res = client.post(
            "/api/v1/memory/distill",
            headers=leader_headers,
            json={"slot_id": "SLOT_FOLLOWUP_01", "mint_candidate_ball": True},
        )
        assert distill_res.status_code == 200, distill_res.text
        cands = distill_res.json()["candidate_balls"]
        assert len(cands) == 1
        cand_id = cands[0]["ball_id"]
        assert cands[0]["proposer_id"] == "leader_li"

        listed = client.get("/api/v1/memory/candidate-balls?slot_id=SLOT_FOLLOWUP_01", headers=boss_headers)
        assert listed.status_code == 200
        listed_item = next(x for x in listed.json()["candidate_balls"] if x["ball_id"] == cand_id)
        assert listed_item["proposer_id"] == "leader_li"

        # Proposer (leader_li) cannot self-approve candidate ball
        self_decide = client.post(
            f"/api/v1/memory/candidate-balls/{cand_id}/decide",
            headers=leader_headers,
            json={"approve": True, "reviewer_user_id": "leader_li"},
        )
        assert self_decide.status_code == 403
        assert "自审" in self_decide.text

        # Independent reviewer (mgr_zhang) can approve
        mgr_decide = client.post(
            f"/api/v1/memory/candidate-balls/{cand_id}/decide",
            headers=boss_headers,
            json={"approve": True, "reviewer_user_id": "boss_lin", "comment": "独立复核通过"},
        )
        assert mgr_decide.status_code == 200, mgr_decide.text
        assert mgr_decide.json()["ball"]["status"] == "ACTIVE"

    # Demo mode still requires an authenticated management identity.
    demo_app = _make_demo_app(tmp_path, "mem_demo")
    with TestClient(demo_app) as client:
        employee = _login(client, "emp_chen", "123456")
        leader = _login(client, "leader_li", "123456")
        assert (
            client.post(
                "/api/v1/memory/distill",
                headers=employee,
                json={"slot_id": "SLOT_FOLLOWUP_01", "actor_user_id": "emp_chen"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/memory/zero-loss-handover",
                headers=employee,
                json={"slot_id": "SLOT_FOLLOWUP_01", "actor_user_id": "emp_chen"},
            ).status_code
            == 403
        )
        # Default distill on SLOT_LEADER_01 attributes proposer to occupant leader_li
        d_res = client.post(
            "/api/v1/memory/distill",
            headers=leader,
            json={"slot_id": "SLOT_LEADER_01", "actor_user_id": "leader_li", "mint_candidate_ball": True},
        )
        assert d_res.status_code == 200
        leader_cand = d_res.json()["candidate_balls"][0]
        assert leader_cand["proposer_id"] == "leader_li"
        assert (
            client.post(
                f"/api/v1/memory/candidate-balls/{leader_cand['ball_id']}/decide",
                headers=leader,
                json={"approve": True, "reviewer_user_id": "leader_li", "role_view": "leader"},
            ).status_code
            == 403
        )


def test_r2_issue_10_leave_delegation_metadata_and_self_return_restores_authority(tmp_path: Path) -> None:
    app = _make_strict_app(tmp_path, "leave_return_meta")
    with TestClient(app) as client:
        rt = app.state.runtime
        svc = rt.auth_custody
        leader_before = rt.containers.get_profile("leader_li")
        orig_slot_id = leader_before.slot_id
        orig_title = leader_before.title
        orig_role = leader_before.role_view
        assert orig_role == "leader"

        # Place leader_li on LEAVE_DELEGATION
        svc.handover_slot_occupant(
            actor_user_id="boss_lin",
            target_slot_id=orig_slot_id,
            new_user_id="relief_leader",
            new_person_name="代班组长小周",
            handover_mode="LEAVE_DELEGATION",
            initial_password="ReliefPassword#2026",
        )
        standby_slot_id = rt.containers.get_profile("leader_li").slot_id
        assert standby_slot_id.startswith("SLOT_STANDBY_LEADER_LI")
        assert rt.containers.get_profile("leader_li").role_view == "employee"

        # list_public_accounts & /api/v1/auth/accounts expose sanitized leave_delegation
        accounts_res = client.get("/api/v1/auth/accounts")
        assert accounts_res.status_code == 200
        leader_acc = next(a for a in accounts_res.json()["accounts"] if a["user_id"] == "leader_li")
        assert leader_acc["leave_delegation"] == {
            "original_slot_id": orig_slot_id,
            "standby_slot_id": standby_slot_id,
            "delegate_user_id": "relief_leader",
            "original_title": orig_title,
            "original_role_view": "leader",
        }

        # build_custody_overview also exposes leave_delegation
        leader_headers = _login(client, "leader_li")
        ov_res = client.get("/api/v1/custody/overview", headers=leader_headers)
        assert ov_res.status_code == 200
        assert ov_res.json()["leave_delegation"] == leader_acc["leave_delegation"]

        # Self-return targeting another slot must be rejected
        with pytest.raises(PermissionError):
            svc.handover_slot_occupant(
                actor_user_id="leader_li",
                target_slot_id="SLOT_BOSS",
                new_user_id="leader_li",
                new_person_name=leader_before.name,
            )

        # Self-return to original slot succeeds and restores role_view, title, and is_custodian_leader
        ret = svc.handover_slot_occupant(
            actor_user_id="leader_li",
            target_slot_id=orig_slot_id,
            new_user_id="leader_li",
            new_person_name=leader_before.name,
        )
        assert ret["ok"] is True
        assert ret["target_slot_id"] == orig_slot_id

        restored_prof = rt.containers.get_profile("leader_li")
        assert restored_prof.slot_id == orig_slot_id
        assert restored_prof.role_view == "leader"
        assert restored_prof.title == orig_title
        assert svc.account_directory["leader_li"]["is_custodian_leader"] is True
        assert "_leave_delegation" not in svc.account_directory["leader_li"]
        assert standby_slot_id not in {s.slot_id for s in rt.containers.list_slots()}

        ov_after = svc.build_custody_overview("leader_li")
        assert ov_after["leave_delegation"] is None


def test_r2_issue_12_and_16_records_preview_strips_cost_floor_no_jargon_and_dynamic_wargame(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _make_demo_app(tmp_path, "ingest_preview")
    with TestClient(app) as client:
        rt = app.state.runtime
        samples = client.get("/api/v1/ingest/samples").json()["samples"]
        for sample in samples:
            res = client.post(
                "/api/v1/ingest/document",
                json={
                    "sample_id": sample["sample_id"],
                    "auto_forge_query_skill": True,
                },
            )
            assert res.status_code == 200, res.text
            data = res.json()

            preview = data["schema_profile"]["records_preview"]
            assert len(preview) > 0
            for row in preview:
                assert "cost_floor_price" not in row

            # Internal REDLINE ball still retains floor price protection for boss
            redline_ball = next(b for b in data["created_balls"] if b["ball_type"] == "REDLINE")
            assert "底价" in redline_ball["content"]

            # Jargon cleanup in ball titles & summary
            assert "全模态吞噬" not in data["summary"]
            assert "自动锻造" not in data["summary"]
            assert "权能小球" not in data["summary"]
            for b in data["created_balls"]:
                assert "全模态吞噬" not in b["title"]
                assert b["title"].startswith("【制度解析·")

        # _parse_contract_md must not invoke synchronous OpenAI even if live mode is toggled
        import core.enterprise_ingestor as ingestor_mod

        assert not hasattr(ingestor_mod, "OpenAI")
        monkeypatch.setattr(rt.llm_gateway, "_client", object())
        profile, _ = rt.enterprise_ingestor._parse_contract_md("# 简单协议\n无表格正文", "测试合同")
        assert profile["records_preview"][0]["base_unit_price"] == 1000.0
        assert "cost_floor_price" not in profile["records_preview"][0]

        # Dynamic wargame sync without hardcoded boss_lin
        from surfaces.wargame_routes import _sync_forged_candidates_to_live_pending_pool

        with TestClient(_make_demo_app(tmp_path, "wargame_custom")) as custom_client:
            custom_rt = custom_client.app.state.runtime
            custom_rt.containers._slots.clear()
            custom_rt.containers._profiles.clear()
            custom_rt.containers.register_profile(
                DualEmployeeProfile(
                    user_id="custom_ceo",
                    name="新任总控",
                    title="董事长",
                    role_view="boss",
                    slot_id="SLOT_CUSTOM_BOSS",
                )
            )
            custom_rt.containers.register_slot(
                UnitSlot(
                    slot_id="SLOT_CUSTOM_BOSS",
                    slot_name="总控席位",
                    department="管理层",
                    occupant_id="custom_ceo",
                )
            )
            _sync_forged_candidates_to_live_pending_pool(
                custom_rt,
                rt,
                [
                    {
                        "ball_id": "BALL_WG_DYN_01",
                        "ball_type": "SKILL",
                        "title": "动态风控算子",
                        "owner_slot_ids": ["SLOT_CUSTOM_BOSS"],
                        "executable_code_path": "wg_dyn.py",
                        "generated_code": "def execute_skill(payload):\n    return {'result': 1}\n",
                    }
                ],
            )
            assert any(r.proposer_id == "custom_ceo" for r in custom_rt.arena.list_reports())
