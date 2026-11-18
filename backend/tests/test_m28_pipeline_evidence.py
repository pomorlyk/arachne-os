from hashlib import sha256
from types import SimpleNamespace

import pytest

from config import load_settings
from core.blackbox_vault import BlackBoxVault
from core.containers import ContainerRegistry
from core.particles import ParticleEngine
from core.schemas import CapabilityBall, UnitSlot
from swarm.skill_pipeline_composer import SkillPipelineComposer


@pytest.fixture
def composer(tmp_path):
    settings = load_settings(llm_api_key='', vault_storage_dir=tmp_path / 'vault',
                             sandbox_workspace_dir=tmp_path / 'sandbox',
                             sqlite_db_url=f'sqlite+aiosqlite:///{tmp_path}/test.db')
    vault = BlackBoxVault(settings.vault_storage_dir)
    particles = ParticleEngine(vault)
    for bid in ('BALL_DATA_BULK_DISCOUNT_MATRIX', 'BALL_DATA_SHIPPING_RULE_DOC', 'BALL_SKILL_ORDER_CHECKLIST'):
        particles.register_ball(CapabilityBall(ball_id=bid, ball_type='DATA', title=bid,
                                               content='Reference only', owner_slot_ids=[]))
    containers = ContainerRegistry()
    containers._slots['SLOT_TEST'] = UnitSlot(slot_id='SLOT_TEST', slot_name='test', occupant_id='creator')
    return SkillPipelineComposer(SimpleNamespace(settings=settings, vault=vault,
                                  particles=particles, containers=containers))


def test_template_is_unvalidated_candidate_unmounted(composer):
    result = composer.compose_and_verify_pipeline(preset_id='pipe_end_to_end_order_profit', target_slot_id='SLOT_TEST')
    assert result['master_ball']['status'] == 'CANDIDATE'
    assert result['mounted_to_slot_id'] is None
    assert result['validation_status'] == 'UNVALIDATED'
    assert result['evidence_provenance']['implementation'] in ('PRESET_TEMPLATE', 'COMPOSED_SANDBOX_CHAIN')
    assert result['sandbox_verification']['process_passed'] is True
    assert result['sandbox_verification']['passed'] is False
    assert not composer._state.containers.get_slot('SLOT_TEST').ball_ids
    assert [stage['source_ball_id'] for stage in result['stage_breakdown']] == [
        'BALL_DATA_BULK_DISCOUNT_MATRIX',
        'BALL_DATA_SHIPPING_RULE_DOC',
        'BALL_SKILL_ORDER_CHECKLIST',
    ]
    assert all(stage['execution_status'] == 'TEMPLATE_CALCULATION' for stage in result['stage_breakdown'])
    assert all('content' not in source and 'code_excerpt' not in source for source in result['source_balls'])


@pytest.mark.parametrize('source', ['MISSING', 'BALL_DATA_BULK_DISCOUNT_MATRIX'])
def test_missing_or_inactive_source_is_rejected(composer, source):
    if source != 'MISSING':
        composer._state.particles.get_ball(source).status = 'CANDIDATE'
    with pytest.raises(ValueError, match='source|Source'):
        composer.compose_and_verify_pipeline(preset_id='pipe_end_to_end_order_profit',
                                            source_skill_ball_ids=[source, "BALL_DATA_SHIPPING_RULE_DOC", "BALL_SKILL_ORDER_CHECKLIST"])
    assert composer.get_history()['composed_count'] == 0


def test_unknown_instructions_do_not_select_profit_template(composer):
    with pytest.raises(ValueError, match='preset'):
        composer.compose_and_verify_pipeline(pipeline_instruction='Translate poetry into French')
    with pytest.raises(ValueError, match='preset'):
        composer.compose_and_verify_pipeline(preset_id='missing')


def test_execution_needs_explicit_sandbox_preview_and_known_pipeline(composer):
    result = composer.compose_and_verify_pipeline(preset_id='pipe_end_to_end_order_profit', target_slot_id='SLOT_TEST')
    with pytest.raises(ValueError, match='sandbox_preview'):
        composer.execute_pipeline(pipeline_id=result['pipeline_id'])
    with pytest.raises(KeyError):
        composer.execute_pipeline(ball_id='BALL_DATA_SHIPPING_RULE_DOC', sandbox_preview=True)
    preview = composer.execute_pipeline(pipeline_id=result['pipeline_id'], sandbox_preview=True)
    assert preview['status'] == 'SANDBOX_ONLY'
    assert preview['execution_evidence']['business_execution_completed'] is False
    assert preview['validation_status'] == 'UNVALIDATED'
    with pytest.raises(KeyError):
        composer.execute_pipeline(pipeline_id='unknown', sandbox_preview=True)


