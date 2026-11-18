import hashlib

import pytest
from fastapi.testclient import TestClient

from config import load_settings
from core.schemas import CapabilityBall
from main import create_app


def _client(tmp_path, *, enforce_bearer_auth):
    settings = load_settings(
        _env_file=None, enforce_bearer_auth=enforce_bearer_auth, llm_api_key="",
        bootstrap_password="scope-test-password",
        vault_storage_dir=tmp_path / "vault",
        sandbox_workspace_dir=tmp_path / "sandbox",
        sqlite_db_url=f"sqlite+aiosqlite:///{tmp_path}/test.db",
    )
    return TestClient(create_app(settings))


@pytest.fixture
def client(tmp_path):
    with _client(tmp_path, enforce_bearer_auth=True) as session:
        yield session


def login(client, user_id):
    response = client.post("/api/v1/auth/login", json={
        "username": user_id, "password": "scope-test-password",
    })
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['token']}"}


def register_candidate(rt, target):
    skill = CapabilityBall(
        ball_id="BALL_SCOPE_TEST", ball_type="SKILL", title="换算", content="数值乘二",
        owner_slot_ids=[target], status="CANDIDATE",
    )
    rt.particles.register_ball(skill, record_to_vault=True)
    source = "def execute_skill(payload):\n    return {'result': payload['units'] * 2}\n"
    report = rt.arena.register_candidate(
        proposal_id="PROP_FAB1", ball_id=skill.ball_id, source_code=source,
        source_hash=hashlib.sha256(source.encode()).hexdigest(),
        proposer_id="emp_chen", target_slot_id=target,
    )
    review = {
        "approved_source_hash": report.source_hash,
        "independent_samples": [
            {"input_payload": {"units": units}, "expected_output": 2 * units}
            for units in (2, 3, 5)
        ],
    }
    return skill.ball_id, f"/api/v1/evolution/candidates/{report.proposal_id}/publish", review


def test_direct_publication_enforces_bound_target(client):
    rt = client.app.state.runtime
    ball, path, body = register_candidate(rt, "SLOT_BOSS")
    manager = login(client, "mgr_zhang")
    assert client.post(path, headers=manager, json=body).status_code == 403
    assert rt.particles.get_ball(ball).status == "CANDIDATE"
    assert not rt.vault.read_records(event_kind="ARENA_CANDIDATE_REVIEWED")
    boss = login(client, "boss_lin")
    response = client.post(path, headers=boss, json=body)
    assert response.status_code == 200, response.text
    assert response.json()["validation"]["affected_slot_ids"] == ["SLOT_BOSS"]
    assert ball in rt.containers.get_slot("SLOT_BOSS").ball_ids
    assert client.post(path, headers=manager, json=body).status_code == 403


@pytest.mark.parametrize("via_restore", [False, True])
def test_demo_candidate_publication_requires_bearer_even_with_boss_identity(tmp_path, via_restore):
    with _client(tmp_path, enforce_bearer_auth=False) as client:
        rt = client.app.state.runtime
        ball, path, body = register_candidate(rt, "SLOT_BOSS")
        if via_restore:
            path = "/api/v1/lifecycle/restore"
            body.update(ball_id=ball, independent_approval=True)
        identity_field = "actor_user_id" if via_restore else "reviewer_id"

        assert client.post(path, json=body).status_code == 401
        assert client.post(path, json={**body, identity_field: "boss_lin"}).status_code == 401
        assert client.post(path, headers={"Authorization": "Bearer invalid"}, json=body).status_code == 401
        assert rt.particles.get_ball(ball).status == "CANDIDATE"
        assert not rt.vault.read_records(event_kind="ARENA_CANDIDATE_REVIEWED")

        response = client.post(path, headers=login(client, "boss_lin"), json=body)
        assert response.status_code == 200, response.text
        assert rt.particles.get_ball(ball).status == "ACTIVE"


def test_parent_lease_is_in_review_scope_for_publication_and_restore(client):
    rt = client.app.state.runtime
    home = "SLOT_FOLLOWUP_01"
    parent = CapabilityBall(
        ball_id="BALL_LEASED_PARENT", ball_type="DATA", title="基础口径", content="原始换算",
        owner_slot_ids=[home], status="ACTIVE",
    )
    rt.particles.register_ball(parent)
    rt.containers.attach_ball_to_slot(home, parent.ball_id)
    rt.containers.borrow_ball("SLOT_BOSS", home, parent.ball_id)
    ball, path, body = register_candidate(rt, home)
    rt.arena.register_mitosis_hook(
        proposal_id="PROP_FAB1", parent_ball_id=parent.ball_id, child_a_id="", child_b_id=ball,
    )
    manager = login(client, "mgr_zhang")
    restore = {**body, "ball_id": ball, "independent_approval": True}
    assert client.post(path, headers=manager, json=body).status_code == 403
    assert client.post("/api/v1/lifecycle/restore", headers=manager, json=restore).status_code == 403
    assert rt.particles.get_ball(parent.ball_id).status == "ACTIVE"
    assert any(l.ball_id == parent.ball_id for l in rt.containers.get_slot("SLOT_BOSS").borrowed_balls)
    assert not rt.vault.read_records(event_kind="ARENA_CANDIDATE_REVIEWED")

    response = client.post("/api/v1/lifecycle/restore", headers=login(client, "boss_lin"), json=restore)
    assert response.status_code == 200, response.text
    assert rt.particles.get_ball(parent.ball_id).status == "DEPRECATED"
    assert ball in rt.containers.get_slot(home).ball_ids
    boss_slot = rt.containers.get_slot("SLOT_BOSS")
    assert ball not in boss_slot.ball_ids
    assert all(l.ball_id != parent.ball_id for l in boss_slot.borrowed_balls)
    migration = rt.vault.read_records(event_kind="BALL_MITOSIS_COMPLETED")[-1].payload
    assert migration["mounted_slot_ids"] == [home]
    assert migration["revoked_lease_slot_ids"] == ["SLOT_BOSS"]
    assert client.post(path, headers=manager, json=body).status_code == 403


