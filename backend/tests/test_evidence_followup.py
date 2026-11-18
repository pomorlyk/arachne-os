from __future__ import annotations

from fastapi.testclient import TestClient

from config import load_settings
from main import create_app


def _login(client, user_id):
    response = client.post("/api/v1/auth/login", json={
        "username": user_id, "password": "EvidenceFollowup#2026",
    })
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def _queue(client, headers):
    response = client.get("/api/v1/evidence-followups", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["followups"]


def _import(client, headers, sku, slot_id):
    response = client.post("/api/v1/ingest/document", headers=headers, json={
        "doc_title": "服务设备编号台账",
        "doc_format": "CSV",
        "raw_content": f"sku,name,base_unit_price,stock_tons\n{sku},维修仪表,14,3\n",
        "target_slot_id": slot_id,
        "auto_forge_query_skill": False,
    })
    assert response.status_code == 200, response.text
    return next(b["ball_id"] for b in response.json()["created_balls"] if b["ball_type"] == "DATA")


def _settings(tmp_path):
    return load_settings(
        _env_file=None, llm_api_key="", enforce_bearer_auth=True,
        bootstrap_password="EvidenceFollowup#2026",
        sqlite_db_url=f"sqlite+aiosqlite:///{tmp_path / 'evidence.db'}",
        vault_storage_dir=tmp_path / "vault", sandbox_workspace_dir=tmp_path / "sandbox",
    )


def test_chat_followup_independent_source_scope_replay_and_restart(tmp_path):
    settings = _settings(tmp_path)
    with TestClient(create_app(settings)) as client:
        requester = _login(client, "emp_chen")
        reviewer = _login(client, "leader_li")
        manager = _login(client, "mgr_zhang")
        other = _login(client, "emp_zhou")
        assert client.get("/api/v1/evidence-followups").status_code == 401
        reply = client.post("/api/v1/chat/message", headers=requester, json={
            "content": "申请给维修仪表打7折",
        })
        assert reply.status_code == 200, reply.text
        parent = reply.json()["ticket"]
        assert parent["status"] == "PENDING_CONTEXT"
        [initial] = _queue(client, requester)
        assert initial["parent_ticket_id"] == parent["ticket_id"]
        assert initial["can_identify"] and initial["subject_ref"] is None
        assert _queue(client, other) == []
        identify = f"/api/v1/evidence-followups/{initial['followup_id']}/identify"
        identity = {"subject_ref": "EQ-441A"}
        assert client.post(identify, headers=reviewer, json=identity).status_code == 403
        bound = client.post(identify, headers=requester, json=identity)
        assert bound.status_code == 200, bound.text
        child = bound.json()
        assert child["supplements_followup_id"] == initial["followup_id"]
        assert client.post(identify, headers=requester, json=identity).json() == child
        assert client.post(identify, headers=requester, json={"subject_ref": "EQ-WRONG"}).status_code == 409
        lookup_run = client.portal.call(client.app.state.runtime.hot_store.get_ticket, parent["ticket_id"]).sanitized_payload["verification_run"]
        assert lookup_run["subject_origin"] == "REQUESTER_SUPPLEMENT"
        assert lookup_run["assignment"] == "ASSIGNED"
        assert lookup_run["subject_ref"] == "EQ-441A"
        assert lookup_run["outcome"] == "NO_MATCH_IN_WINDOW"

        exact = _import(client, manager, "EQ-441A", "SLOT_LEADER_01")
        unrelated = _import(client, manager, "EQ-441B", "SLOT_LEADER_01")
        inaccessible = _import(client, manager, "EQ-441A", "SLOT_DEPT_MGR")
        resolve = f"/api/v1/evidence-followups/{child['followup_id']}/resolve"
        request_body = {"source_kind": "DATA_BALL", "source_ref": exact}
        assert client.post(resolve, headers=requester, json=request_body).status_code == 403
        assert client.post(resolve, headers=reviewer, json={"accepted": True}).status_code == 422
        for ref in (unrelated, inaccessible, "BALL_UNKNOWN"):
            assert client.post(resolve, headers=reviewer, json={
                "source_kind": "DATA_BALL", "source_ref": ref,
            }).status_code == 409
        response = client.post(resolve, headers=reviewer, json=request_body)
        assert response.status_code == 200, response.text
        reviewed = response.json()
        assert reviewed["status"] == "COMPLETED"
        assert reviewed["result"]["outcome"] == "INDEPENDENT_SOURCE_RECORDED"
        assert exact not in response.text
        assert client.post(resolve, headers=reviewer, json=request_body).json() == reviewed
        stored_parent = client.portal.call(client.app.state.runtime.hot_store.get_ticket, parent["ticket_id"])
        assert stored_parent.status == "PENDING_CONTEXT"
        progress = stored_parent.sanitized_payload["evidence_followup_progress"][child["followup_id"]]
        assert progress["source_fingerprint"] == reviewed["result"]["source_fingerprint"]

    with TestClient(create_app(settings)) as client:
        reviewer = _login(client, "leader_li")
        queue = {item["followup_id"]: item for item in _queue(client, reviewer)}
        assert queue[child["followup_id"]]["result"] == reviewed["result"]
        assert queue[initial["followup_id"]]["status"] == "SUPERSEDED"
        assert client.post(resolve, headers=reviewer, json=request_body).json() == reviewed
        events = client.app.state.runtime.vault.read_records(event_kind="EVIDENCE_FOLLOWUP_REVIEWED")
        assert len(events) == 1


def test_order_followup_needs_separate_registered_order(tmp_path):
    with TestClient(create_app(_settings(tmp_path))) as client:
        requester = _login(client, "emp_chen")
        source_author = _login(client, "emp_zhou")
        reviewer = _login(client, "leader_li")

        def import_order(headers, quantity):
            response = client.post("/api/v1/chat/message", headers=headers, json={
                "raw_wechat_forward": [f"王总确认下单{quantity}把A款人体工学椅，收货地址上海张江高科"],
            })
            assert response.status_code == 200, response.text
            return response.json()["ticket"]

        own = import_order(requester, 10)
        copied = import_order(source_author, 10)
        independent = import_order(source_author, 12)
        copied_id = copied["sanitized_payload"]["order_draft"]["order_id"]
        copied_reply = client.post("/api/v1/chat/message", headers=requester, json={
            "content": f"请给王总立即发货，订单号 {copied_id}",
        })
        assert copied_reply.status_code == 200, copied_reply.text
        [copied_pending] = _queue(client, reviewer)
        rejection = client.post(
            f"/api/v1/evidence-followups/{copied_pending['followup_id']}/resolve", headers=reviewer,
            json={"source_kind": "VERIFIED_ORDER_TICKET", "source_ref": copied["ticket_id"]},
        )
        assert rejection.status_code == 409
        requested_order = independent["sanitized_payload"]["order_draft"]["order_id"]
        # Even an accessible, attested catalog entry cannot satisfy an order-source gap.
        catalog = _import(client, _login(client, "mgr_zhang"), requested_order, own["slot_id"])
        reply = client.post("/api/v1/chat/message", headers=requester, json={
            "content": f"请给王总立即发货，订单号 {requested_order}",
        })
        assert reply.status_code == 200, reply.text
        assert reply.json()["ticket"]["status"] == "PENDING_CONTEXT"
        pending = next(item for item in _queue(client, reviewer) if item["subject_ref"] == requested_order)
        assert pending["allowed_source_kinds"] == ["VERIFIED_ORDER_TICKET"]
        lookup = reply.json()["ticket"]["sanitized_payload"]["verification_run"]
        assert lookup["outcome"] == "REQUIRES_AUTHORIZED_ORDER_LOOKUP"
        assert lookup["scanned_records"] == 0 and not lookup["source_refs"]
        resolve = f"/api/v1/evidence-followups/{pending['followup_id']}/resolve"
        assert client.post(resolve, headers=reviewer, json={
            "source_kind": "DATA_BALL", "source_ref": catalog,
        }).status_code == 409
        rejection = client.post(resolve, headers=reviewer, json={
            "source_kind": "VERIFIED_ORDER_TICKET", "source_ref": own["ticket_id"],
        })
        assert rejection.status_code == 409
        response = client.post(resolve, headers=reviewer, json={
            "source_kind": "VERIFIED_ORDER_TICKET", "source_ref": independent["ticket_id"],
        })
        assert response.status_code == 200, response.text
        result = response.json()["result"]
        assert result["source_kind"] == "VERIFIED_ORDER_TICKET"
        parent = client.portal.call(client.app.state.runtime.hot_store.get_ticket, pending["parent_ticket_id"])
        assert parent.status == "PENDING_CONTEXT"



def test_pending_evidence_binds_to_revision_and_redispatches(tmp_path):
    from functools import partial
    from swarm.evidence_followup import schedule_evidence_followup

    with TestClient(create_app(_settings(tmp_path))) as client:
        rt = client.app.state.runtime
        requester = _login(client, "emp_chen")
        reviewer = _login(client, "leader_li")
        reply = client.post("/api/v1/chat/message", headers=requester, json={
            "content": "申请给维修仪表打7折",
        })
        assert reply.status_code == 200, reply.text
        [old] = _queue(client, requester)
        parent = client.portal.call(rt.hot_store.get_ticket, old["parent_ticket_id"])
        parent.sanitized_payload["clean_text"] = "申请给另一台仪表打7折"
        client.portal.call(rt.hot_store.upsert_ticket, parent)

        stale = _queue(client, requester)[0]
        assert stale["status"] == "STALE" and not stale["can_identify"]
        assert client.post(
            f"/api/v1/evidence-followups/{old['followup_id']}/identify",
            headers=requester, json={"subject_ref": "EQ-NEW"},
        ).status_code == 409
        dispatch = partial(
            schedule_evidence_followup, hot_store=rt.hot_store, containers=rt.containers,
            vault=rt.vault, parent=parent, gap_code=old["gap_code"],
        )
        assert client.portal.call(partial(dispatch, account_directory={})) is None
        waiting = client.portal.call(rt.hot_store.get_ticket, parent.ticket_id)
        assert waiting.status == "PENDING_CONTEXT"
        assert waiting.sanitized_payload["verification_run"]["assignment"] == "REVIEWER_UNAVAILABLE"
        new = client.portal.call(partial(dispatch, account_directory=rt.auth_custody.account_directory))
        assert new["followup_id"] != old["followup_id"] and new["status"] == "OPEN"
        by_id = {item["followup_id"]: item for item in _queue(client, reviewer)}
        assert by_id[old["followup_id"]]["status"] == "STALE"
        assert by_id[new["followup_id"]]["status"] == "OPEN"


def test_lookup_filters_reimports_on_both_sides_of_the_excluded_record():
    from types import SimpleNamespace
    from swarm.readonly_verifier import independent_documents
    from core.claim_gate import digest_ref

    def record(ball, actor, content, document):
        return SimpleNamespace(event_kind="ENTERPRISE_DOCUMENT_INGESTED", record_hash=ball*8, payload={
            "actor_user_id": actor,
            "evidence_data_source": {
                "ball_id": ball, "content_sha256": content, "document_hash": "sha256:" + document,
            },
        })

    records = [
        record("reimport", "manager", "copy", "copydoc"),
        record("reparsed", "manager", "new_summary", "copydoc"),
        record("original", "manager", "copy", "copydoc"),
        record("own", "requester", "owncontent", "owndoc"),
        record("old_copy", "manager", "owncontent", "owndoc"),
        record("independent", "manager", "other", "otherdoc"),
    ]
    candidates = independent_documents(records, "requester", {digest_ref("original")})
    assert [att["ball_id"] for _, att in candidates] == ["independent"]
