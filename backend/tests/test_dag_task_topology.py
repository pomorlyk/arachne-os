from pathlib import Path

from fastapi.testclient import TestClient

from config import load_settings
from main import create_app


def test_custom_dag_executes_only_relevant_mounted_tools(tmp_path: Path) -> None:
    settings = load_settings(
        _env_file=None,
        enforce_bearer_auth=True,
        bootstrap_password="dag-test-only-password",
        llm_api_key="",
        sqlite_db_url=f"sqlite+aiosqlite:///{tmp_path / 'dag.db'}",
        vault_storage_dir=tmp_path / "vault",
        sandbox_workspace_dir=tmp_path / "sandbox",
    )
    app = create_app(settings)
    endpoint = "/api/v1/missions/execute-dag"

    with TestClient(app) as client:
        login = client.post("/api/v1/auth/login", json={
            "username": "boss_lin", "password": "dag-test-only-password",
        })
        assert login.status_code == 200, login.text
        client.headers["Authorization"] = f"Bearer {login.json()['token']}"
        rt = app.state.runtime
        slot_id = rt.containers.get_profile("boss_lin").slot_id
        rt.containers.attach_ball_to_slot(slot_id, "BALL_SKILL_ORDER_CHECKLIST")
        rt.containers.attach_ball_to_slot(slot_id, "BALL_SKILL_WMS_WAVE_LOCK")
        mounted = rt.containers.get_effective_ball_ids(slot_id)
        order_metrics = {"quantity": 5, "unit_price": 500, "discount_rate": 1}
        spoofed = client.post(endpoint, json={
            "initiator_account_id": "emp_chen",
            "mission_brief": "核算订单金额",
            "metrics": order_metrics,
        })
        assert spoofed.status_code == 403

        order = client.post(endpoint, json={
            "mission_brief": "核算订单金额",
            "metrics": {**order_metrics, "unused_reference": 42},
            "requirements": ["quantity", "unit_price"],
        }).json()
        assert order["status"] == "PLAN_READY", (
            order["execution_evidence"], order["dag_nodes"][0]["reasoning_summary"],
        )
        assert [node["node_kind"] for node in order["dag_nodes"]] == [
            "READ_ONLY_CALCULATION"
        ]
        assert order["dag_nodes"][0]["slot_id"] == slot_id
        assert [
            (run["ball_id"], run["sandbox_output"]["result"])
            for run in order["skill_executions"]
        ] == [("BALL_SKILL_ORDER_CHECKLIST", 2500)]
        assert order["skill_executions"][0]["isolation_mode"] == "python -I"
        assert "unused_reference" not in order["skill_executions"][0]["input_payload"]
        assert order["execution_evidence"]["read_only_calculation_completed"] is True
        assert order["execution_evidence"]["business_execution_completed"] is False
        assert order["continuation"]["business_effects_applied"] is False
        assert order["debate_transcript"] == []

        order_and_inventory = client.post(endpoint, json={
            "mission_brief": "核算订单金额及库存缺口",
            "metrics": {
                **order_metrics,
                "available_stock": 2,
                "current_stock": 2,
                "daily_sales": 3,
                "lead_time_days": 2,
                "lead_days": 2,
            },
            "requirements": ["quantity", "available_stock"],
        }).json()
        assert order_and_inventory["status"] == "PLAN_READY"
        assert len(order_and_inventory["dag_nodes"]) == 2
        assert {
            run["ball_id"]: run["sandbox_output"]["result"]
            for run in order_and_inventory["skill_executions"]
        } == {"BALL_SKILL_ORDER_CHECKLIST": 2500, "BALL_SKILL_WMS_WAVE_LOCK": 3}
        assert {
            run["node_id"] for run in order_and_inventory["skill_executions"]
        } == {node["node_id"] for node in order_and_inventory["dag_nodes"]}

        missing = client.post(endpoint, json={
            "mission_brief": "核算订单金额",
            "metrics": {"quantity": 5, "discount_rate": 1},
            "requirements": ["quantity", "unit_price"],
        }).json()
        assert missing["status"] == "NEEDS_INPUTS"
        assert missing["continuation"]["required_action"] == "PROVIDE_REQUIRED_INPUTS"
        assert "unit_price" in missing["execution_evidence"]["missing_requirements"]
        assert missing["skill_executions"] == []

        for brief in ("整理市场访谈纪要", "归档订单票据", "用 BALL_SKILL_QA_AQL_INSPECT 核算订单"):
            unavailable = client.post(endpoint, json={
                "mission_brief": brief,
                "metrics": {**order_metrics, "defect_count": 0, "batch_size": 5},
            }).json()
            assert unavailable["status"] == "TOOL_UNAVAILABLE"
            assert unavailable["continuation"]["required_action"] == "BIND_RELEVANT_READONLY_TOOL"
            assert unavailable["dag_nodes"][0]["node_kind"] == "CAPABILITY_CHECK"
            assert unavailable["skill_executions"] == []

        blocked = client.post(endpoint, json={
            "mission_title": "无限连带责任",
            "mission_brief": "核算订单金额",
            "metrics": order_metrics,
        }).json()
        assert blocked["status"] == "BLOCKED"
        assert blocked["skill_executions"] == []
        calculation, policy_review = blocked["dag_nodes"]
        assert policy_review["node_kind"] == "POLICY_REVIEW"
        assert policy_review["depends_on"] == [calculation["node_id"]]
        assert blocked["consensus_resolution"]["recommended_lease_grant"] is None
        assert rt.containers.get_effective_ball_ids(slot_id) == mounted