def test_zero_is_preserved_and_invalid_numbers_rejected(composer):
    result = composer.compose_and_verify_pipeline(preset_id='pipe_end_to_end_order_profit', target_slot_id='SLOT_TEST',
                                                test_payload={'quantity': 0, 'unit_price': 0, 'tax_rate': 0, 'weight_kg': 0})
    assert result['final_output']['discounted_amount'] == 0
    assert result['final_output']['tax_amount'] == 0
    for payload in ({'quantity': -1}, {'quantity': float('nan')}, {'unit_price': 'bad'}, {'tax_rate': None}):
        with pytest.raises(ValueError):
            composer.execute_pipeline(pipeline_id=result['pipeline_id'], payload=payload, sandbox_preview=True)


def test_preview_rejects_changed_source(composer):
    result = composer.compose_and_verify_pipeline(preset_id='pipe_end_to_end_order_profit', target_slot_id='SLOT_TEST')
    path = composer.sandbox_dir / result['script_filename']
    path.write_text('def execute_skill(payload):\n    return {"result": 0}\n')
    with pytest.raises(ValueError, match='source changed'):
        composer.execute_pipeline(pipeline_id=result['pipeline_id'], sandbox_preview=True)


def test_pipeline_api_requires_independent_review_and_persists(tmp_path):
    from fastapi.testclient import TestClient
    from main import create_app

    settings = load_settings(llm_api_key='', enforce_bearer_auth=True,
                             vault_storage_dir=tmp_path / 'vault', sandbox_workspace_dir=tmp_path / 'sandbox',
                             sqlite_db_url=f'sqlite+aiosqlite:///{tmp_path}/pipeline.db')
    def login(client, role):
        service = client.app.state.runtime.auth_custody
        account = next(a for a in service.list_public_accounts() if a.role_view == role)
        service.set_password(account.user_id, 'pipeline-test-password')
        token = client.post('/api/v1/auth/login', json={'username': account.user_id, 'password': 'pipeline-test-password'}).json()['token']
        return account, {'Authorization': f'Bearer {token}'}

    with TestClient(create_app(settings)) as client:
        creator, manager_headers = login(client, 'manager')
        reviewer, boss_headers = login(client, 'boss')
        _, employee_headers = login(client, 'employee')
        assert client.post('/api/v1/pipelines/compose', json={'preset_id': 'pipe_end_to_end_order_profit'}, headers=employee_headers).status_code == 403
        composed = client.post('/api/v1/pipelines/compose', json={'preset_id': 'pipe_end_to_end_order_profit'}, headers=manager_headers)
        assert composed.status_code == 200
        data = composed.json()
        assert data['proposer_id'] == creator.user_id
        rt = client.app.state.runtime
        assert rt.particles.get_ball(data['master_ball_id']).status == 'CANDIDATE'
        assert client.post('/api/v1/pipelines/execute', json={'pipeline_id': data['pipeline_id']}, headers=manager_headers).status_code == 400
        assert client.post('/api/v1/pipelines/execute', json={'ball_id': 'BALL_SKILL_ORDER_CHECKLIST', 'sandbox_preview': True}, headers=manager_headers).status_code == 404
        assert client.post('/api/v1/pipelines/compose', json={'preset_id': 'pipe_end_to_end_order_profit', 'source_skill_ball_ids': []}, headers=manager_headers).status_code == 400
        samples = [{'input_payload': {'quantity': q, 'unit_price': 100, 'cost_unit_price': 40, 'weight_kg': 2, 'tax_rate': 0},
                    'expected_output': {'result': expected}}
                   for q, expected in ((1, 50), (2, 110), (3, 170))]
        review = {'approved_source_hash': data['source_hash'], 'independent_samples': samples}
        publish_path = f"/api/v1/evolution/candidates/{data['proposal_id']}/publish"
        assert client.post(publish_path, json=review, headers=manager_headers).status_code == 403
        assert client.post(publish_path, json={**review, 'approved_source_hash': '0' * 64}, headers=boss_headers).status_code == 422
        assert client.post(publish_path, json={**review, 'independent_samples': [samples[0]] * 3}, headers=boss_headers).status_code == 422
        wrong = [{**sample, 'expected_output': {'result': -1}} for sample in samples]
        failed = client.post(publish_path, json={**review, 'independent_samples': wrong}, headers=boss_headers)
        assert failed.status_code == 200
        assert failed.json()['status'] == 'VALIDATION_FAILED'
        assert rt.particles.get_ball(data['master_ball_id']).status == 'CANDIDATE'
        assert data['master_ball_id'] not in rt.containers.get_slot(data['target_slot_id']).ball_ids
        published = client.post(publish_path, json=review, headers=boss_headers)
        assert published.status_code == 200
        assert published.json()['status'] == 'ACTIVE'
        assert data['master_ball_id'] in rt.containers.get_slot(data['target_slot_id']).ball_ids
        assert len(rt.skill_pipeline_composer._composed_pipelines) == 1
        assert rt.vault.verify_chain_integrity().intact

    with TestClient(create_app(settings)) as restored:
        rt = restored.app.state.runtime
        report = next(r for r in rt.arena.list_reports() if r.proposal_id == data['proposal_id'])
        assert report.promoted and report.validation_status == 'INDEPENDENTLY_REVIEWED'
        _, manager_headers = login(restored, 'manager')
        history = restored.get('/api/v1/pipelines/history', headers=manager_headers).json()
        restored_record, = history['composed_pipelines']
        assert restored_record['pipeline_id'] == data['pipeline_id']
        assert restored_record['receipt_version'] == 1
        replay = restored.post('/api/v1/pipelines/execute', json={
            'pipeline_id': data['pipeline_id'], 'sandbox_preview': True,
        }, headers=manager_headers)
        assert replay.status_code == 200
        assert replay.json()['execution_evidence']['source_hash'] == data['source_hash']


