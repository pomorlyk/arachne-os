"""M39 Phase 3 Verification: WeCom AES / E-Invoice / ERP Adapters, DLQ Replay, 10-Plasmid Matrix & Store Abstraction."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
from pathlib import Path
import shutil
import subprocess
import time
import tokenize

from fastapi.testclient import TestClient
import httpx
import pytest

from config import load_settings
from connectors_pack import (
    aes256_decrypt_block,
    aes256_encrypt_block,
    encrypt_wecom_message,
)
from core.external_connectors import ConnectorBinding
from core.runtime_transactions import RuntimeWriterLease
from core.schemas import BlackBoxTaskCard, CapabilityBall, WorkTicket
from core.state_store_backend import (
    PostgresPartitionedStateStoreBackend,
    SQLiteStateStoreBackend,
    select_state_store_backend,
)
from main import create_app
from prokaryote import (
    CallerIdentity,
    MCP_SERVER_NAMES,
    list_all_plasmid_packs,
    list_builtin_plasmid_packs,
    list_enterprise_plasmid_packs,
    verify_plasmid_pack,
)
from surfaces.api_routes import create_arachne_runtime

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def _settings(tmp_path: Path, *, enforce_bearer_auth: bool = True, db_name: str = "m39.db"):
    return load_settings(
        _env_file=None,
        enforce_bearer_auth=enforce_bearer_auth,
        bootstrap_password="ProkaryoteM39#2026",
        connector_hmac_secret="m39-vendor-hmac-secret",
        connector_max_retries=1,
        vault_storage_dir=tmp_path / "vault",
        sandbox_workspace_dir=tmp_path / "sandbox",
        sqlite_db_url=f"sqlite+aiosqlite:///{tmp_path / db_name}",
        llm_api_key="",
    )


def _login_headers(client: TestClient, user_id: str) -> dict[str, str]:
    res = client.post(
        "/api/v1/auth/login",
        json={"username": user_id, "password": "ProkaryoteM39#2026"},
    )
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


def _sign_vendor(secret: str, raw_body: bytes, ts: str | None = None) -> tuple[str, str]:
    stamp = ts or str(int(time.time()))
    sig = hmac.new(secret.encode("utf-8"), f"{stamp}.".encode("utf-8") + raw_body, hashlib.sha256).hexdigest()
    return stamp, f"sha256={sig}"


def test_01_nist_aes256_and_wecom_aes_callback_roundtrip_and_tamper(tmp_path: Path) -> None:
    # 1. NIST FIPS-197 Appendix C.3 AES-256 vector + optional OpenSSL cross-check
    key = bytes.fromhex("000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f")
    pt = bytes.fromhex("00112233445566778899aabbccddeeff")
    expected_ct = bytes.fromhex("8ea2b7ca516745bfeafc49904b496089")
    assert aes256_encrypt_block(key, pt) == expected_ct
    assert aes256_decrypt_block(key, expected_ct) == pt
    if shutil.which("openssl"):
        iv = bytes(range(16))
        ossl = subprocess.check_output(
            ["openssl", "enc", "-aes-256-cbc", "-K", key.hex(), "-iv", iv.hex(), "-nopad"],
            input=pt * 2,
        )
        from connectors_pack import aes256_cbc_encrypt

        assert aes256_cbc_encrypt(key, iv, pt * 2) == ossl

    aes_key_43 = base64.b64encode(key).decode("ascii").rstrip("=")
    token = "wecom_m39_tok"
    corp_id = "ww_m39_enterprise"

    with TestClient(create_app(_settings(tmp_path, db_name="m39_wecom.db"))) as client:
        assert client.post("/api/v1/connectors/adapters/wecom_aes_callback/config", json={"credentials": {}}).status_code == 401
        emp_hdr = _login_headers(client, "emp_chen")
        boss_hdr = _login_headers(client, "boss_lin")

        assert client.post(
            "/api/v1/connectors/adapters/wecom_aes_callback/config",
            headers=emp_hdr,
            json={"credentials": {"token": token, "encoding_aes_key": aes_key_43, "corp_id": corp_id}},
        ).status_code == 403

        cfg = client.post(
            "/api/v1/connectors/adapters/wecom_aes_callback/config",
            headers=boss_hdr,
            json={"credentials": {"token": token, "encoding_aes_key": aes_key_43, "corp_id": corp_id}},
        )
        assert cfg.status_code == 200
        assert aes_key_43 not in cfg.text and token not in cfg.text

        # GET URL handshake (echostr)
        env = encrypt_wecom_message(
            "wecom_echo_verify_2026",
            token=token,
            encoding_aes_key=aes_key_43,
            corp_id=corp_id,
            timestamp="1700000100",
            nonce="nonce_01",
        )
        ok_get = client.get(
            "/api/v1/connectors/adapters/wecom/callback",
            params={"msg_signature": env["msg_signature"], "timestamp": env["timestamp"], "nonce": env["nonce"], "echostr": env["encrypt"]},
        )
        assert ok_get.status_code == 200 and ok_get.text == "wecom_echo_verify_2026"
        assert client.get("/api/v1/connectors/adapters/wecom/callback", params={"timestamp": "1", "nonce": "2", "echostr": env["encrypt"]}).status_code == 401
        assert client.get(
            "/api/v1/connectors/adapters/wecom/callback",
            params={"msg_signature": "bad" * 13, "timestamp": env["timestamp"], "nonce": env["nonce"], "echostr": env["encrypt"]},
        ).status_code == 403

        wrong_corp_env = encrypt_wecom_message(
            "echo", token=token, encoding_aes_key=aes_key_43, corp_id="ww_wrong", timestamp="1700000101", nonce="n2"
        )
        assert client.get(
            "/api/v1/connectors/adapters/wecom/callback",
            params={"msg_signature": wrong_corp_env["msg_signature"], "timestamp": "1700000101", "nonce": "n2", "echostr": wrong_corp_env["encrypt"]},
        ).status_code == 403

        # XXE rejected at envelope stage
        assert client.post(
            "/api/v1/connectors/adapters/wecom_aes_callback/callback",
            params={"msg_signature": "abc", "timestamp": "1", "nonce": "2"},
            content=b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><xml><Encrypt>x</Encrypt></xml>',
        ).status_code == 403

        # Real card approval via encrypted WeCom XML callback
        chat = client.post(
            "/api/v1/chat/message",
            headers=emp_hdr,
            json={"facade_bot": "COPILOT", "chat_type": "SINGLE", "content": "紧急客户订单12000元要求按4折特批成交，请审批。"},
        )
        assert chat.status_code == 200
        card = chat.json()["spawned_card"]
        assert card is not None
        req_amt = card["minimized_payload"]["requested_amount"]
        inner_xml = (
            f"<xml><card_id>{card['card_id']}</card_id><ticket_id>{card['ticket_id']}</ticket_id>"
            f"<decision>APPROVE</decision><approved_amount>{req_amt}</approved_amount>"
            f"<comment>企微加密审批通过</comment><idempotency_key>WECOM_CB_1</idempotency_key></xml>"
        )
        post_env = encrypt_wecom_message(
            inner_xml, token=token, encoding_aes_key=aes_key_43, corp_id=corp_id, timestamp="1700000200", nonce="nc2"
        )
        post_xml = f"<xml><Encrypt>{post_env['encrypt']}</Encrypt></xml>".encode("utf-8")
        cb_res = client.post(
            "/api/v1/connectors/adapters/wecom_aes_callback/callback",
            params={"msg_signature": post_env["msg_signature"], "timestamp": "1700000200", "nonce": "nc2"},
            content=post_xml,
        )
        assert cb_res.status_code == 200, cb_res.text
        assert cb_res.json()["accepted"] is True
        assert cb_res.json()["card"]["status"] == "APPROVED"


def test_02_einvoice_and_erp_adapters_strict_validation_and_card_completion(tmp_path: Path) -> None:
    secret = "m39-vendor-hmac-secret"
    with TestClient(create_app(_settings(tmp_path, db_name="m39_adapters.db"))) as client:
        emp_hdr = _login_headers(client, "emp_chen")
        ldr_hdr = _login_headers(client, "leader_li")
        chat = client.post(
            "/api/v1/chat/message",
            headers=emp_hdr,
            json={"facade_bot": "COPILOT", "chat_type": "SINGLE", "content": "项目订单10000元申请按4折特批成交，请走审批开票。"},
        )
        assert chat.status_code == 200
        ldr_card = chat.json()["spawned_card"]
        assert ldr_card is not None

        sub_ldr = client.post(
            "/api/v1/human-tool/submit",
            headers=ldr_hdr,
            json={
                "card_id": ldr_card["card_id"],
                "actor_user_id": "leader_li",
                "submitted_output": {
                    "decision": "APPROVE",
                    "approved_amount": ldr_card["minimized_payload"]["requested_amount"],
                    "comment": "特批通过流转财税开票",
                },
            },
        )
        assert sub_ldr.status_code == 200, sub_ldr.text
        fin_card = sub_ldr.json()["next_card"]
        assert fin_card is not None and fin_card["card_kind"] == "FINANCE_INVOICE"
        exact_amt = str(fin_card["minimized_payload"]["amount"])

        # Missing & bad signature -> 401 / 403
        assert client.post("/api/v1/connectors/adapters/einvoice_nuonuo_baiwang/callback", json={}).status_code == 401
        assert client.post(
            "/api/v1/connectors/adapters/einvoice_nuonuo_baiwang/callback",
            content=b"{}",
            headers={"X-Vendor-Timestamp": str(int(time.time())), "X-Vendor-Signature": "sha256=" + "0" * 64},
        ).status_code == 403

        # Bad 12-digit invoice_number -> 422
        bad_inv_body = json.dumps({
            "card_id": fin_card["card_id"],
            "ticket_id": fin_card["ticket_id"],
            "invoiceNo": "123456789012",
            "taxIncludedAmount": exact_amt,
            "pdfUrl": "https://tax.invalid/bad.pdf",
        }).encode("utf-8")
        ts_bad, sig_bad = _sign_vendor(secret, bad_inv_body)
        res_bad = client.post(
            "/api/v1/connectors/adapters/einvoice_nuonuo_baiwang/callback",
            content=bad_inv_body,
            headers={"X-Vendor-Timestamp": ts_bad, "X-Vendor-Signature": sig_bad},
        )
        assert res_bad.status_code == 422

        # Amount mismatch against card amount -> 422 (OutputValidator rejects)
        wrong_amt_body = json.dumps({
            "card_id": fin_card["card_id"],
            "ticket_id": fin_card["ticket_id"],
            "invoiceNo": "24312000000199887766",
            "taxIncludedAmount": "1.00",
            "pdfUrl": "https://tax.invalid/wrong.pdf",
        }).encode("utf-8")
        ts_wa, sig_wa = _sign_vendor(secret, wrong_amt_body)
        assert client.post(
            "/api/v1/connectors/adapters/einvoice_nuonuo_baiwang/callback",
            content=wrong_amt_body,
            headers={"X-Vendor-Timestamp": ts_wa, "X-Vendor-Signature": sig_wa},
        ).status_code == 422

        # Valid 20-digit Nuonuo callback -> 200 COMPLETED + idempotent replay + conflict 409
        ok_inv_body = json.dumps({
            "idempotency_key": "NUONUO_IDEMP_01",
            "card_id": fin_card["card_id"],
            "ticket_id": fin_card["ticket_id"],
            "invoiceNo": "24312000000199887766",
            "taxIncludedAmount": exact_amt,
            "pdfUrl": "https://tax.invalid/inv_24312000000199887766.pdf",
        }).encode("utf-8")
        ts_ok, sig_ok = _sign_vendor(secret, ok_inv_body)
        ok_res = client.post(
            "/api/v1/connectors/adapters/einvoice_nuonuo_baiwang/callback",
            content=ok_inv_body,
            headers={"X-Vendor-Timestamp": ts_ok, "X-Vendor-Signature": sig_ok},
        )
        assert ok_res.status_code == 200, ok_res.text
        assert ok_res.json()["accepted"] is True
        assert ok_res.json()["card"]["status"] == "COMPLETED"
        assert ok_res.json()["ticket"]["status"] == "COMPLETED"

        replay_res = client.post(
            "/api/v1/connectors/adapters/einvoice_nuonuo_baiwang/callback",
            content=ok_inv_body,
            headers={"X-Vendor-Timestamp": ts_ok, "X-Vendor-Signature": sig_ok},
        )
        assert replay_res.status_code == 200 and replay_res.json()["idempotent_replay"] is True

        conflict_body = json.dumps({
            "idempotency_key": "NUONUO_IDEMP_01",
            "card_id": fin_card["card_id"],
            "ticket_id": fin_card["ticket_id"],
            "invoiceNo": "24312000000199887799",
            "taxIncludedAmount": exact_amt,
            "pdfUrl": "https://tax.invalid/inv_diff.pdf",
        }).encode("utf-8")
        ts_cf, sig_cf = _sign_vendor(secret, conflict_body)
        assert client.post(
            "/api/v1/connectors/adapters/einvoice_nuonuo_baiwang/callback",
            content=conflict_body,
            headers={"X-Vendor-Timestamp": ts_cf, "X-Vendor-Signature": sig_cf},
        ).status_code == 409

        # Kingdee + WDT ERP lock & ship callbacks
        kd_body = json.dumps({
            "BillNo": "KD_BILL_2026_01",
            "LockStatus": "STOCK_LOCKED",
            "LockedQty": 12,
            "WarehouseCode": "WH_SH_01",
        }).encode("utf-8")
        ts_kd, sig_kd = _sign_vendor(secret, kd_body)
        kd_res = client.post(
            "/api/v1/connectors/adapters/erp_kingdee_wdt/callback",
            content=kd_body,
            headers={"X-Vendor-Timestamp": ts_kd, "X-Vendor-Signature": sig_kd},
        )
        assert kd_res.status_code == 200 and kd_res.json()["erp_status"] == "LOCKED"


def test_03_dlq_persistence_sanitized_replay_and_external_mcp_tools(tmp_path: Path) -> None:
    cfg = _settings(tmp_path, db_name="m39_dlq.db")
    secret = "m39-vendor-hmac-secret"

    with TestClient(create_app(cfg)) as client:
        rt = client.app.state.runtime
        emp_hdr = _login_headers(client, "emp_chen")
        boss_hdr = _login_headers(client, "boss_lin")
        fin_slot = next(s.slot_id for s in rt.containers.list_slots() if "FINANCE" in s.slot_id or s.occupant_type == "BLACKBOX_HUMAN")

        client.post(
            "/api/v1/connectors/bindings",
            headers=boss_hdr,
            json={
                "slot_id": fin_slot,
                "connector_type": "TAX_INVOICE",
                "endpoint_url": "https://tax.vendor.invalid/push?key=SECRET_DLQ_TOKEN_7788",
                "hmac_secret_override": "slot-secret-dlq-only",
                "enabled": True,
            },
        )
        rt.connectors.set_http_transport(
            httpx.MockTransport(lambda req: (_ for _ in ()).throw(httpx.ConnectError(f"down {req.url}")))
        )
        card = BlackBoxTaskCard(
            card_id="CARD_DLQ_M39_1",
            ticket_id="TKT_DLQ_M39_1",
            contract_id="CONTRACT_FINANCE_TAX_DISK",
            target_slot_id=fin_slot,
            card_kind="FINANCE_INVOICE",
            minimized_payload={"ticket_id": "TKT_DLQ_M39_1", "amount": 500},
        )
        receipt = client.portal.call(rt.connectors.dispatch_card_for_slot, card)
        assert receipt["dispatched"] is False

        dlq_res = client.get("/api/v1/connectors/dlq", headers=boss_hdr)
        assert dlq_res.status_code == 200
        dlq_items = dlq_res.json()["dead_letters"]
        assert len(dlq_items) == 1
        assert dlq_items[0]["card_id"] == "CARD_DLQ_M39_1"
        assert dlq_items[0]["status"] == "DEAD_LETTER"
        assert "SECRET_DLQ_TOKEN_7788" not in dlq_res.text
        assert "slot-secret-dlq-only" not in dlq_res.text

        # Employee cannot access DLQ or replay
        assert client.get("/api/v1/connectors/dlq", headers=emp_hdr).status_code == 403
        assert client.post("/api/v1/connectors/dispatches/CARD_DLQ_M39_1/replay", headers=emp_hdr).status_code == 403

        client.portal.call(rt.sync_persistence)

    # Reboot fresh app and verify DLQ survived in SQLite and replay succeeds once endpoint recovers
    with TestClient(create_app(cfg)) as client2:
        rt2 = client2.app.state.runtime
        boss_hdr2 = _login_headers(client2, "boss_lin")
        dlq_after = client2.get("/api/v1/connectors/dlq", headers=boss_hdr2)
        assert dlq_after.status_code == 200
        assert dlq_after.json()["count"] == 1
        assert "SECRET_DLQ_TOKEN_7788" not in dlq_after.text

        rt2.connectors.set_http_transport(httpx.MockTransport(lambda req: httpx.Response(200, json={"accepted": True})))
        rep_res = client2.post("/api/v1/connectors/dispatches/CARD_DLQ_M39_1/replay", headers=boss_hdr2)
        assert rep_res.status_code == 200, rep_res.text
        assert rep_res.json()["replayed"] is True
        assert rep_res.json()["dlq_status"] == "REPLAYED"
        assert rep_res.json()["replayed_count"] == 1

        # Replaying already-replayed item fails cleanly (422)
        assert client2.post("/api/v1/connectors/dispatches/CARD_DLQ_M39_1/replay", headers=boss_hdr2).status_code == 422

        # Verify WORM event without URL token leakage
        worm = rt2.vault.read_records(event_kind="EXTERNAL_CONNECTOR_DLQ_REPLAYED")
        assert len(worm) >= 1 and "SECRET_DLQ_TOKEN_7788" not in json.dumps([r.model_dump() for r in worm])

        # Verify 7-MCP invariant & new external-connector-mcp tools
        catalog = rt2.prokaryote_mcp.list_catalog()
        assert tuple(catalog.keys()) == MCP_SERVER_NAMES and len(catalog) == 7
        assert {"verify_inbound_callback", "replay_dlq"} <= set(catalog["external-connector-mcp"])

        boss_caller = CallerIdentity("boss_lin", "SLOT_BOSS", "boss")
        emp_caller = CallerIdentity("emp_chen", rt2.containers.get_profile("emp_chen").slot_id, "employee")
        erp_raw = json.dumps({"trade_no": "WDT_991", "stock_status": "SHIPPED", "lock_qty": 5}).encode("utf-8")
        ts_e, sig_e = _sign_vendor(secret, erp_raw)
        mcp_ver = rt2.prokaryote_mcp.dispatch(
            "external-connector-mcp",
            "verify_inbound_callback",
            {
                "adapter_id": "erp_kingdee_wdt",
                "headers": {"X-Vendor-Timestamp": ts_e, "X-Vendor-Signature": sig_e},
                "raw_body": erp_raw.decode("utf-8"),
            },
            caller=emp_caller,
        )
        assert mcp_ver["verified"] is True and mcp_ver["parsed"]["erp_status"] == "SHIPPED"

        # 2nd DLQ entry for replay_dlq MCP RBAC check
        rt2.connectors.set_http_transport(httpx.MockTransport(lambda req: httpx.Response(503)))
        card2 = BlackBoxTaskCard(
            card_id="CARD_DLQ_MCP_2",
            ticket_id="TKT_DLQ_MCP_2",
            contract_id="CONTRACT_FINANCE_TAX_DISK",
            target_slot_id=fin_slot,
            card_kind="FINANCE_INVOICE",
            minimized_payload={"ticket_id": "TKT_DLQ_MCP_2", "amount": 200},
        )
        client2.portal.call(rt2.connectors.dispatch_card_for_slot, card2)
        with pytest.raises(PermissionError):
            rt2.prokaryote_mcp.dispatch("external-connector-mcp", "replay_dlq", {"dispatch_id": "CARD_DLQ_MCP_2"}, caller=emp_caller)
        mcp_rep = rt2.prokaryote_mcp.dispatch(
            "external-connector-mcp", "replay_dlq", {"dispatch_id": "CARD_DLQ_MCP_2"}, caller=boss_caller
        )
        assert mcp_rep["queued_for_replay"] is True


def test_04_full_ten_plasmid_matrix_and_enterprise_execution(tmp_path: Path) -> None:
    builtin = list_builtin_plasmid_packs()
    enterprise = list_enterprise_plasmid_packs()
    all_packs = list_all_plasmid_packs()
    assert len(builtin) == 5 and len(enterprise) == 5 and len(all_packs) == 10
    assert {p.plasmid_id for p in enterprise} == {
        "biz.einvoice-finance-reconcile",
        "biz.erp-wms-stock-lock",
        "biz.wecom-trinity-facade",
        "biz.compliance-redline-sentinel",
        "biz.pricing-bulk-rebate",
    }

    with TestClient(create_app(_settings(tmp_path, db_name="m39_plasmids.db"))) as client:
        rt = client.app.state.runtime
        for pack in all_packs:
            assert pack.skill_md_lines <= 150 and pack.untrusted_prompt is True
            assert verify_plasmid_pack(pack, rt.prokaryote_host_e11)["passed"] is True

        mgr_hdr = _login_headers(client, "mgr_zhang")
        emp_slot_id = rt.containers.get_profile("emp_chen").slot_id
        rt.particles.register_ball(
            CapabilityBall(
                ball_id="DATA_ERP_INV_M39",
                ball_type="DATA",
                title="WMS库存表",
                domain_tags=["erp"],
                owner_slot_ids=[emp_slot_id],
                content="sku,stock_tons\nVALVE-A1,20\n",
            )
        )

        # Default scope stays backward-compatible with M38 (5 builtin) + totals 10
        res_def = client.get("/api/v1/prokaryote/plasmids", headers=mgr_hdr)
        assert res_def.status_code == 200
        assert len(res_def.json()["plasmids"]) == 5
        assert len(res_def.json()["enterprise_plasmids"]) == 5
        assert res_def.json()["total_plasmids"] == 10

        res_all = client.get("/api/v1/prokaryote/plasmids?scope=all", headers=mgr_hdr)
        assert res_all.status_code == 200
        assert len(res_all.json()["plasmids"]) == 10
        assert all(p["verification"]["passed"] for p in res_all.json()["plasmids"])

        # Execute each of the 5 enterprise plasmids over HTTP API
        r1 = client.post(
            "/api/v1/prokaryote/plasmids/biz.einvoice-finance-reconcile/execute",
            headers=mgr_hdr,
            json={"payload": {"invoice_number": "24312000000188991234", "approved_amount": 113, "net_amount": 100, "tax_amount": 13, "billed_amount": 113}},
        )
        assert r1.status_code == 200 and r1.json()["result"]["result"]["reconciled"] is True

        r2 = client.post(
            "/api/v1/prokaryote/plasmids/biz.erp-wms-stock-lock/execute",
            headers=mgr_hdr,
            json={"payload": {"sku": "VALVE-A1", "requested_qty": 12, "safety_buffer": 3}, "slot_id": emp_slot_id},
        )
        assert r2.status_code == 200 and r2.json()["result"]["result"]["action"] == "LOCK_IMMEDIATE"

        r3 = client.post(
            "/api/v1/prokaryote/plasmids/biz.wecom-trinity-facade/execute",
            headers=mgr_hdr,
            json={"payload": {"text": "联系电话 13812345678 发起询价", "chat_type": "SINGLE", "sender_role": "employee"}},
        )
        assert r3.status_code == 200 and "138****5678" in r3.json()["result"]["result"]["sanitized_text"]

        r4 = client.post(
            "/api/v1/prokaryote/plasmids/biz.compliance-redline-sentinel/execute",
            headers=mgr_hdr,
            json={"payload": {"text": "客户要求签署无限责任违约担保", "legal_seal_no": "BAD"}},
        )
        assert r4.status_code == 200 and r4.json()["result"]["result"]["gate_action"] == "SUSPEND_FOR_LEGAL_SEAL"

        r5_pos = client.post(
            "/api/v1/prokaryote/plasmids/biz.pricing-bulk-rebate/execute",
            headers=mgr_hdr,
            json={"payload": {"qty": 20, "unit_price": 100, "tier_qty": 10, "rebate_rate": 0.05, "rebate_excluded": False}},
        )
        r5_neg = client.post(
            "/api/v1/prokaryote/plasmids/biz.pricing-bulk-rebate/execute",
            headers=mgr_hdr,
            json={"payload": {"qty": 20, "unit_price": 100, "tier_qty": 10, "rebate_rate": 0.05, "rebate_excluded": True}},
        )
        assert r5_pos.status_code == 200 and r5_pos.json()["result"]["result"]["net_amount"] == 1900.0
        assert r5_neg.status_code == 200 and r5_neg.json()["result"]["result"]["net_amount"] == 2000.0


def test_05_state_store_backend_strangler_telemetry_and_incremental_latency(tmp_path: Path) -> None:
    # 1. StateStoreBackend selector + Postgres multi-tenant partitioning SQL & RuntimeWriterLease bypass
    sq_backend = select_state_store_backend(f"sqlite+aiosqlite:///{tmp_path / 'local.db'}")
    pg_backend = select_state_store_backend("postgresql+asyncpg://user:pass@pg.local/arachne", workspace_id="tenant_42")
    assert isinstance(sq_backend, SQLiteStateStoreBackend) and sq_backend.requires_writer_lease is True
    assert isinstance(pg_backend, PostgresPartitionedStateStoreBackend)
    assert pg_backend.requires_writer_lease is False and pg_backend.supports_concurrent_writers is True
    assert "pg_advisory_xact_lock" in pg_backend.workspace_lock_sql()
    ddl = pg_backend.generate_partitioned_schema_sql()
    assert "PARTITION BY LIST (workspace_id)" in ddl and "connector_dead_letters" in ddl

    lease = RuntimeWriterLease("postgresql+asyncpg://user:pass@pg.local/arachne")
    lease.close()

    # 2. cell_kernel.py invariant (<= 500 physical lines, 0 semicolons)
    kernel_path = BACKEND_ROOT / "prokaryote" / "cell_kernel.py"
    assert len(kernel_path.read_text(encoding="utf-8").splitlines()) <= 500
    with kernel_path.open("r", encoding="utf-8") as fh:
        assert not [t for t in tokenize.generate_tokens(fh.readline) if t.type == tokenize.OP and t.string == ";"]

    # 3. Strangler telemetry on /api/v1/prokaryote/status + incremental P95 (< 25 ms under 500 tickets)
    cfg = _settings(tmp_path, db_name="m39_perf.db")
    with TestClient(create_app(cfg)) as client:
        mgr_hdr = _login_headers(client, "mgr_zhang")
        st_res = client.get("/api/v1/prokaryote/status", headers=mgr_hdr)
        assert st_res.status_code == 200
        body = st_res.json()
        assert body["storage_backend"]["dialect"] == "sqlite"
        assert body["plasmid_counts"] == {"builtin": 5, "enterprise": 5, "total": 10}
        assert body["adapter_count"] == 3
        assert body["strangler_migration"]["total_modules"] == 14

    async def _bench_incremental_upsert() -> float:
        rt = await create_arachne_runtime(load_settings(
            _env_file=None,
            enforce_bearer_auth=False,
            vault_storage_dir=tmp_path / "perf_vault",
            sandbox_workspace_dir=tmp_path / "perf_sandbox",
            sqlite_db_url=f"sqlite+aiosqlite:///{tmp_path / 'perf_500.db'}",
            llm_api_key="",
        ))
        try:
            emp_slot = rt.containers.get_profile("emp_chen").slot_id
            for idx in range(500):
                t = WorkTicket(
                    ticket_id=f"TKT_PERF_{idx}",
                    subtree_root_id="root",
                    node_id="NODE_PERF",
                    slot_id=emp_slot,
                    initiator_id="emp_chen",
                    facade_bot="COPILOT",
                    summary=f"历史工单 {idx}",
                    status="OPEN",
                )
                await rt.hot_store.upsert_ticket(t)
            durations_ms: list[float] = []
            for j in range(20):
                t_up = WorkTicket(
                    ticket_id=f"TKT_PERF_INC_{j}",
                    subtree_root_id="root",
                    node_id="NODE_PERF",
                    slot_id=emp_slot,
                    initiator_id="emp_chen",
                    facade_bot="COPILOT",
                    summary=f"增量测试 {j}",
                    status="OPEN",
                )
                t0 = time.perf_counter()
                await rt.hot_store.upsert_ticket(t_up)
                durations_ms.append((time.perf_counter() - t0) * 1000.0)
            durations_ms.sort()
            return durations_ms[int(len(durations_ms) * 0.95) - 1]
        finally:
            await rt.close()

    p95_ms = asyncio.run(_bench_incremental_upsert())
    assert p95_ms < 25.0, f"Incremental upsert P95 {p95_ms:.2f}ms exceeded 25ms"
