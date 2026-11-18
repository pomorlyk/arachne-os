from collections.abc import Iterator
from contextlib import contextmanager
import hashlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from config import load_settings
from core.schemas import CapabilityBall
from core.topology_resolver import resolve_active_redline_and_floor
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


_PRINT_QUOTE = "BALL_SKILL_EXHIBITION_PRINT_QUOTE"
_AREA = "exhibition_panel_area_cm2"
_QUOTE = "exhibition_print_cost_cents"
_PACKAGING = "exhibition_packaging_cost_cents"
_EXHIBITION = "策展喷绘"
_FIELD_UNITS = {_AREA: "cm2", _QUOTE: "cent", _PACKAGING: "cent", "unit_price": "CNY/unit"}


def _publish_calculator(
    client: TestClient,
    name: str,
    inputs: tuple[str, ...],
    output: str,
    script: str,
    samples: list[tuple[dict[str, int], int]],
    *,
    domain: str = _EXHIBITION,
    owner: str = "boss_lin",
    output_unit: str | None = None,
) -> str:
    rt = client.app.state.runtime
    slot_id = rt.containers.get_profile(owner).slot_id
    ball_id = f"BALL_SKILL_EXHIBITION_{name}"
    rt.particles.register_ball(CapabilityBall(
        ball_id=ball_id,
        ball_type="SKILL",
        title=f"展览核算 {name}",
        domain_tags=[domain],
        content="按输入字段执行展览核算。",
        owner_slot_ids=[slot_id],
        status="CANDIDATE",
    ), record_to_vault=True)
    contract = {
        "inputs": {
            field: {"type": "integer", "unit": _FIELD_UNITS.get(field, "cm"), "default": None}
            for field in inputs
        },
        "outputs": {output: {"type": "integer", "unit": output_unit or _FIELD_UNITS[output]}},
    }
    source = f"SKILL_CONTRACT = {contract!r}\n\ndef execute_skill(payload):\n{script}\n"
    digest = hashlib.sha256(source.encode()).hexdigest()
    report = rt.arena.register_candidate(
        proposal_id=f"PROP_{hashlib.sha256(ball_id.encode()).hexdigest()[:8].upper()}",
        ball_id=ball_id,
        source_code=source,
        source_hash=digest,
        proposer_id="emp_chen",
        target_slot_id=slot_id,
    )
    publication = client.post(
        f"/api/v1/evolution/candidates/{report.proposal_id}/publish",
        json={
            "approved_source_hash": digest,
            "independent_samples": [
                {"input_payload": payload, "expected_output": {output: expected}}
                for payload, expected in samples
            ],
        },
    )
    assert publication.status_code == 200, publication.text
    assert publication.json()["status"] == "ACTIVE"
    assert ball_id in rt.containers.get_effective_ball_ids(slot_id)
    return ball_id


def _publish_print_quote(client: TestClient) -> None:
    assert _publish_calculator(
        client, "PRINT_QUOTE", (_AREA,), _QUOTE,
        f"    return {{'{_QUOTE}': payload['{_AREA}'] * 3}}",
        [({_AREA: area}, area * 3) for area in (12, 240, 900)],
    ) == _PRINT_QUOTE


def _publish_panel_area(
    client: TestClient,
    name: str,
    *,
    domain: str = _EXHIBITION,
    owner: str = "boss_lin",
    runtime_result: dict | None = None,
    output_unit: str | None = None,
) -> str:
    script = "    width = payload['panel_width_cm']\n    height = payload['panel_height_cm']\n"
    if runtime_result is not None:
        script += f"    if width == 13:\n        return {runtime_result!r}\n"
    script += f"    return {{'{_AREA}': width * height}}"
    return _publish_calculator(
        client, name, ("panel_width_cm", "panel_height_cm"), _AREA, script,
        [({"panel_width_cm": w, "panel_height_cm": h}, w * h) for w, h in ((2, 3), (7, 5), (9, 4))],
        domain=domain, owner=owner, output_unit=output_unit,
    )


