import hashlib

import pytest
from fastapi.testclient import TestClient

from config import load_settings
from core.llm_gateway import LLMGateway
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


def test_http_evolution_and_dag_compose_new_audio_archive_skills(client, monkeypatch):
    source_request = "根据音频时长和采样频率计算每声道 PCM 采样点数"
    target_request = "根据每声道采样点数计算双声道十六位 PCM 原始字节数"
    sample_count = "pcm_sample_count_per_channel"
    byte_count = "pcm_archive_byte_count"
    source_contract = {
        "inputs": {
            "audio_duration_seconds": {"type": "integer", "unit": "s"},
            "audio_sample_rate_hz": {"type": "integer", "unit": "Hz"},
        },
        "outputs": {sample_count: {"type": "integer", "unit": "samples/channel"}},
    }
    target_contract = {
        "inputs": {sample_count: {"type": "integer", "unit": "samples/channel"}},
        "outputs": {byte_count: {"type": "integer", "unit": "byte"}},
    }
    generated = {
        source_request: (
            "PCM 单声道采样点数",
            ["音频归档", "信号采样"],
            f"SKILL_CONTRACT = {source_contract!r}\n"
            "def execute_skill(payload):\n"
            "    count = payload['audio_duration_seconds'] * payload['audio_sample_rate_hz']\n"
            f"    return {{'{sample_count}': count}}\n",
        ),
        target_request: (
            "PCM 双声道归档容量",
            ["音频归档", "介质容量"],
            f"SKILL_CONTRACT = {target_contract!r}\n"
            "def execute_skill(payload):\n"
            f"    return {{'{byte_count}': payload['{sample_count}'] * 4}}\n",
        ),
    }

    # Only the offline model response is synthetic. Both arena passes and
    # the mission use their real HTTP endpoints and isolated subprocesses.
    async def synthesize_offline(_gateway, instruction):
        return generated[instruction]

    monkeypatch.setattr(LLMGateway, "synthesize_artisan_skill", synthesize_offline)
    proposer = login(client, "mgr_zhang")
    reviewer = login(client, "boss_lin")

    def propose_and_publish(instruction, samples):
        proposal = client.post("/api/v1/evolution/propose", headers=proposer, json={
            "natural_instruction": instruction,
        })
        assert proposal.status_code == 200, proposal.text
        report = proposal.json()["arena_report"]
        assert report["candidate_status"] == "CANDIDATE", report
        assert report["validation_status"] == "INDEPENDENT_REVIEW_REQUIRED"
        assert report["promoted"] is False

        publication = client.post(
            f"/api/v1/evolution/candidates/{report['proposal_id']}/publish",
            headers=reviewer,
            json={
                "approved_source_hash": report["source_hash"],
                "independent_samples": [
                    {"input_payload": payload, "expected_output": expected}
                    for payload, expected in samples
                ],
            },
        )
        assert publication.status_code == 200, publication.text
        published = publication.json()
        assert published["status"] == "ACTIVE", published
        assert published["validation"]["passed"] is True
        return published["mounted_ball"]["ball_id"]

    target = propose_and_publish(target_request, [
        ({sample_count: count}, {byte_count: encoded})
        for count, encoded in ((512, 2048), (1024, 4096), (44100, 176400))
    ])
    source = propose_and_publish(source_request, [
        ({"audio_duration_seconds": seconds, "audio_sample_rate_hz": rate}, {sample_count: count})
        for seconds, rate, count in ((2, 8000, 16000), (3, 16000, 48000), (4, 24000, 96000))
    ])

    mission = client.post("/api/v1/missions/execute-dag", headers=proposer, json={
        "mission_brief": f"使用 {target} 核算本段录像的 PCM 音轨归档容量",
        "metrics": {"audio_duration_seconds": 10, "audio_sample_rate_hz": 48000},
        "requirements": [sample_count],
    })
    assert mission.status_code == 200, mission.text
    result = mission.json()
    assert result["status"] == "PLAN_READY", result["execution_evidence"]
    upstream, downstream = result["skill_executions"]
    assert (upstream["ball_id"], downstream["ball_id"]) == (source, target)
    for receipt in (upstream, downstream):
        assert receipt["executed_ok"] is True
        assert receipt["isolation_mode"] == "python -I"
    assert upstream["sandbox_output"] == {sample_count: 480000}
    assert downstream["input_payload"] == upstream["sandbox_output"]
    assert downstream["sandbox_output"] == {byte_count: 1920000}
    assert downstream["input_evidence"][sample_count]["source_execution_id"] == upstream["execution_id"]
    assert result["execution_evidence"]["read_only_calculation_completed"] is True
