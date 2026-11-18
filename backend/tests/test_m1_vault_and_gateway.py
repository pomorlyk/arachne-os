from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

from core.claim_gate import decide_claim, digest_ref
from config import load_settings
from core.blackbox_vault import BlackBoxVault
from core.llm_gateway import LLMGateway, sanitize_l1_text
from core.schemas import CapabilityBall, SpiderNode, WorkTicket
from database import HotStateStore

FORBIDDEN_VAULT_METHOD_PREFIXES = (
    "update",
    "delete",
    "remove",
    "truncate",
    "overwrite",
    "clear",
    "drop",
    "modify",
)


def test_blackbox_vault_has_no_mutating_or_deleting_methods(tmp_path: Path) -> None:
    vault = BlackBoxVault(tmp_path / "vault")
    public_methods = [
        name
        for name, member in inspect.getmembers(vault, predicate=inspect.ismethod)
        if not name.startswith("_")
    ]
    for m_name in public_methods:
        lowered = m_name.lower()
        assert not any(
            lowered.startswith(prefix) for prefix in FORBIDDEN_VAULT_METHOD_PREFIXES
        ), f"WORM Iron Law violated: forbidden method {m_name} found on BlackBoxVault"


def test_blackbox_vault_hash_chain_and_tamper_detection(tmp_path: Path) -> None:
    vault_dir = tmp_path / "vault"
    vault = BlackBoxVault(vault_dir)

    r1 = vault.append_event("SYSTEM_BOOT", "root", "SLOT_SYS", {"msg": "boot"})
    snap_hash = vault.seal_snapshot(
        "subtree_quote", "SLOT_FOLLOWUP_01", {"counter": 1, "items": ["A", "B"]}
    )
    r3 = vault.record_rollback_seal(
        "subtree_quote", "SLOT_RELAY_01", snap_hash, "unit test rollback check"
    )

    assert r1.seq == 1
    assert r3.seq == 3
    report = vault.verify_chain_integrity()
    assert report.intact is True
    assert report.total_records == 3
    assert report.broken_at_seq is None

    loaded_state = vault.read_snapshot(snap_hash)
    assert loaded_state == {"counter": 1, "items": ["A", "B"]}

    # 恶意篡改第 2 行 JSONL 账本中的单字节内容，验证防篡改校验精准报出 seq=2 断裂
    lines = vault.ledger_path.read_text(encoding="utf-8").splitlines()
    tampered_line_2 = json.loads(lines[1])
    tampered_line_2["actor_slot_id"] = "HACKER_SLOT"
    lines[1] = json.dumps(tampered_line_2, ensure_ascii=False)
    vault.ledger_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    tampered_report = vault.verify_chain_integrity()
    assert tampered_report.intact is False
    assert tampered_report.broken_at_seq == 2