def _request_print_quote(
    client: TestClient, *, metrics: dict[str, int] | None = None, **options: bool,
) -> dict:
    response = client.post("/api/v1/missions/execute-dag", json={
        "mission_brief": f"使用 {_PRINT_QUOTE} 核算印刷报价",
        "metrics": {"panel_width_cm": 13, "panel_height_cm": 17, **(metrics or {})},
        "requirements": [_AREA],
        **options,
    })
    assert response.status_code == 200, response.text
    return response.json()


def test_custom_dag_executes_discovered_producer_before_named_consumer(tmp_path: Path) -> None:
    with _authenticated_client(tmp_path) as client:
        _publish_print_quote(client)
        foreign = _publish_panel_area(client, "FOREIGN_AREA", domain="舞台地毯")
        unmounted = _publish_panel_area(client, "UNMOUNTED_AREA", owner="emp_chen")
        producer = _publish_panel_area(client, "PANEL_AREA")
        runtime = client.app.state.runtime
        boss_slot = runtime.containers.get_profile("boss_lin").slot_id
        assert unmounted not in runtime.containers.get_effective_ball_ids(boss_slot)
        assert foreign in runtime.containers.get_effective_ball_ids(boss_slot)

        preview = _request_print_quote(client, auto_execute_skills=False)
        preview_upstream, preview_downstream = preview["dag_nodes"]
        assert preview_downstream["depends_on"] == [preview_upstream["node_id"]]
        assert preview["skill_executions"] == []
        assert preview["execution_evidence"]["read_only_calculation_completed"] is False

        result = _request_print_quote(client)
        assert result["status"] == "PLAN_READY", result["execution_evidence"]
        upstream, downstream = result["dag_nodes"]
        assert upstream["depends_on"] == []
        assert downstream["depends_on"] == [upstream["node_id"]]
        assert downstream["input_bindings"][_AREA]["source_node_id"] == upstream["node_id"]
        producing_run, consuming_run = result["skill_executions"]
        assert producing_run["ball_id"] == producer
        assert consuming_run["ball_id"] == _PRINT_QUOTE
        assert producing_run["node_id"] == upstream["node_id"]
        assert consuming_run["node_id"] == downstream["node_id"]
        assert producing_run["sandbox_output"] == {_AREA: 221}
        assert consuming_run["input_payload"] == producing_run["sandbox_output"]
        assert (
            consuming_run["input_evidence"][_AREA]["source_execution_id"]
            == producing_run["execution_id"]
        )
        assert consuming_run["sandbox_output"] == {_QUOTE: 663}
        assert all(
            run["executed_ok"] and run["isolation_mode"] == "python -I"
            for run in (producing_run, consuming_run)
        )
        assert result["execution_evidence"]["read_only_calculation_completed"] is True
        assert result["execution_evidence"]["business_execution_completed"] is False