def test_dynamic_chain_2_to_5_balls_executes_embedded_skill_in_sandbox(tmp_path):
    """回归验证：支持 2~5 颗任意 ACTIVE 球自由串联，并真正内联执行源 SKILL 算子。"""
    from pathlib import Path

    settings = load_settings(
        llm_api_key='',
        vault_storage_dir=tmp_path / 'vault',
        sandbox_workspace_dir=tmp_path / 'sandbox',
        sqlite_db_url=f'sqlite+aiosqlite:///{tmp_path}/dyn_chain.db',
    )
    vault = BlackBoxVault(settings.vault_storage_dir)
    particles = ParticleEngine(vault)
    containers = ContainerRegistry()
    containers._slots['SLOT_TEST'] = UnitSlot(slot_id='SLOT_TEST', slot_name='test', occupant_id='creator')
    skill_path = Path(settings.sandbox_workspace_dir) / 'skill_custom_fee.py'
    skill_path.parent.mkdir(parents=True, exist_ok=True)
    skill_path.write_text(
        'def execute_skill(payload: dict) -> dict:\n'
        '    amt = float(payload.get("order_amount", 0))\n'
        '    return {"status": "ok", "result": round(amt * 0.05, 2)}\n',
        encoding='utf-8',
    )
    particles.register_ball(CapabilityBall(ball_id='B_DATA_1', ball_type='DATA', title='资料1', content='ok', owner_slot_ids=['SLOT_TEST']))
    particles.register_ball(CapabilityBall(ball_id='B_SKILL_1', ball_type='SKILL', title='5%服务费算子', content='5%', executable_code_path='skill_custom_fee.py', owner_slot_ids=['SLOT_TEST']))
    particles.register_ball(CapabilityBall(ball_id='B_AUTH_1', ball_type='AUTHORITY', title='常规授权', content='ok', owner_slot_ids=['SLOT_TEST']))
    particles.register_ball(CapabilityBall(ball_id='B_DATA_2', ball_type='DATA', title='资料2', content='ok', owner_slot_ids=['SLOT_TEST']))

    comp = SkillPipelineComposer(SimpleNamespace(settings=settings, vault=vault, particles=particles, containers=containers))
    res4 = comp.compose_and_verify_pipeline(
        pipeline_title='四球自由链',
        source_skill_ball_ids=['B_DATA_1', 'B_SKILL_1', 'B_AUTH_1', 'B_DATA_2'],
        target_slot_id='SLOT_TEST',
        test_payload={'order_amount': 2000.0},
    )
    assert res4['domain_mode'] == 'DYNAMIC_CHAIN'
    assert res4['evidence_provenance']['implementation'] == 'COMPOSED_SANDBOX_CHAIN'
    assert res4['evidence_provenance']['source_code_executed'] is True
    assert len(res4['stage_breakdown']) == 4
    assert [s['source_ball_id'] for s in res4['stage_breakdown']] == ['B_DATA_1', 'B_SKILL_1', 'B_AUTH_1', 'B_DATA_2']
    assert res4['final_output']['aggregated_metric'] is None
    assert res4['sandbox_verification']['sample_output']['result'] is None
    assert res4['final_output']['executed_skill_count'] == 1
    assert res4['stage_breakdown'][0]['execution_status'] == 'REFERENCE_ONLY'
    receipt, = res4['evidence_provenance']['source_skill_receipts']
    assert receipt['inputs'] == {'order_amount': 2000.0}
    assert receipt['outputs']['result'] == 100.0
    assert receipt['execution_status'] == 'EXECUTED'


