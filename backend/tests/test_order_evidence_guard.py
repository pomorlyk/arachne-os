from swarm.order_evidence import order_gaps

DRAFT = {'customer_name': '王总', 'product_name': 'A款椅子', 'quantity': 10, 'unit_price': 100, 'total_amount': 1000}

def test_multiline_order_allowed_when_consistent():
    assert not order_gaps('王总确认下单\nA款椅子10把\n单价100元，总价1000元', DRAFT, True)

def test_conflict_or_negated_price_requires_clarification():
    for text in ('王总 A款椅子10把，单价100元，总价900元', '王总 A款椅子10把，不是单价100元'):
        assert order_gaps(text, DRAFT, True)

def test_multiple_lines_and_truncation_rejected():
    for text in ('王总 A款椅子10把，B款椅子20把', '王总 A款椅子10把…'):
        assert order_gaps(text, DRAFT, True)

def test_unverified_source_rejected():
    assert order_gaps('王总 A款椅子10把', DRAFT, False)

import pytest
from core.schemas import ExplorerDecision
from tests.test_m3_spider_and_relay import _build_m3_fixture

@pytest.mark.asyncio
async def test_model_business_success_without_receipt_is_suspended(tmp_path, monkeypatch):
    spider, store, vault, pulse = await _build_m3_fixture(tmp_path)
    async def model(**kwargs):
        return ExplorerDecision(context_complete=True, reply_to_user='已经发货')
    monkeypatch.setattr(spider._llm, 'analyze_explorer_turn', model)
    try:
        result = await spider.process_inbound_turn('emp_chen', 'COPILOT', '请处理客户请求')
        assert result['ticket'].status == 'PENDING_CONTEXT'
        assert '执行回执' in result['ticket'].sanitized_payload['gaps']
        assert not spider._verified_orders_by_user
    finally:
        await pulse.drain_background_tasks()
        await store.close()

@pytest.mark.asyncio
async def test_response_completion_has_bound_claim(tmp_path, monkeypatch):
    spider, store, vault, pulse = await _build_m3_fixture(tmp_path)
    async def model(**kwargs):
        return ExplorerDecision(context_complete=True, reply_to_user='这是参考信息。')
    async def no_skill(**kwargs):
        return None
    monkeypatch.setattr(spider._llm, 'analyze_explorer_turn', model)
    monkeypatch.setattr(spider._llm, 'extract_skill_call_payload', no_skill)
    try:
        result = await spider.process_inbound_turn('emp_chen', 'COPILOT', '请提供参考信息')
        ticket = result['ticket']
        claim = ticket.sanitized_payload['claim_decision']
        assert ticket.status == 'COMPLETED'
        assert claim['kind'] == 'response_prepared' and claim['subject_id'] == ticket.ticket_id
    finally:
        await pulse.drain_background_tasks()
        await store.close()

@pytest.mark.asyncio
async def test_missing_order_dispatches_subject_bound_followup(tmp_path, monkeypatch):
    spider, store, vault, pulse = await _build_m3_fixture(tmp_path)
    called = {}
    async def schedule(**kwargs):
        called.update(kwargs)
        return {'followup_id': 'FUP_TEST'}
    monkeypatch.setattr('swarm.spider_network.schedule_evidence_followup', schedule)
    try:
        result = await spider.process_inbound_turn('emp_chen', 'COPILOT', '王总订单 ORD-ABC123 请立即发货')
        assert result['ticket'].status == 'PENDING_CONTEXT'
        assert called['parent'].ticket_id == result['ticket'].ticket_id
        assert called['subject_ref'] == 'ORD-ABC123'
        assert result['evidence_followup']['followup_id'] == 'FUP_TEST'
    finally:
        await pulse.drain_background_tasks()
        await store.close()

