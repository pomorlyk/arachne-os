from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient as BaseTestClient

from config import load_settings
from main import create_app
from surfaces.memory_distiller_routes import memory_distiller_router


class TestClient(BaseTestClient):
    def post(self, url, **kwargs):
        body = kwargs.get("json") or {}
        actor = body.get("actor_user_id") or body.get("reviewer_user_id")
        if str(url).startswith("/api/v1/memory/") and actor and "headers" not in kwargs:
            login = super().post("/api/v1/auth/login", json={"username": actor, "password": "123456"})
            if login.status_code == 200:
                kwargs["headers"] = {"Authorization": "Bearer " + login.json()["token"]}
        return super().post(url, **kwargs)


def _build_test_app(tmp_path: Path, db_name: str) -> FastAPI:
    sandbox_dir = tmp_path / "sandbox"
    settings = load_settings(
        enforce_bearer_auth=False,
        llm_api_key="",
        sqlite_db_url=f"sqlite+aiosqlite:///{(tmp_path / db_name).as_posix()}",
        vault_storage_dir=tmp_path / "vault",
        sandbox_workspace_dir=sandbox_dir,
    )
    app = create_app(settings)
    if not any(
        getattr(r, "path", "").startswith("/api/v1/memory") for r in app.routes
    ):
        app.include_router(memory_distiller_router)
    return app


def test_slot_memory_distillation_proposes_candidate_and_preserves_active_versions(
    tmp_path: Path,
) -> None:
    app = _build_test_app(tmp_path, "m13_distill.db")
    with TestClient(app) as client:
        rt = app.state.runtime

        # 先发送一条企微业务消息产生真实工单上下文
        chat_res = client.post(
            "/api/v1/chat/message",
            json={
                "sender_id": "emp_chen",
                "role_view": "employee",
                "facade_bot": "COPILOT",
                "chat_type": "SINGLE",
                "content": "查一下A款人体工学椅现货库存和公开价格",
            },
        )
        assert chat_res.status_code == 200

        before_cat_ver = rt.particles.get_ball("BALL_DATA_CATALOG_2026").version
        before_auth_ver = rt.particles.get_ball("BALL_AUTH_FOLLOWUP_QUOTE").version

        distill_res = client.post(
            "/api/v1/memory/distill",
            json={"slot_id": "SLOT_FOLLOWUP_01", "actor_user_id": "boss_lin", "auto_upgrade_balls": True},
        )
        assert distill_res.status_code == 200
        data = distill_res.json()

        assert data["slot_id"] == "SLOT_FOLLOWUP_01"
        assert 3 <= data["crystal_count"] <= 5
        assert len(data["crystals"]) == data["crystal_count"]

        for crystal in data["crystals"]:
            assert crystal["tacit_rule"]
            assert crystal["source_evidence_count"] == 1
            assert crystal["confidence_score"] == 0
        assert data["upgraded_balls"] == []
        assert data["candidate_balls"]
        assert rt.particles.get_ball("BALL_DATA_CATALOG_2026").version == before_cat_ver
        assert rt.particles.get_ball("BALL_AUTH_FOLLOWUP_QUOTE").version == before_auth_ver

        # 验证 WORM 账本已记录 SLOT_MEMORY_DISTILLED
        assert data["worm_event"]["event_kind"] == "SLOT_MEMORY_DISTILLED"
        vault_records = rt.vault.read_records()
        assert any(r.event_kind == "SLOT_MEMORY_DISTILLED" for r in vault_records)
        assert client.get("/api/v1/vault/verify").json()["intact"] is True