@pytest.mark.parametrize("failure", ["ambiguous", "cycle", "missing_output", "wrong_unit"])
def test_custom_dag_rejects_unsatisfied_discovered_dependencies(tmp_path: Path, failure: str) -> None:
    with _authenticated_client(tmp_path) as client:
        _publish_print_quote(client)
        if failure == "ambiguous":
            _publish_panel_area(client, "PANEL_AREA")
            _publish_panel_area(client, "OTHER_PANEL_AREA")
        elif failure == "cycle":
            _publish_calculator(
                client, "CYCLIC_AREA", (_QUOTE,), _AREA,
                f"    return {{'{_AREA}': payload['{_QUOTE}'] // 3}}",
                [({_QUOTE: cost}, cost // 3) for cost in (12, 240, 900)],
            )
        elif failure == "wrong_unit":
            _publish_panel_area(client, "WRONG_UNIT_AREA", output_unit="m2")
        else:
            producer = _publish_panel_area(client, "PANEL_AREA", runtime_result={})

        result = _request_print_quote(client)
        assert result["status"] != "PLAN_READY"
        assert result["execution_evidence"]["read_only_calculation_completed"] is False
        runs = result["skill_executions"]
        if failure == "missing_output":
            producing_run, = runs
            assert producing_run["ball_id"] == producer
            assert _AREA not in producing_run["sandbox_output"]
        else:
            assert runs == []


def test_custom_dag_uses_provided_input_without_running_producer(tmp_path: Path) -> None:
    with _authenticated_client(tmp_path) as client:
        _publish_print_quote(client)
        _publish_panel_area(client, "PANEL_AREA")

        result = _request_print_quote(client, metrics={_AREA: 19})
        assert result["status"] == "PLAN_READY"
        node, = result["dag_nodes"]
        assert node["depends_on"] == []
        receipt, = result["skill_executions"]
        assert receipt["ball_id"] == _PRINT_QUOTE
        assert receipt["input_payload"] == {_AREA: 19}
        assert receipt["sandbox_output"] == {_QUOTE: 57}



def test_custom_dag_executes_shared_producer_only_once(tmp_path: Path) -> None:
    with _authenticated_client(tmp_path) as client:
        _publish_print_quote(client)
        packaging = _publish_calculator(
            client, "PACKAGING_QUOTE", (_AREA,), _PACKAGING,
            f"    return {{'{_PACKAGING}': payload['{_AREA}'] * 2}}",
            [({_AREA: area}, area * 2) for area in (12, 240, 900)],
        )
        producer = _publish_panel_area(client, "PANEL_AREA")

        response = client.post("/api/v1/missions/execute-dag", json={
            "mission_brief": f"使用 {_PRINT_QUOTE} 和 {packaging} 核算展板报价",
            "metrics": {"panel_width_cm": 6, "panel_height_cm": 7},
        })
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["status"] == "PLAN_READY"
        producer_run, *consumer_runs = result["skill_executions"]
        assert producer_run["ball_id"] == producer
        assert len(consumer_runs) == 2
        assert {run["ball_id"]: run["sandbox_output"] for run in consumer_runs} == {
            _PRINT_QUOTE: {_QUOTE: 126},
            packaging: {_PACKAGING: 84},
        }
        for run in consumer_runs:
            assert run["input_payload"] == {_AREA: 42}
            assert run["input_evidence"][_AREA]["source_execution_id"] == producer_run["execution_id"]



@pytest.mark.parametrize("runtime_result", [{_AREA: True}, {_AREA: 221, "status": "FAILED"}])
def test_custom_dag_rejects_untrusted_producer_outputs(tmp_path: Path, runtime_result: dict) -> None:
    with _authenticated_client(tmp_path) as client:
        _publish_print_quote(client)
        producer = _publish_panel_area(client, "PANEL_AREA", runtime_result=runtime_result)

        result = _request_print_quote(client)
        assert result["status"] != "PLAN_READY"
        assert result["execution_evidence"]["read_only_calculation_completed"] is False
        receipt, = result["skill_executions"]
        assert receipt["ball_id"] == producer
        assert receipt["sandbox_output"] == runtime_result
        assert receipt["executed_ok"] is False


def test_custom_dag_blocks_derived_price_below_active_floor(tmp_path: Path) -> None:
    with _authenticated_client(tmp_path) as client:
        particles = client.app.state.runtime.particles
        policy_id, floor, _ = resolve_active_redline_and_floor(particles)
        assert particles.get_ball(policy_id).status == "ACTIVE"
        assert floor > 1

        consumer = _publish_calculator(
            client, "PRICE_TOTAL", ("unit_price",), _QUOTE,
            f"    return {{'{_QUOTE}': payload['unit_price'] * 2}}",
            [({"unit_price": price}, price * 2) for price in (10, 20, 30)],
        )
        producer = _publish_calculator(
            client, "PRICE_SOURCE", ("panel_width_cm",), "unit_price",
            "    return {'unit_price': payload['panel_width_cm']}",
            [({"panel_width_cm": price}, price) for price in (20, 30, 40)],
        )

        response = client.post("/api/v1/missions/execute-dag", json={
            "mission_brief": f"使用 {consumer} 核算展板报价",
            "metrics": {"panel_width_cm": 1},
            "requirements": ["unit_price"],
        })
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["status"] == "BLOCKED"
        assert policy_id in result["consensus_resolution"]["triggered_redline_ball_ids"]
        receipt, = result["skill_executions"]
        assert receipt["ball_id"] == producer
        assert receipt["sandbox_output"] == {"unit_price": 1}
        assert receipt["executed_ok"] is True
        assert result["execution_evidence"]["read_only_calculation_completed"] is False