def test_exact_money_and_comma_and_invalid():
    assert order_gaps('王总 A款椅子3把 总价100元', {**DRAFT, 'quantity': 3, 'unit_price': 33.33, 'total_amount': 99.99}, True)
    assert order_gaps('王总 A款椅子10把 单价100元 总价999.99元', DRAFT, True)
    assert not order_gaps('王总 A款椅子10把 单价350元 总价3,500元', {**DRAFT, 'unit_price': 350, 'total_amount': 3500}, True)
    assert order_gaps('王总 A款椅子10把 单价100元 总价1,00元', DRAFT, True)
    assert order_gaps('王总 A款椅子5把\nA款椅子5把 单价100元 总价1000元', DRAFT, True)

@pytest.mark.asyncio
@pytest.mark.parametrize('reply', ['已经退款', '已执行', '已完成财务开票'])
async def test_business_claim_without_receipt_fails(tmp_path, monkeypatch, reply):
    spider, store, vault, pulse = await _build_m3_fixture(tmp_path)
    async def model(**kwargs):
        return ExplorerDecision(context_complete=True, reply_to_user=reply)
    monkeypatch.setattr(spider._llm, 'analyze_explorer_turn', model)
    try:
        result = await spider.process_inbound_turn('emp_chen', 'COPILOT', '请查询')
        assert result['ticket'].status == 'PENDING_CONTEXT'
    finally:
        await pulse.drain_background_tasks()
        await store.close()

def test_http_order_total_cannot_be_rounded(tmp_path, monkeypatch):
    from config import load_settings
    from fastapi.testclient import TestClient
    from main import create_app
    settings = load_settings(enforce_bearer_auth=False, llm_api_key='',
        sqlite_db_url=f'sqlite+aiosqlite:///{tmp_path}/http.db',
        vault_storage_dir=tmp_path / 'vault', sandbox_workspace_dir=tmp_path / 'sandbox')
    with TestClient(create_app(settings)) as client:
        rt = client.app.state.runtime
        async def model(**kwargs):
            return ExplorerDecision(context_complete=True, reply_to_user='已记录草稿',
                structured_order_draft={'customer_name':'王总', 'product_name':'A款椅子',
                    'quantity':3, 'unit_price':33.33, 'total_amount':99.99})
        monkeypatch.setattr(rt.llm_gateway, 'analyze_explorer_turn', model)
        result = client.post('/api/v1/chat/message', json={'sender_id':'emp_chen',
            'role_view':'employee', 'raw_wechat_forward':['王总 A款椅子3把 总价100元']})
        assert result.status_code == 200
        assert '核对' in result.json()['message']['content'] or '补充' in result.json()['message']['content']
        assert not rt.spider._verified_orders_by_user

@pytest.mark.asyncio
async def test_order_requires_persisted_exact_source_and_slot(tmp_path):
    spider, store, vault, pulse = await _build_m3_fixture(tmp_path)
    try:
        imported = await spider.process_inbound_turn('emp_chen', 'COPILOT', '', ['王总确认下单10把A款人体工学椅，收货地址上海张江高科'])
        draft = imported['ticket'].sanitized_payload['order_draft']
        text = f"{draft['customer_name']} 订单 {draft['order_id']}"
        assert spider.has_registered_order('emp_chen', draft)
        assert await spider._matching_verified_order('emp_chen', imported['ticket'].slot_id, text)
        assert not await spider._matching_verified_order('emp_chen', 'other_slot', text)
        assert not await spider._matching_verified_order('emp_chen', imported['ticket'].slot_id, f"{draft['customer_name']} 订单 ORD-OTHER")
        spider._verified_orders_by_user['emp_chen'][0]['quantity'] += 1
        assert not await spider._matching_verified_order('emp_chen', imported['ticket'].slot_id, text)
        spider._verified_orders_by_user['emp_chen'][0] = {k:v for k,v in draft.items() if k != 'source_ticket_id'}
        assert not await spider._matching_verified_order('emp_chen', imported['ticket'].slot_id, text)
    finally:
        await pulse.drain_background_tasks()
        await store.close()