def test_zero_loss_handover_reclaims_leases_retains_resident_balls_and_binds_new_employee(
    tmp_path: Path,
) -> None:
    """
    测试用例 2：
    验证“铁打的工位流水的兵”零损数字交接包生成与演练 (POST /api/v1/memory/zero-loss-handover)：
    1. 交接前为工位挂载一颗临时租借球 (BorrowedBallLease)；
    2. 触发零损交接（emp_chen 离职/调岗 -> 新员工 emp_wu_new「小吴」接替）；
    3. 验证临时租借球被自动回收清退，而常驻权能球 100% 保留在工位容器上；
    4. 验证交接包含有常驻球清单、记忆结晶、未决工单上下文与 3 道上岗实测考题；
    5. 验证新员工 emp_wu_new 已绑定至工位且可直接登录系统零衰减作业。
    """
    app = _build_test_app(tmp_path, "m13_handover.db")
    with TestClient(app) as client:
        rt = app.state.runtime

        # 1) 让 SLOT_FOLLOWUP_01 临时借用组长老李的 BALL_AUTH_LEADER_HV_GATE
        rt.containers.borrow_ball(
            borrower_slot_id="SLOT_FOLLOWUP_01",
            lender_slot_id="SLOT_LEADER_01",
            ball_id="BALL_AUTH_LEADER_HV_GATE",
            ttl_seconds=600,
        )
        slot_before = rt.containers.get_slot("SLOT_FOLLOWUP_01")
        assert len(slot_before.borrowed_balls) == 1
        resident_count_before = len(slot_before.ball_ids)

        # 2) 执行零损数字交接
        handover_res = client.post(
            "/api/v1/memory/zero-loss-handover",
            json={
                "slot_id": "SLOT_FOLLOWUP_01", "actor_user_id": "boss_lin",
                "outgoing_user_id": "emp_chen",
                "incoming_user_name": "小吴",
                "incoming_user_id": "emp_wu_new",
            },
        )
        assert handover_res.status_code == 200
        h_data = handover_res.json()

        assert h_data["slot_id"] == "SLOT_FOLLOWUP_01"
        assert h_data["outgoing_user_id"] == "emp_chen"
        assert h_data["incoming_user_id"] == "emp_wu_new"
        assert h_data["incoming_user_name"] == "小吴"
        assert h_data["combat_power_retention"] is None
        assert h_data["combat_power_retention_pct"] is None
        assert h_data["zero_loss_verified"] is False
        assert h_data["asset_transfer_verified"] is True
        assert h_data["capability_assessment"] == "NOT_ASSESSED"
        assert h_data["retained_resident_module_count"] == resident_count_before
        assert h_data["worm_event"]["payload"]["combat_power_retention"] is None

        # 验证临时租借球已回收，常驻球 100% 保留
        assert len(h_data["reclaimed_borrowed_balls"]) == 1
        assert (
            h_data["reclaimed_borrowed_balls"][0]["ball_id"]
            == "BALL_AUTH_LEADER_HV_GATE"
        )
        assert len(h_data["resident_balls"]) == resident_count_before
        slot_after = rt.containers.get_slot("SLOT_FOLLOWUP_01")
        assert len(slot_after.borrowed_balls) == 0
        assert slot_after.occupant_id == "emp_wu_new"

        # 验证实战记忆结晶与 3 道上岗实测考题齐全
        assert len(h_data["memory_crystals"]) >= 3
        assert len(h_data["onboarding_exam"]) == 3
        assert h_data["worm_event"]["event_kind"] == "ZERO_LOSS_HANDOVER_COMPLETED"

        # 验证新员工小吴 (emp_wu_new) 可直接登录并获取完整工位权能视图
        login_res = client.post(
            "/api/v1/auth/login",
            json={"username": "emp_wu_new", "password": "123456"},
        )
        assert login_res.status_code == 200
        assert login_res.json()["account"]["name"] == "小吴"

        ov_res = client.get(
            "/api/v1/state/overview?role_view=employee&user_id=emp_wu_new"
        )
        assert ov_res.status_code == 200
        ov_data = ov_res.json()
        assert len(ov_data["my_slot"]["ball_ids"]) == resident_count_before
        assert len(ov_data["my_slot"]["borrowed_balls"]) == 0
        assert len(ov_data["accessible_balls"]) >= resident_count_before