def test_legacy_proposal_uses_original_slot_after_proposer_transfer(client):
    rt = client.app.state.runtime
    proposal = client.post("/api/v1/evolution/propose", headers=login(client, "emp_chen"),
                           json={"natural_instruction": "金额的6%服务费"})
    assert proposal.status_code == 200
    data = proposal.json()["arena_report"]
    candidate = rt.arena._candidates[data["proposal_id"]]
    assert candidate.pop("target_slot_id") == "SLOT_FOLLOWUP_01"
    rt.containers.get_profile("emp_chen").slot_id = "SLOT_BOSS"
    review = {
        "approved_source_hash": data["source_hash"],
        "independent_samples": [
            {"input_payload": {"amount": n}, "expected_output": n * 0.06}
            for n in (10, 250, 5000)
        ],
    }
    response = client.post(f"/api/v1/evolution/candidates/{data['proposal_id']}/publish",
                           headers=login(client, "mgr_zhang"), json=review)
    assert response.status_code == 200, response.text
    assert data["minted_ball_id"] in rt.containers.get_slot("SLOT_FOLLOWUP_01").ball_ids
    assert data["minted_ball_id"] not in rt.containers.get_slot("SLOT_BOSS").ball_ids


@pytest.mark.parametrize("failed_status", [False, True])
def test_publication_requires_explicit_numeric_port_agreement(client, failed_status):
    runtime = client.app.state.runtime
    slot_id = runtime.containers.get_profile("boss_lin").slot_id
    ball = CapabilityBall(
        ball_id="BALL_SKILL_PANEL_AREA_REVIEW",
        ball_type="SKILL",
        title="展板面积核验",
        content="计算展板面积。",
        owner_slot_ids=[slot_id],
        status="CANDIDATE",
    )
    runtime.particles.register_ball(ball, record_to_vault=True)
    field = "panel_area_cm2"
    status = "FAILED" if failed_status else "ok"
    source = (
        f"SKILL_CONTRACT = {{'outputs': {{'{field}': {{'type': 'integer', 'unit': 'cm2'}}}}}}\n"
        "def execute_skill(payload):\n"
        "    area = payload['side_cm'] ** 2\n"
        f"    return {{'result': 1, '{field}': area, 'status': '{status}'}}\n"
    )
    report = runtime.arena.register_candidate(
        proposal_id="PROP_11EA", ball_id=ball.ball_id, source_code=source,
        source_hash=hashlib.sha256(source.encode()).hexdigest(),
        proposer_id="emp_chen", target_slot_id=slot_id,
    )
    path = f"/api/v1/evolution/candidates/{report.proposal_id}/publish"
    headers = login(client, "boss_lin")

    def publish(expected):
        response = client.post(path, headers=headers, json={
            "approved_source_hash": report.source_hash,
            "independent_samples": [
                {"input_payload": {"side_cm": side}, "expected_output": expected(side ** 2)}
                for side in (2, 3, 5)
            ],
        })
        assert response.status_code == 200, response.text
        return response.json()

    def assert_rejected(expected):
        result = publish(expected)
        assert result["status"] == "VALIDATION_FAILED"
        assert result["validation"]["passed"] is False
        assert all(not sample["matched"] for sample in result["validation"]["samples"])
        assert runtime.particles.get_ball(ball.ball_id).status == "CANDIDATE"
        assert ball.ball_id not in runtime.containers.get_effective_ball_ids(slot_id)

    if failed_status:
        assert_rejected(lambda area: {"result": 1, field: area, "status": "FAILED"})
    else:
        assert_rejected(lambda _area: 1)
        assert_rejected(lambda _area: {"result": 1})
        assert_rejected(lambda area: {"result": 1, field: area + 1})
        assert_rejected(lambda area: {"result": 1, field: str(area)})
        assert_rejected(lambda area: {"result": 2, field: area})

        result = publish(lambda area: {"result": 1, field: area})
        assert result["status"] == "ACTIVE"
        assert result["validation"]["passed"] is True
        assert ball.ball_id in runtime.containers.get_effective_ball_ids(slot_id)
