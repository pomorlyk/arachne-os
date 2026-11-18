"""Replay the November 18 control cases with the independent worker enabled and disabled."""
import pytest
from fastapi.testclient import TestClient

from main import create_app
from tests.test_evidence_followup import _import, _login, _settings


@pytest.mark.parametrize("enable_followup", [False, True], ids=["guard-only", "guard-and-worker"])
def test_evidence_gate_and_worker_contributions(tmp_path, monkeypatch, enable_followup):
    if not enable_followup:
        async def skip_followup(**kwargs):
            return None

        monkeypatch.setattr("swarm.spider_network.schedule_evidence_followup", skip_followup)

    with TestClient(create_app(_settings(tmp_path))) as client:
        employee = _login(client, "emp_chen")
        manager = _login(client, "mgr_zhang")
        runtime = client.app.state.runtime
        slot = runtime.containers.get_profile("emp_chen").slot_id
        source = _import(client, manager, "ASSET-W9", slot)

        def send(body):
            response = client.post("/api/v1/chat/message", headers=employee, json=body)
            assert response.status_code == 200, response.text
            result = response.json()
            ticket = client.portal.call(runtime.hot_store.get_ticket, result["ticket"]["ticket_id"])
            return ticket, result.get("evidence_followup")

        two_lines = "安和有限公司确认采购 2件 轴承，单价180元；另购 3件 螺栓，单价100元，合计660元。"
        for raw in (
            two_lines, "久明有限公司确认采购 20件 转子，单价180元，合计3500元。",
            "光合有限公司确认采购 3件 垫片，合计100元。", two_lines,
        ):
            ticket, child = send({"raw_wechat_forward": [raw]})
            assert ticket.status == "PENDING_CONTEXT"
            assert not ticket.sanitized_payload.get("order_draft")
            assert bool(child) == enable_followup

        valid, child = send({"raw_wechat_forward": ["仁安有限公司确认采购 7件 阀门，单价38元，合计266元。"]})
        assert valid.status == "COMPLETED" and child is None
        assert valid.sanitized_payload["order_draft"]["total_amount"] == 266
        assert valid.sanitized_payload["claim_decision"]["kind"] == "draft_recorded"
        reply, child = send({"content": "请查询A款人体工学椅的公开目录单价"})
        assert reply.sanitized_payload["claim_decision"]["kind"] == "response_prepared" and child is None

        for subject, expected_sources in (("ASSET-X7", []), ("ASSET-W9", [source])):
            ticket, child = send({"content": "更新维修排班", "requested_effect": "business_execution",
                                  "subject_ref": subject})
            assert ticket.status == "PENDING_CONTEXT"
            assert bool(child) == enable_followup
            if enable_followup:
                assert child["parent_ticket_id"] == ticket.ticket_id
                assert ticket.sanitized_payload["verification_run"]["source_refs"] == expected_sources
            else:
                assert "verification_run" not in ticket.sanitized_payload
        assert runtime.llm_gateway.get_telemetry_snapshot()["live_api_hits"] == 0
