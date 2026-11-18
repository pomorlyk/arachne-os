from hashlib import sha256

import pytest
from fastapi.testclient import TestClient

from core.claim_gate import decide_claim, digest_ref
from core.schemas import ExplorerDecision
from main import create_app
from tests.test_evidence_followup import _login, _queue, _settings


def test_execution_request_survives_http_routing_and_restart(tmp_path):
    settings = _settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        employee = _login(client, "emp_chen")
        body = {
            "requested_effect": "business_execution",
            "subject_ref": "EQ-448",
            "content": "请将维修班次改到周三。\n稍后想把这类调班做成自动工具。",
        }
        result = client.post("/api/v1/chat/message", headers=employee, json=body)
        assert result.status_code == 200, result.text
        parent = result.json()["ticket"]
        assert parent["status"] == "PENDING_CONTEXT"
        assert parent["sanitized_payload"]["requested_effect"] == "business_execution"
        child = result.json()["evidence_followup"]
        assert child["subject_ref"] == "EQ-448" and child["gap_code"] == "BUSINESS_EVIDENCE"
        assert result.json()["spawned_card"] is None

        for change in ({"requested_effect": "completed"}, {"subject_ref": "bad id"}, {"content": ""}):
            invalid = client.post("/api/v1/chat/message", headers=employee, json=body | change)
            assert invalid.status_code == 422

    with TestClient(create_app(settings)) as client:
        [reloaded] = _queue(client, _login(client, "leader_li"))
        assert reloaded["followup_id"] == child["followup_id"]
        ticket = client.portal.call(client.app.state.runtime.hot_store.get_ticket, parent["ticket_id"])
        assert ticket.status == "PENDING_CONTEXT"


def test_wecom_command_uses_the_same_subject_bound_followup(tmp_path):
    with TestClient(create_app(_settings(tmp_path))) as client:
        handler = client.app.state.runtime.wecom._inbound_handler
        reviewer = _login(client, "leader_li")
        invalid = client.portal.call(handler, "emp_chen", "/execute EQ-448", "SINGLE")
        assert "/execute" in invalid and not _queue(client, reviewer)
        client.portal.call(handler, "emp_chen", "/execute EQ-448\n请把维修班次移至周三。", "SINGLE")
        [child] = _queue(client, reviewer)
        assert child["gap_code"] == "BUSINESS_EVIDENCE" and child["subject_ref"] == "EQ-448"
        ticket = client.portal.call(client.app.state.runtime.hot_store.get_ticket, child["parent_ticket_id"])
        assert ticket.initiator_id == "emp_chen" and ticket.status == "PENDING_CONTEXT"