@pytest.mark.parametrize('mode', ['error', 'raise', 'nonfinite'])
def test_preview_records_failed_hook_and_skips_dependent_stage(composer, mode):
    scripts = {
        'B_FIRST': '''
def execute_skill(payload):
    return {"status": "ok", "result": 5, "named_output": payload["quantity"] + 1}
''',
        'B_SECOND': '''
def execute_skill(payload):
    assert "result" not in payload
    mode = payload.get("mode")
    if mode == "raise":
        raise ValueError("skill error")
    if mode == "nonfinite":
        return {"result": float("nan")}
    if mode == "error":
        return {"status": "ERROR", "error": "tool rejected"}
    return {"result": payload["named_output"] + 1}
''',
        'B_THIRD': 'def execute_skill(payload):\n    return {"result": 30}\n',
    }
    for ball_id, script in scripts.items():
        path = composer.sandbox_dir / f'{ball_id}.py'
        path.write_text(script, encoding='utf-8')
        composer._state.particles.register_ball(CapabilityBall(
            ball_id=ball_id, ball_type='SKILL', title=ball_id, content='',
            executable_code_path=path.name,
        ))
    composed = composer.compose_and_verify_pipeline(
        source_skill_ball_ids=list(scripts), test_payload={'quantity': 2},
        target_slot_id='SLOT_TEST',
    )
    preview = composer.execute_pipeline(
        pipeline_id=composed['pipeline_id'], sandbox_preview=True,
        payload={'quantity': 3, 'mode': mode},
    )
    assert preview['ok'] is False
    assert preview['status'] == 'SANDBOX_FAILED'
    assert preview['final_output'] == {}
    assert preview['execution_evidence']['process_passed'] is True
    assert preview['execution_evidence']['implementation'] == 'COMPOSED_SANDBOX_CHAIN'
    assert preview['error']
    stages = preview['stage_breakdown']
    assert [stage['execution_status'] for stage in stages] == ['EXECUTED', 'FAILED', 'SKIPPED']
    assert stages[0]['inputs'] == {'quantity': 3, 'mode': mode}
    assert stages[1]['inputs'] == {'quantity': 3, 'mode': mode, 'named_output': 4}
    assert stages[2]['inputs'] == {}
    assert [receipt['source_ball_id'] for receipt in preview['execution_evidence']['source_skill_receipts']] == list(scripts)[:2]
    assert composer.get_history()['executions'][0] == preview


def test_legacy_dynamic_history_and_replay_expose_only_outer_result(composer):
    result = composer.compose_and_verify_pipeline(
        source_skill_ball_ids=['BALL_DATA_BULK_DISCOUNT_MATRIX', 'BALL_DATA_SHIPPING_RULE_DOC'],
        target_slot_id='SLOT_TEST',
    )
    record, = composer._composed_pipelines
    record.pop('receipt_version')
    record['evidence_provenance']['source_code_executed'] = True
    record['final_output']['aggregated_metric'] = 50
    script = '''
def execute_skill(payload):
    val = payload["quantity"] * 5
    return {"status": "ok", "pipeline_mode": "DYNAMIC_CHAIN", "result": val,
            "stage_breakdown": [{"execution_status": "EXECUTED", "outputs": {"result": val}}],
            "final_output": {"aggregated_metric": val, "executed_skill_count": 1}}
'''
    path = composer.sandbox_dir / record['script_filename']
    path.write_text(script, encoding='utf-8')
    record['source_hash'] = sha256(path.read_bytes()).hexdigest()
    historical, = composer.get_history()['composed_pipelines']
    assert historical['receipt_status'] == 'LEGACY_UNVERIFIED'
    assert historical['evidence_provenance']['source_code_executed'] is None
    assert historical['final_output'].get('aggregated_metric') is None
    replay = composer.execute_pipeline(
        pipeline_id=result['pipeline_id'], sandbox_preview=True, payload={'quantity': 4},
    )
    assert replay['pipeline_id'] == result['pipeline_id']
    assert replay['status'] == 'SANDBOX_ONLY'
    assert replay['receipt_status'] == 'LEGACY_UNVERIFIED'
    assert replay['execution_evidence']['process_passed'] is True
    assert replay['execution_evidence']['source_skill_receipts'] == []
    assert replay['execution_evidence']['source_code_executed'] is None
    assert replay['stage_breakdown'][0]['execution_status'] == 'LEGACY_UNVERIFIED'
    assert replay['stage_breakdown'][0]['outputs']['result'] == 20
    assert replay['final_output']['aggregated_metric'] is None
    assert replay['raw_output']['result'] is None
    assert composer.get_history()['executions'][0] == replay
    path.write_text(script + '\n', encoding='utf-8')
    with pytest.raises(ValueError, match='source changed'):
        composer.execute_pipeline(pipeline_id=result['pipeline_id'], sandbox_preview=True)