def test_memory_distillation_without_upgrade_and_blackbox_slot_support(
    tmp_path: Path,
) -> None:
    """
    测试用例 3：
    1. 验证 auto_upgrade_balls=False 时仅蒸馏记忆结晶而不升级已有权能球版本；
    2. 验证对初始无 DATA/AUTHORITY 球的财务黑盒工位 (SLOT_FINANCE_BOX) 开启 auto_upgrade_balls=True 时，
       能够自动铸造并升级岗位 SOP DATA 球。
    """
    app = _build_test_app(tmp_path, "m13_no_upgrade.db")
    with TestClient(app) as client:
        rt = app.state.runtime
        ver_before = rt.particles.get_ball("BALL_DATA_CATALOG_2026").version

        res_no_upg = client.post(
            "/api/v1/memory/distill",
            json={"slot_id": "SLOT_LEADER_01", "actor_user_id": "boss_lin", "auto_upgrade_balls": False},
        )
        assert res_no_upg.status_code == 200
        no_upg_data = res_no_upg.json()
        assert no_upg_data["crystal_count"] >= 3
        assert no_upg_data["upgraded_balls"] == []
        assert rt.particles.get_ball("BALL_DATA_CATALOG_2026").version == ver_before

        # 对财务黑盒工位执行蒸馏并自动反哺
        res_fin = client.post(
            "/api/v1/memory/distill",
            json={"slot_id": "SLOT_FINANCE_BOX", "actor_user_id": "boss_lin", "auto_upgrade_balls": True},
        )
        assert res_fin.status_code == 200
        fin_data = res_fin.json()
        assert fin_data["crystal_count"] == 0
        assert fin_data["upgraded_balls"] == []
        assert fin_data["candidate_balls"] == []


def test_memory_crystals_query_and_slot_filtering(tmp_path: Path) -> None:
    """
    测试用例 4：
    验证 GET /api/v1/memory/crystals 支持全量查询与按 slot_id 过滤查询，
    并返回完整的 distillation_runs 与 handover_records。
    """
    app = _build_test_app(tmp_path, "m13_crystals_list.db")
    with TestClient(app) as client:
        d1 = client.post(
            "/api/v1/memory/distill",
            json={"slot_id": "SLOT_FOLLOWUP_01", "actor_user_id": "boss_lin", "auto_upgrade_balls": True},
        )
        assert d1.status_code == 200

        d2 = client.post(
            "/api/v1/memory/distill",
            json={"slot_id": "SLOT_WMS_01", "actor_user_id": "boss_lin", "auto_upgrade_balls": True},
        )
        assert d2.status_code == 200

        h1 = client.post(
            "/api/v1/memory/zero-loss-handover",
            json={
                "slot_id": "SLOT_WMS_01", "actor_user_id": "boss_lin",
                "outgoing_user_id": "wms_zhao",
                "incoming_user_name": "新仓储主管老周",
            },
        )
        assert h1.status_code == 200

        all_res = client.get("/api/v1/memory/crystals")
        assert all_res.status_code == 200
        all_data = all_res.json()
        assert all_data["total_crystals"] >= 6
        assert len(all_data["distillation_runs"]) == 2
        assert len(all_data["handover_records"]) == 1

        wms_res = client.get("/api/v1/memory/crystals?slot_id=SLOT_WMS_01")
        assert wms_res.status_code == 200
        wms_data = wms_res.json()
        assert 3 <= wms_data["total_crystals"] <= 5
        assert all(c["slot_id"] == "SLOT_WMS_01" for c in wms_data["crystals"])
        assert all(run["slot_id"] == "SLOT_WMS_01" for run in wms_data["distillation_runs"])


def test_memory_publication_requires_independent_manager_and_bound_evidence(tmp_path: Path) -> None:
    app = _build_test_app(tmp_path, "memory_review.db")
    with TestClient(app) as client:
        rt = app.state.runtime
        res = client.post("/api/v1/memory/distill", json={
            "slot_id": "SLOT_FOLLOWUP_01", "actor_user_id": "leader_li",
            "auto_upgrade_balls": True,
        })
        assert res.status_code == 200
        candidate = res.json()["candidate_balls"][0]
        ball_id = candidate["ball_id"]
        path = f"/api/v1/memory/candidate-balls/{ball_id}/decide"
        assert rt.particles.get_ball(ball_id).status == "CANDIDATE"
        assert client.post(path, json={"reviewer_user_id": "leader_li"}).status_code == 403
        assert client.post(path, json={"reviewer_user_id": "emp_chen"}).status_code == 403
        assert client.post(path, json={}).status_code == 401
        assert rt.particles.get_ball(ball_id).status == "CANDIDATE"
        approved = client.post(path, json={"reviewer_user_id": "boss_lin"})
        assert approved.status_code == 200, approved.text
        decision = approved.json()["gate_decision"]
        assert decision["accepted"] and decision["subject_id"] == ball_id
        assert decision["version"] == str(candidate["candidate_version"])
        assert set(decision["evidence"]) == {"source", "review", "artifact"}
        assert rt.particles.get_ball(ball_id).status == "ACTIVE"