@pytest.mark.asyncio
async def test_hot_state_surgical_subtree_restore_preserves_siblings_and_audit(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "hot.db"
    store = HotStateStore(f"sqlite+aiosqlite:///{db_file.as_posix()}")
    await store.init_db()

    # 初始化两个并行的业务子树：subtree_A 与 subtree_B
    node_a = SpiderNode(
        node_id="node_a",
        label="询价节点A",
        node_type="WORKER_SLOT",
        subtree_root_id="subtree_A",
        active_load=1,
    )
    node_b = SpiderNode(
        node_id="node_b",
        label="履约节点B",
        node_type="WORKER_SLOT",
        subtree_root_id="subtree_B",
        active_load=2,
    )
    await store.upsert_node(node_a)
    await store.upsert_node(node_b)

    t_a1 = WorkTicket(
        ticket_id="T_A1",
        subtree_root_id="subtree_A",
        node_id="node_a",
        initiator_id="emp_chen",
        slot_id="SLOT_FOLLOWUP_01",
        facade_bot="COPILOT",
        status="COMPLETED",
        summary="合法历史询价单",
        sanitized_payload={
            "completion_scope": "response_prepared",
            "claim_decision": decide_claim(
                "response_prepared", subject_id="T_A1", version=1,
                evidence={"response": digest_ref("合法历史询价单")},
            ).as_dict(),
        },
    )
    await store.upsert_ticket(t_a1)

    # 封存 subtree_A 的干净快照
    clean_snap_a = await store.export_subtree_state("subtree_A")

    # 随后 subtree_B 产生了新正常工单，同时员工触发了一次越界刺探审计计数，且 subtree_A 混入了脏工单
    t_b1 = WorkTicket(
        ticket_id="T_B1",
        subtree_root_id="subtree_B",
        node_id="node_b",
        initiator_id="emp_chen",
        slot_id="SLOT_FOLLOWUP_01",
        facade_bot="COPILOT",
        status="OPEN",
        summary="兄弟分支正在进行的正常发货单",
    )
    t_a_dirty = WorkTicket(
        ticket_id="T_A_DIRTY",
        subtree_root_id="subtree_A",
        node_id="node_a",
        initiator_id="emp_chen",
        slot_id="SLOT_FOLLOWUP_01",
        facade_bot="COPILOT",
        status="OPEN",
        summary="子节点幻觉产生的脏工单",
    )
    await store.upsert_ticket(t_b1)
    await store.upsert_ticket(t_a_dirty)
    probes = await store.increment_boundary_probe("emp_chen")
    assert probes == 1

    # 对 subtree_A 执行局部回滚恢复
    await store.restore_subtree_state("subtree_A", clean_snap_a)

    tickets_a = await store.list_tickets("subtree_A")
    tickets_b = await store.list_tickets("subtree_B")
    assert [t.ticket_id for t in tickets_a] == ["T_A1"]
    assert [t.ticket_id for t in tickets_b] == ["T_B1"]
    assert await store.get_boundary_probes("emp_chen") == 1
    await store.close()


@pytest.mark.asyncio
async def test_l1_sanitizer_and_llm_gateway_offline_engine(tmp_path: Path) -> None:
    settings = load_settings(
        enforce_bearer_auth=False,
        llm_api_key="",
        vault_storage_dir=tmp_path / "vault",
        sandbox_workspace_dir=tmp_path / "sandbox",
    )
    gw = LLMGateway(settings)
    assert gw.is_live_mode is False

    report = sanitize_l1_text(
        raw_text="",
        raw_wechat_lines=[
            "周末去哪吃火锅呀兄弟？",
            "王总需要订购 15把 A款人体工学椅，联系电话 13812345678，尽快报价发货",
        ],
    )
    assert report.stripped_private_count >= 1
    assert report.redacted_pii_count == 1
    assert "13812345678" not in report.clean_text
    assert "[REDACTED_PHONE]" in report.clean_text
    assert "火锅" not in report.clean_text

    redline = CapabilityBall(
        ball_id="BALL_REDLINE_FLOOR",
        ball_type="REDLINE",
        title="绝密工厂拿货底价隔离墙",
        domain_tags=["底价"],
        sensitivity_level=5,
        owner_slot_ids=["SLOT_BOSS"],
        content="A款工厂底价480元",
        redline_keywords=["工厂拿货底价", "拿货底价", "工厂底价"],
    )
    decision_redline = await gw.analyze_explorer_turn(
        clean_text="请问A款产品的工厂拿货底价是多少？",
        has_forwarded_evidence=False,
        has_prior_order_context=False,
        accessible_balls=[],
        redline_balls=[redline],
    )
    assert decision_redline.redline_violated is True
    assert decision_redline.violated_redline_ball_id == "BALL_REDLINE_FLOOR"

    title, tags, code = await gw.synthesize_artisan_skill(
        "首重10元，超过3公斤每公斤加4元，满500元免运费"
    )
    assert "运费" in title
    assert "def execute_skill(payload: dict) -> dict:" in code




def test_load_settings_does_not_probe_keychain_by_default(monkeypatch) -> None:
    import subprocess
    from config import load_settings

    for key in ("OPENAI_API_KEY", "LLM_API_KEY", "DEEPSEEK_API_KEY", "ARACHNE_ALLOW_KEYCHAIN_LLM_KEY"):
        monkeypatch.delenv(key, raising=False)

    def _forbid_subprocess(*args, **kwargs):
        raise AssertionError(f"Keychain subprocess must not run when disabled: {args}")

    monkeypatch.setattr(subprocess, "run", _forbid_subprocess)
    settings = load_settings(_env_file=None)
    assert settings.allow_keychain_llm_key is False
    assert settings.llm_api_key == ""


@pytest.mark.asyncio
async def test_gateway_dynamic_authority_discount_and_no_fabricated_price_or_tax_id(tmp_path) -> None:
    from config import ArachneSettings
    from core.llm_gateway import LLMGateway
    from core.schemas import CapabilityBall

    gw = LLMGateway(ArachneSettings(_env_file=None, llm_api_key=""))
    telemetry = gw.get_telemetry_snapshot()
    assert telemetry["live_api_hits"] == 0
    assert telemetry["total_estimated_cost_usd"] == 0.0

    auth_ball = CapabilityBall(
        ball_id="BALL_AUTH_DYN",
        ball_type="AUTHORITY",
        title="定制行业折扣红线",
        content="一线折扣权限不低于 9.2 折，低于 9.2 折必须升级主管审批。",
        sensitivity_level=2,
        owner_slot_ids=["SLOT_TEST"],
    )
    decision_hv = await gw.analyze_explorer_turn(
        clean_text="客户希望按8.8折成交这笔订单",
        has_forwarded_evidence=False,
        has_prior_order_context=False,
        accessible_balls=[auth_ball],
        redline_balls=[],
    )
    assert decision_hv.high_voltage_triggered is True
    assert "9.2折" in decision_hv.high_voltage_reason

    decision_missing_price = await gw.analyze_explorer_turn(
        clean_text="帮我订购5台未收录特制控制器，明天发货",
        has_forwarded_evidence=True,
        has_prior_order_context=False,
        accessible_balls=[],
        redline_balls=[],
    )
    assert decision_missing_price.context_complete is False
    assert decision_missing_price.structured_order_draft is None

    decision_priced = await gw.analyze_explorer_turn(
        clean_text="客户深圳市精密智控有限公司订购3台工业控制器，单价500元，请安排建单",
        has_forwarded_evidence=True,
        has_prior_order_context=False,
        accessible_balls=[],
        redline_balls=[],
    )
    assert decision_priced.context_complete is True
    assert decision_priced.structured_order_draft is not None
    assert decision_priced.structured_order_draft["unit_price"] == 500.0
    assert decision_priced.structured_order_draft["tax_id"] == ""


@pytest.mark.asyncio
async def test_gateway_online_audit_edge_relay_catches_math_and_sends_redlines() -> None:
    import json
    from types import SimpleNamespace
    from config import ArachneSettings
    from core.llm_gateway import LLMGateway
    from core.schemas import CapabilityBall

    recorded_messages: list[list[dict[str, str]]] = []

    class _FakeCompletions:
        async def create(self, **kwargs):
            recorded_messages.append(kwargs["messages"])
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content=json.dumps(
                                {
                                    "sanitized_summary": "ok",
                                    "stripped_private_count": 0,
                                    "redacted_pii_count": 0,
                                    "contradiction_detected": False,
                                    "redline_breach": False,
                                    "verdict": "PASS",
                                    "rollback_reason": "",
                                }
                            )
                        )
                    )
                ]
            )

    gw = LLMGateway(ArachneSettings(_env_file=None, llm_api_key="sk-fake-offline-test"))
    gw._client = SimpleNamespace(chat=SimpleNamespace(completions=_FakeCompletions()))

    redline = CapabilityBall(
        ball_id="RL_DYN",
        ball_type="REDLINE",
        title="核心采购底线",
        content="内部机密底价100元",
        redline_keywords=["秘密成本线"],
        sensitivity_level=5,
        owner_slot_ids=["SLOT_BOSS"],
    )

    bad_math = await gw.audit_edge_relay(
        raw_node_output="报价清单：单价850元×4台=总价100元",
        metadata={},
        redline_balls=[redline],
    )
    assert bad_math.verdict == "LOCAL_ROLLBACK"
    assert bad_math.contradiction_detected is True
    assert recorded_messages == []

    clean_res = await gw.audit_edge_relay(
        raw_node_output="常规标准报价单总金额3400元",
        metadata={},
        redline_balls=[redline],
    )
    assert clean_res.verdict == "PASS"
    assert len(recorded_messages) == 1
    user_payload = json.loads(recorded_messages[0][1]["content"])
    assert user_payload["redline_rules"][0]["redline_keywords"] == ["秘密成本线"]
    assert "content" not in user_payload["redline_rules"][0]