def test_preview_requires_expected_receipts_but_allows_reference_only(composer, monkeypatch):
    references = ['BALL_DATA_BULK_DISCOUNT_MATRIX', 'BALL_DATA_SHIPPING_RULE_DOC']
    ref_only = composer.compose_and_verify_pipeline(source_skill_ball_ids=references, target_slot_id='SLOT_TEST')
    path = composer.sandbox_dir / 'skill_current_receipt.py'
    path.write_text('def execute_skill(payload):\n    return {"result": 5}\n', encoding='utf-8')
    composer._state.particles.register_ball(CapabilityBall(
        ball_id='B_CURRENT_RECEIPT', ball_type='SKILL', title='current receipt', content='',
        executable_code_path=path.name,
    ))
    with_hook = composer.compose_and_verify_pipeline(
        source_skill_ball_ids=[references[0], 'B_CURRENT_RECEIPT'], target_slot_id='SLOT_TEST',
    )
    monkeypatch.setattr('swarm.skill_pipeline_composer.run_skill_in_isolated_subprocess', lambda **kwargs: [
        {'ok': True, 'output': {'status': 'ok', 'source_skill_receipts': []}},
    ])
    missing = composer.execute_pipeline(pipeline_id=with_hook['pipeline_id'], sandbox_preview=True)
    assert missing['status'] == 'SANDBOX_FAILED'
    assert missing['error'] == 'Missing expected source skill receipts'
    references_result = composer.execute_pipeline(pipeline_id=ref_only['pipeline_id'], sandbox_preview=True)
    assert references_result['status'] == 'SANDBOX_ONLY'
    assert references_result['execution_evidence']['source_skill_receipts'] == []


def test_preset_hook_failure_is_not_reported_as_template_success(composer):
    path = composer.sandbox_dir / 'skill_preset_hook.py'
    path.write_text(
        'def execute_skill(payload):\n'
        '    if payload.get("reject"):\n'
        '        return {"status": "rejected"}\n'
        '    return {"result": 20}\n',
        encoding='utf-8',
    )
    composer._state.particles.register_ball(CapabilityBall(
        ball_id='B_PRESET_HOOK', ball_type='SKILL', title='preset hook', content='',
        executable_code_path=path.name,
    ))
    arguments = {
        'preset_id': 'pipe_end_to_end_order_profit',
        'source_skill_ball_ids': ['B_PRESET_HOOK', 'BALL_DATA_SHIPPING_RULE_DOC'],
        'target_slot_id': 'SLOT_TEST',
    }
    with pytest.raises(RuntimeError, match='B_PRESET_HOOK: rejected'):
        composer.compose_and_verify_pipeline(**arguments, test_payload={'reject': True})
    assert composer.get_history()['composed_count'] == 0
    result = composer.compose_and_verify_pipeline(**arguments)
    preview = composer.execute_pipeline(
        pipeline_id=result['pipeline_id'], sandbox_preview=True, payload={'reject': True},
    )
    assert preview['status'] == 'SANDBOX_FAILED'
    assert preview['execution_evidence']['implementation'] == 'PRESET_TEMPLATE'
    assert preview['final_output'] == {}
    receipt, = preview['execution_evidence']['source_skill_receipts']
    assert receipt['execution_status'] == 'FAILED'
    assert receipt['inputs'] == {'reject': True}