def test_memory_empty_slot_never_uses_other_slot_tickets(tmp_path: Path) -> None:
    app = _build_test_app(tmp_path, "memory_empty.db")
    with TestClient(app) as client:
        chat = client.post("/api/v1/chat/message", json={
            "sender_id": "emp_chen", "role_view": "employee", "facade_bot": "COPILOT",
            "chat_type": "SINGLE", "content": "独有的其他岗位工单标记",
        })
        assert chat.status_code == 200
        result = client.post("/api/v1/memory/distill", json={
            "slot_id": "SLOT_FINANCE_BOX", "actor_user_id": "boss_lin", "auto_upgrade_balls": True,
        })
        assert result.status_code == 200
        body = result.json()
        assert body["scanned_context"]["ticket_count"] == 0
        assert body["crystals"] == [] and body["candidate_balls"] == []
        assert body["evidence_status"] == "INSUFFICIENT_EVIDENCE"
        assert "独有的其他岗位工单标记" not in result.text


def test_memory_candidate_integrity_and_legacy_evidence(tmp_path: Path) -> None:
    app = _build_test_app(tmp_path, "memory_integrity.db")
    with TestClient(app) as client:
        rt = app.state.runtime
        data = client.post("/api/v1/memory/distill", json={
            "slot_id": "SLOT_FOLLOWUP_01", "actor_user_id": "leader_li",
        }).json()
        ball_id = data["candidate_balls"][0]["ball_id"]
        distiller = rt.memory_distiller
        meta = distiller._candidate_balls[ball_id]
        original_hash = meta["artifact_hash"]
        meta["artifact_hash"] = "wrong"
        path = f"/api/v1/memory/candidate-balls/{ball_id}/decide"
        response = client.post(path, json={"reviewer_user_id": "boss_lin"})
        assert response.status_code == 422
        assert rt.particles.get_ball(ball_id).status == "CANDIDATE"
        meta = distiller._candidate_balls[ball_id]
        meta["artifact_hash"] = original_hash
        refs = meta.pop("source_refs")
        assert client.post(path, json={"reviewer_user_id": "boss_lin"}).status_code == 422
        assert rt.particles.get_ball(ball_id).status == "CANDIDATE"
        meta = distiller._candidate_balls[ball_id]
        meta["source_refs"] = refs
        assert client.post(path, json={"reviewer_user_id": "boss_lin"}).status_code == 200


def test_memory_pending_candidate_evidence_survives_restart(tmp_path: Path) -> None:
    app = _build_test_app(tmp_path, "memory_restart.db")
    with TestClient(app) as client:
        res = client.post("/api/v1/memory/distill", json={
            "slot_id": "SLOT_FOLLOWUP_01", "actor_user_id": "leader_li",
        })
        assert res.status_code == 200
        ball_id = res.json()["candidate_balls"][0]["ball_id"]
    restarted = _build_test_app(tmp_path, "memory_restart.db")
    with TestClient(restarted) as client:
        result = client.post(f"/api/v1/memory/candidate-balls/{ball_id}/decide", json={
            "reviewer_user_id": "boss_lin",
        })
        assert result.status_code == 200, result.text
        assert result.json()["gate_decision"]["accepted"]


