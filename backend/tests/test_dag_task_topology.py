from collections.abc import Iterator
from contextlib import contextmanager
import hashlib
from pathlib import Path

from fastapi.testclient import TestClient

from config import load_settings
from core.schemas import CapabilityBall
from main import create_app


@contextmanager
def _authenticated_client(tmp_path: Path) -> Iterator[TestClient]:
    settings = load_settings(
        _env_file=None,
        enforce_bearer_auth=True,
        bootstrap_password="dag-test-only-password",
        llm_api_key="",
        sqlite_db_url=f"sqlite+aiosqlite:///{tmp_path / 'dag.db'}",
        vault_storage_dir=tmp_path / "vault",
        sandbox_workspace_dir=tmp_path / "sandbox",
    )
    with TestClient(create_app(settings)) as client:
        login = client.post("/api/v1/auth/login", json={
            "username": "boss_lin", "password": "dag-test-only-password",
        })
        assert login.status_code == 200, login.text
        client.headers["Authorization"] = f"Bearer {login.json()['token']}"
        yield client


def test_custom_dag_executes_only_relevant_mounted_tools(tmp_path: Path) -> None:
    endpoint = "/api/v1/missions/execute-dag"

    with _authenticated_client(tmp_path) as client:
        rt = client.app.state.runtime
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


def test_custom_dag_discovers_newly_published_exhibition_skill(tmp_path: Path) -> None:
    with _authenticated_client(tmp_path) as client:
        rt = client.app.state.runtime
        slot_id = rt.containers.get_profile("boss_lin").slot_id
        skill = CapabilityBall(
            ball_id="BALL_SKILL_EXHIBITION_PRINT_AREA",
            ball_type="SKILL",
            title="展览喷绘净面积计算",
            domain_tags=["策展喷绘"],
            content="计算等尺寸喷绘展板的净面积，单位为平方厘米。",
            owner_slot_ids=[slot_id],
            status="CANDIDATE",
        )
        rt.particles.register_ball(skill, record_to_vault=True)
        source = (
            "def execute_skill(payload):\n"
            "    area = payload['panel_width_cm'] * payload['panel_height_cm']\n"
            "    return {'result': area * payload['panel_count'], 'unit': 'cm2'}\n"
        )
        report = rt.arena.register_candidate(
            proposal_id="PROP_EA610A",
            ball_id=skill.ball_id,
            source_code=source,
            source_hash=hashlib.sha256(source.encode()).hexdigest(),
            proposer_id="emp_chen",
            target_slot_id=slot_id,
        )
        request = {
            "mission_brief": "测算策展喷绘展板所需面积",
            "metrics": {"panel_width_cm": 40, "panel_height_cm": 50, "panel_count": 3},
            "requirements": ["panel_width_cm", "panel_height_cm", "panel_count"],
        }
        endpoint = "/api/v1/missions/execute-dag"
        before_publication = client.post(endpoint, json=request)
        assert before_publication.status_code == 200, before_publication.text
        assert before_publication.json()["status"] == "TOOL_UNAVAILABLE"

        publication = client.post(
            f"/api/v1/evolution/candidates/{report.proposal_id}/publish",
            json={
                "approved_source_hash": report.source_hash,
                "independent_samples": [
                    {
                        "input_payload": {
                            "panel_width_cm": width,
                            "panel_height_cm": height,
                            "panel_count": count,
                        },
                        "expected_output": {"result": area, "unit": "cm2"},
                    }
                    for width, height, count, area in (
                        (20, 30, 1, 600), (40, 60, 2, 4800), (25, 35, 5, 4375),
                    )
                ],
            },
        )
        assert publication.status_code == 200, publication.text
        assert publication.json()["status"] == "ACTIVE"
        assert skill.ball_id in rt.containers.get_effective_ball_ids(slot_id)

        mission = client.post(endpoint, json=request)
        assert mission.status_code == 200, mission.text
        result = mission.json()
        assert result["status"] == "PLAN_READY"
        node, = result["dag_nodes"]
        receipt, = result["skill_executions"]
        assert node["node_kind"] == "READ_ONLY_CALCULATION"
        assert node["slot_id"] == slot_id
        assert receipt["node_id"] == node["node_id"]
        assert receipt["ball_id"] == skill.ball_id
        assert receipt["sandbox_output"] == {"result": 6000, "unit": "cm2"}
        assert receipt["executed_ok"] is True
        assert result["execution_evidence"]["read_only_calculation_completed"] is True
        assert result["execution_evidence"]["business_execution_completed"] is False
        assert result["execution_evidence"]["ticket_ids"] == []
        assert result["execution_evidence"]["card_receipts"] == []
        assert result["continuation"]["business_effects_applied"] is False
