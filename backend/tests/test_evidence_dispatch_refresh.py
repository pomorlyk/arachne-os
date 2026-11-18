from functools import partial
from types import SimpleNamespace

from fastapi.testclient import TestClient

from core.schemas import WorkTicket
from main import create_app
from swarm.evidence_followup import schedule_evidence_followup
from swarm.readonly_verifier import check_workspace_evidence
from tests.test_evidence_followup import _login, _settings


async def test_lookup_skips_ledger_when_initiator_has_no_mounted_sources():
    containers = SimpleNamespace(get_effective_ball_ids=lambda slot_id: set())
    parent = SimpleNamespace(ticket_id="CALIBRATION_CHECK", initiator_id="observer", slot_id="OBSERVATORY")

    result = await check_workspace_evidence(
        None, containers, None, parent, gap_code="CALIBRATION_LOG",
        subject_ref="TEL-3942", parent_revision="revision",
    )

    assert result["outcome"] == "NO_ACCESSIBLE_SOURCES"
    assert result["scanned_records"] == 0
    assert result["source_refs"] == []


def test_calibration_check_uses_log_imported_between_dispatch_attempts(tmp_path):
    with TestClient(create_app(_settings(tmp_path))) as client:
        rt = client.app.state.runtime
        manager = _login(client, "mgr_zhang")
        requester_slot = rt.containers.get_profile("emp_chen").slot_id
        parent = WorkTicket(
            ticket_id="CALIBRATION_CHECK",
            subtree_root_id="root",
            node_id=rt.containers.resolve_node_id_for_slot(requester_slot),
            initiator_id="emp_chen",
            slot_id=requester_slot,
            facade_bot="GOVERNANCE",
            status="PENDING_CONTEXT",
            summary="Check observatory telescope calibration",
            sanitized_payload={"observation_night": "2026-11-18"},
        )
        client.portal.call(rt.hot_store.upsert_ticket, parent)

        def dispatch(directory):
            stored = client.portal.call(rt.hot_store.get_ticket, parent.ticket_id)
            return client.portal.call(partial(
                schedule_evidence_followup, hot_store=rt.hot_store, containers=rt.containers,
                vault=rt.vault, parent=stored, gap_code="CALIBRATION_LOG", subject_ref="TEL-3942",
                account_directory=directory,
            ))

        assert dispatch({}) is None
        waiting = client.portal.call(rt.hot_store.get_ticket, parent.ticket_id)
        first_run = waiting.sanitized_payload["verification_run"]
        assert first_run["assignment"] == "REVIEWER_UNAVAILABLE"
        assert first_run["source_refs"] == []

        response = client.post("/api/v1/ingest/document", headers=manager, json={
            "doc_title": "Observatory telescope calibration log",
            "doc_format": "CSV",
            "raw_content": "instrument_id,instrument_name,focus_error_mm\nTEL-3942,North telescope,0.4\n",
            "target_slot_id": requester_slot,
            "auto_forge_query_skill": False,
        })
        assert response.status_code == 200, response.text
        [source] = [b["ball_id"] for b in response.json()["created_balls"] if b["ball_type"] == "DATA"]

        directory = rt.auth_custody.account_directory
        followup = dispatch(directory)
        after_retry = client.portal.call(rt.hot_store.get_ticket, parent.ticket_id)
        run = after_retry.sanitized_payload["verification_run"]
        assert run["assignment"] == "ASSIGNED"
        assert run["outcome"] == "REFERENCE_FOUND_REQUIRES_REVIEW"
        assert run["source_refs"] == [source]
        assert run["scanned_records"] > first_run["scanned_records"]
        assert followup["status"] == "OPEN"
        assert after_retry.status == "PENDING_CONTEXT"
        assert dispatch(directory) == followup