def test_memory_mutations_are_scoped_to_managed_slots(tmp_path: Path) -> None:
    app = _build_test_app(tmp_path, "memory_scope.db")
    with TestClient(app) as client:
        rt = app.state.runtime
        for actor in ("wms_zhao", "mgr_zhang"):
            response = client.post("/api/v1/memory/distill", json={
                "slot_id": "SLOT_FOLLOWUP_01", "actor_user_id": actor,
            })
            assert response.status_code == 403
            response = client.post("/api/v1/memory/zero-loss-handover", json={
                "slot_id": "SLOT_FOLLOWUP_01", "actor_user_id": actor,
                "incoming_user_id": "outsider", "incoming_user_name": "Outsider",
            })
            assert response.status_code == 403
        assert rt.containers.get_slot("SLOT_FOLLOWUP_01").occupant_id == "emp_chen"
        assert client.post("/api/v1/memory/distill", json={"slot_id": "SLOT_FOLLOWUP_01"}).status_code == 401
        assert client.post("/api/v1/memory/distill", headers={}, json={"slot_id": "SLOT_FOLLOWUP_01", "actor_user_id": "boss_lin"}).status_code == 401
        candidate = client.post("/api/v1/memory/distill", json={
            "slot_id": "SLOT_FOLLOWUP_01", "actor_user_id": "leader_li",
        }).json()["candidate_balls"][0]
        path = f"/api/v1/memory/candidate-balls/{candidate['ball_id']}/decide"
        for reviewer in ("wms_zhao", "mgr_zhang"):
            assert client.post(path, json={"reviewer_user_id": reviewer}).status_code == 403
        assert rt.particles.get_ball(candidate["ball_id"]).status == "CANDIDATE"
        assert client.post(path, json={"reviewer_user_id": "boss_lin"}).status_code == 200


def test_memory_excludes_pending_simulation_and_unverified_tickets(tmp_path: Path) -> None:
    from core.schemas import WorkTicket
    from core.claim_gate import decide_claim
    app = _build_test_app(tmp_path, "memory_evidence.db")
    with TestClient(app) as client:
        rt = app.state.runtime
        def ticket(tid: str, status: str, summary: str, payload: dict) -> WorkTicket:
            return WorkTicket(ticket_id=tid, subtree_root_id="root", node_id="node_finance",
                              initiator_id="fin_wang", slot_id="SLOT_FINANCE_BOX",
                              facade_bot="COPILOT", status=status, summary=summary,
                              sanitized_payload=payload)
        simulation = decide_claim("simulation_completed", subject_id="SIM", version=1,
                                  evidence={"scenario": "scenario:1"}).as_dict()
        execution = decide_claim("business_execution", subject_id="REAL", version=1,
                                 evidence={"authorization": "auth:1", "receipt": "receipt:1"}).as_dict()
        tickets = [ticket("PENDING", "PENDING_CONTEXT", "PENDING_SECRET_MARKER", {}),
                   ticket("SIM", "COMPLETED", "SIM_SECRET_MARKER", {"simulation": True, "claim_decision": simulation}),
                   ticket("LEGACY", "COMPLETED", "LEGACY_SECRET_MARKER", {}),
                   ticket("REAL", "COMPLETED", "VERIFIED_REQUEST_MARKER", {"claim_decision": execution})]
        async def list_tickets():
            return tickets
        rt.hot_store.list_tickets = list_tickets
        result = client.post("/api/v1/memory/distill", json={
            "slot_id": "SLOT_FINANCE_BOX", "actor_user_id": "boss_lin",
        })
        assert result.status_code == 200, result.text
        assert result.json()["crystal_count"] == 1
        assert "VERIFIED_REQUEST_MARKER" in result.text
        assert "非事实认证" in result.text
        for marker in ("PENDING_SECRET_MARKER", "SIM_SECRET_MARKER", "LEGACY_SECRET_MARKER"):
            assert marker not in result.text



def test_memory_stale_source_blocks_both_publication_routes(tmp_path: Path) -> None:
    app = _build_test_app(tmp_path, "memory_stale_source.db")
    with TestClient(app) as client:
        rt = app.state.runtime
        candidate = client.post("/api/v1/memory/distill", json={
            "slot_id": "SLOT_FOLLOWUP_01", "actor_user_id": "leader_li",
        }).json()["candidate_balls"][0]
        ball_id = candidate["ball_id"]
        original = rt.particles.get_ball("BALL_DATA_CATALOG_2026")
        rt.particles.register_ball(original.model_copy(update={"version": original.version + 1}),
                                   record_to_vault=False)
        direct = client.post(f"/api/v1/memory/candidate-balls/{ball_id}/decide",
                             json={"reviewer_user_id": "boss_lin"})
        assert direct.status_code == 422
        token = client.post("/api/v1/auth/login", json={"username": "boss_lin",
                                                       "password": "123456"}).json()["token"]
        restore = client.post("/api/v1/lifecycle/restore",
                              headers={"Authorization": f"Bearer {token}"},
                              json={"ball_id": ball_id, "independent_approval": True})
        assert restore.status_code == 400
        assert rt.particles.get_ball(ball_id).status == "CANDIDATE"
        assert ball_id not in rt.containers.get_slot("SLOT_FOLLOWUP_01").ball_ids