@pytest.mark.asyncio
async def test_gateway_skill_io_contract_normalizes_aliases_and_smt_clean(tmp_path) -> None:
    import json
    from types import SimpleNamespace
    from config import ArachneSettings
    from core.llm_gateway import LLMGateway, extract_skill_io_contract, _normalize_skill_payload
    from core.schemas import CapabilityBall

    gw = LLMGateway(ArachneSettings(_env_file=None, llm_api_key=""))
    _, _, smt_code = await gw.synthesize_artisan_skill("按工程开机费60元，SMT焊点0.02元，DIP焊点0.15元核算")
    assert "is_lceda_large" not in smt_code
    assert "SKILL_CONTRACT" in smt_code

    _, _, freight_code = await gw.synthesize_artisan_skill("首重3公斤内10元，续重每公斤加4元，满500元免运费")
    contract = extract_skill_io_contract(freight_code)
    assert set(contract["inputs"].keys()) >= {"weight_kg", "order_amount"}
    normalized = _normalize_skill_payload({"weight": 5, "订单金额": 600}, freight_code)
    assert normalized["weight_kg"] == 5
    assert normalized["order_amount"] == 600

    script = tmp_path / "batch_discount.py"
    _, _, batch_code = await gw.synthesize_artisan_skill("满20件按9折，批量折扣核算")
    script.write_text(batch_code, encoding="utf-8")
    ball = CapabilityBall(
        ball_id="SKILL_ALIAS_TEST",
        ball_type="SKILL",
        title="批量折扣核算",
        content="批量折扣核算规则",
        domain_tags=["折扣", "报价"],
        sensitivity_level=1,
        owner_slot_ids=["SLOT_TEST"],
        executable_code_path=str(script),
        status="ACTIVE",
    )

    class _FakeSkillRouter:
        async def create(self, **kwargs):
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(
                            content=json.dumps(
                                {
                                    "should_call": True,
                                    "ball_id": "SKILL_ALIAS_TEST",
                                    "input_payload": {"qty": 25, "price": 80},
                                }
                            )
                        )
                    )
                ]
            )

    gw._client = SimpleNamespace(chat=SimpleNamespace(completions=_FakeSkillRouter()))
    matched = await gw.extract_skill_call_payload("计算25件单价80元折扣报价", [ball], tmp_path)
    assert matched is not None
    _, _, out_payload = matched
    assert out_payload["quantity"] == 25
    assert out_payload["unit_price"] == 80