@pytest.mark.asyncio
async def test_failed_ticket_write_does_not_register_order(tmp_path, monkeypatch):
    spider, store, vault, pulse = await _build_m3_fixture(tmp_path)
    async def fail(ticket):
        raise RuntimeError('store failed')
    monkeypatch.setattr(store, 'upsert_ticket', fail)
    try:
        with pytest.raises(RuntimeError, match='store failed'):
            await spider.process_inbound_turn('emp_chen', 'COPILOT', '', ['王总确认下单10把A款人体工学椅，收货地址上海张江高科'])
        assert not spider._verified_orders_by_user
    finally:
        await pulse.drain_background_tasks()
        await store.close()

@pytest.mark.asyncio
async def test_generated_data_remains_unmounted_candidate(tmp_path):
    from core.schemas import ExtractedBallCandidate
    spider, store, vault, pulse = await _build_m3_fixture(tmp_path)
    try:
        profile = spider._containers.get_profile('emp_chen')
        node = await spider._find_or_wake_slot_node(profile.slot_id)
        before = {b.ball_id for b in spider._particles.list_all_balls()}
        candidate = ExtractedBallCandidate(ball_type='DATA', title='模型提取', domain_tags=['测试'], sensitivity_level=1, content='未经复核的数据')
        await spider._run_background_swarm_evolution('emp_chen', profile.slot_id, node, [candidate], True)
        created = [b for b in spider._particles.list_all_balls() if b.ball_id not in before]
        assert len(created) == 1 and created[0].status == 'CANDIDATE'
        assert created[0].ball_id not in spider._containers.get_effective_ball_ids(profile.slot_id)
    finally:
        await pulse.drain_background_tasks()
        await store.close()

def test_price_source_rejects_model_invented_or_conflicting_catalog():
    from types import SimpleNamespace
    from swarm.order_evidence import price_evidence
    catalog = SimpleNamespace(ball_type='DATA', status='ACTIVE', ball_id='B1', version=3,
                              content='A款-旗舰人体工学椅：公开目录单价 ¥1,280/把')
    draft = {'product_name':'A款-旗舰人体工学椅', 'unit_price':1280}
    ref, gap = price_evidence('陌生公司采购3把A款人体工学椅', draft, [catalog])
    assert not gap and ref['ball_id'] == 'B1' and ref['version'] == 3
    assert price_evidence('陌生公司采购3把A款人体工学椅', {**draft, 'unit_price':999}, [catalog])[1]
    assert price_evidence('陌生公司采购3把A款人体工学椅', draft, [])[1]
    conflicting = SimpleNamespace(ball_type='DATA', status='ACTIVE', ball_id='B2', version=1,
                                  content='A款-旗舰人体工学椅：公开目录单价 ¥999/把')
    assert price_evidence('陌生公司采购3把A款人体工学椅', draft, [catalog, conflicting])[1]

@pytest.mark.asyncio
async def test_self_consistent_fabricated_price_and_tax_not_recorded(tmp_path, monkeypatch):
    spider, store, vault, pulse = await _build_m3_fixture(tmp_path)
    async def model(**kwargs):
        return ExplorerDecision(context_complete=True, reply_to_user='已记录草稿',
            structured_order_draft={'customer_name':'陌生公司', 'product_name':'A款-旗舰人体工学椅',
                'quantity':3, 'unit_price':999, 'total_amount':2997, 'tax_id':'999999999999999'})
    monkeypatch.setattr(spider._llm, 'analyze_explorer_turn', model)
    try:
        result = await spider.process_inbound_turn('emp_chen', 'COPILOT', '', ['陌生公司采购3把A款人体工学椅'])
        assert result['ticket'].status == 'PENDING_CONTEXT'
        assert not spider._verified_orders_by_user
    finally:
        await pulse.drain_background_tasks()
        await store.close()