def test_distillation_preserves_exact_lineage_and_avoids_recursive_evidence(tmp_path: Path) -> None:
    app = _build_test_app(tmp_path, "memory_lineage.db")
    with TestClient(app) as client:
        rt = app.state.runtime
        slot = rt.containers.get_slot("SLOT_FOLLOWUP_01")
        source = rt.particles.get_ball("BALL_DATA_CATALOG_2026")
        rt.particles.register_ball(source.model_copy(update={"sensitivity_level": 4}),
                                   record_to_vault=False)
        extra = source.model_copy(update={"ball_id": "FIFTH_MODULE", "content": "第五份资料"})
        rt.particles.register_ball(extra)
        rt.containers.attach_ball_to_slot(slot.slot_id, extra.ball_id)
        payload = {"slot_id": slot.slot_id, "actor_user_id": "leader_li"}
        first = client.post("/api/v1/memory/distill", json=payload).json()
        candidate = first["candidate_balls"][0]
        assert len(first["crystals"]) == 5
        assert candidate["crystal_ids"] == [c["crystal_id"] for c in first["crystals"]]
        assert candidate["source_refs"] == [c["source_ref"] for c in first["crystals"]]
        assert extra.content in candidate["content"]
        ball_id = candidate["ball_id"]
        assert rt.particles.get_ball(ball_id).sensitivity_level == 4
        assert client.post(f"/api/v1/memory/candidate-balls/{ball_id}/decide",
                           json={"reviewer_user_id": "boss_lin"}).status_code == 200
        second = client.post("/api/v1/memory/distill", json=payload).json()
        assert [c["source_ref"] for c in second["crystals"]] == [
            c["source_ref"] for c in first["crystals"]
        ]


def test_handover_reports_missing_mount_and_rejects_wrong_outgoing_user(tmp_path: Path) -> None:
    app = _build_test_app(tmp_path, "memory_handover_evidence.db")
    with TestClient(app) as client:
        rt = app.state.runtime
        slot = rt.containers.get_slot("SLOT_FOLLOWUP_01")
        payload = {"slot_id": slot.slot_id, "actor_user_id": "boss_lin",
                   "incoming_user_id": "new_employee", "incoming_user_name": "接手人",
                   "auto_distill_first": False}
        mismatch = client.post("/api/v1/memory/zero-loss-handover",
                               json={**payload, "outgoing_user_id": "wrong_employee"})
        assert mismatch.status_code == 400
        assert rt.containers.get_slot(slot.slot_id).occupant_id == "emp_chen"
        baseline = client.post("/api/v1/memory/distill", json={
            "slot_id": slot.slot_id, "actor_user_id": "boss_lin",
        }).json()
        source_id = "BALL_DATA_CATALOG_2026"
        stale = next(c for c in baseline["crystals"] if source_id in c["title"])
        source = rt.particles.get_ball(source_id)
        rt.particles.register_ball(source.model_copy(update={"version": source.version + 1}))
        rt.containers.attach_ball_to_slot(slot.slot_id, "MISSING_MODULE")
        result = client.post("/api/v1/memory/zero-loss-handover", json=payload)
        assert result.status_code == 200, result.text
        body = result.json()
        assert body["occupant_verified"] and body["temporary_leases_reclaimed"]
        assert stale["crystal_id"] not in {c["crystal_id"] for c in body["memory_crystals"]}
        assert body["missing_or_inactive_module_ids"] == ["MISSING_MODULE"]
        assert body["asset_transfer_verified"] is False
        assert body["combat_power_retention"] is None
        assert body["worm_event"]["payload"]["asset_transfer_verified"] is False