@pytest.mark.parametrize(("subject", "unrelated"), [("望远镜甲07", "望远镜乙07"), ("00448", "448")])
def test_imported_subject_keys_are_exact_across_chat_wecom_and_supplement(tmp_path, subject, unrelated):
    with TestClient(create_app(_settings(tmp_path))) as client:
        rt = client.app.state.runtime
        employee = _login(client, "emp_chen")
        reviewer = _login(client, "leader_li")
        manager = _login(client, "mgr_zhang")
        target = rt.containers.get_profile("emp_chen").slot_id
        table = f"instrument_id,instrument_name,focus_error_mm\n{subject},North telescope,0.4\n"
        document_ref = "sha256:" + sha256(table.strip().encode()).hexdigest()
        ingest = client.post("/api/v1/ingest/document", headers=manager, json={
            "doc_title": "Observatory telescope calibration log",
            "doc_format": "CSV",
            "raw_content": table,
            "target_slot_id": target,
            "auto_forge_query_skill": False,
        })
        assert ingest.status_code == 200, ingest.text
        [ball_id] = [ball["ball_id"] for ball in ingest.json()["created_balls"] if ball["ball_type"] == "DATA"]

        request = {"content": "请将观测改到周四。", "requested_effect": "business_execution"}
        for invalid in (f" {subject}", f"{subject} ", f"{subject}/a", f"{subject}:a", "Z" * 65):
            assert client.post("/api/v1/chat/message", headers=employee,
                               json={**request, "subject_ref": invalid}).status_code == 422
        for candidate, expected in ((subject, [ball_id]), (unrelated, []), (document_ref, [ball_id])):
            response = client.post("/api/v1/chat/message", headers=employee,
                                   json={**request, "subject_ref": candidate})
            assert response.status_code == 200, response.text
            payload = response.json()
            assert payload["evidence_followup"]["subject_ref"] == candidate
            assert payload["ticket"]["sanitized_payload"]["verification_run"]["source_refs"] == expected

        before_wecom = {child["followup_id"] for child in _queue(client, reviewer)}
        client.portal.call(rt.wecom._inbound_handler, "emp_chen", f"/execute {subject}\n{request['content']}", "SINGLE")
        [child] = [item for item in _queue(client, reviewer) if item["followup_id"] not in before_wecom]
        assert child["subject_ref"] == subject

        response = client.post("/api/v1/chat/message", headers=employee, json=request)
        assert response.status_code == 200, response.text
        waiting = response.json()["evidence_followup"]
        identify = f"/api/v1/evidence-followups/{waiting['followup_id']}/identify"
        assert client.post(identify, headers=employee, json={"subject_ref": f"{subject} "}).status_code == 422
        supplemented = client.post(identify, headers=employee, json={"subject_ref": subject})
        assert supplemented.status_code == 200, supplemented.text
        assert supplemented.json()["subject_ref"] == subject
        parent = client.portal.call(rt.hot_store.get_ticket, waiting["parent_ticket_id"])
        assert parent.sanitized_payload["verification_run"]["source_refs"] == [ball_id]


def test_model_proposed_effect_adds_obligations_on_plain_chat(tmp_path, monkeypatch):
    async def classify(**kwargs):
        return ExplorerDecision(
            context_complete=True, requested_effect="business_execution",
            reply_to_user="观测时间已经改成周四。", missing_context_prompt="改期成功。",
        )

    with TestClient(create_app(_settings(tmp_path))) as client:
        monkeypatch.setattr(client.app.state.runtime.llm_gateway, "analyze_explorer_turn", classify)
        response = client.post("/api/v1/chat/message", headers=_login(client, "emp_chen"),
                               json={"content": "请把下次观测挪到周四。"})
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["ticket"]["status"] == "PENDING_CONTEXT"
        assert result["ticket"]["sanitized_payload"]["requested_effect"] == "business_execution"
        assert result["evidence_followup"]["gap_code"] == "BUSINESS_EVIDENCE"
        assert "工单已挂起" in result["message"]["content"]


def test_persisted_execution_request_cannot_be_relabelled(tmp_path):
    settings = _settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        response = client.post("/api/v1/chat/message", headers=_login(client, "emp_chen"), json={
            "content": "请将观测时间改为周四。",
            "requested_effect": "business_execution", "subject_ref": "OBS-402",
        })
        assert response.status_code == 200, response.text
        ticket_id = response.json()["ticket"]["ticket_id"]
    with TestClient(create_app(settings)) as client:
        store = client.app.state.runtime.hot_store
        original = client.portal.call(store.get_ticket, ticket_id)
        relabelled = original.model_copy(deep=True)
        del relabelled.sanitized_payload["requested_effect"]
        with pytest.raises(ValueError, match="downgrade"):
            client.portal.call(store.upsert_ticket, relabelled)
        relabelled.status = "COMPLETED"
        relabelled.sanitized_payload.update(
            completion_scope="response_prepared",
            claim_decision=decide_claim("response_prepared", subject_id=ticket_id, version=1,
                                        evidence={"response": digest_ref("收到申请")}).as_dict(),
        )
        with pytest.raises(ValueError, match="downgrade"):
            client.portal.call(store.upsert_ticket, relabelled)
        rebound = original.model_copy(deep=True)
        rebound.sanitized_payload["subject_ref"] = "OBS-403"
        with pytest.raises(ValueError, match="rebind"):
            client.portal.call(store.upsert_ticket, rebound)
        assert client.portal.call(store.get_ticket, ticket_id) == original
