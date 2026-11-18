import pytest
from fastapi.testclient import TestClient

from config import load_settings
from main import create_app


@pytest.fixture
def settings(tmp_path):
    return load_settings(
        _env_file=None, llm_api_key="", enforce_bearer_auth=False,
        vault_storage_dir=tmp_path / "vault", sandbox_workspace_dir=tmp_path / "sandbox",
        sqlite_db_url=f"sqlite+aiosqlite:///{tmp_path}/test.db",
    )


@pytest.mark.parametrize(("waiver", "expected"), [
    ("满500元包邮", [8, 0, 0]),
    ("满500元不包邮", [8, 8, 11]),
    ("", [8, 8, 11]),
    ("满500元免基础运费", [8, 0, 3]),
    ("单笔订单满 500 元免收附加运费", [8, 8, 8]),
])
def test_freight_waiver_follows_original_terms(settings, waiver, expected):
    with TestClient(create_app(settings)) as client:
        proposed = client.post("/api/v1/evolution/propose", json={
            "proposer_id": "emp_chen",
            "natural_instruction": f"首重 2 公斤内统一收 8 元；超重每公斤加 3 元；{waiver}",
        })
        assert proposed.status_code == 200, proposed.text
        report = proposed.json()["arena_report"]
        assert report["match_rate"] == 1
        assert report["candidate_status"] == "CANDIDATE"
        boss_login = client.post(
            "/api/v1/auth/login", json={"username": "boss_lin", "password": "123456"}
        )
        assert boss_login.status_code == 200, boss_login.text
        reviewed = client.post(
            f"/api/v1/evolution/candidates/{report['proposal_id']}/publish",
            headers={"Authorization": f"Bearer {boss_login.json()['token']}"},
            json={
                "approved_source_hash": report["source_hash"],
                "independent_samples": [
                    {"input_payload": {"weight_kg": weight, "order_amount": amount}, "expected_output": fee}
                    for (weight, amount), fee in zip([(2, 400), (2, 500), (3, 600)], expected)
                ],
            },
        )
        assert reviewed.status_code == 200, reviewed.text
        assert reviewed.json()["status"] == "ACTIVE"
        assert [sample["actual_output"]["result"] for sample in reviewed.json()["validation"]["samples"]] == expected


@pytest.mark.parametrize("rule", [
    "首重2公斤，续重每公斤3元",
    "首重2公斤内8元，满500元包邮",
    "首重2公斤内8元，续重每公斤3元，满500元包邮，偏远地区另计",
    "首重2公斤内8元，续重每公斤3元，未满500元包邮",
    "首重2公斤内8元，续重每公斤3元，另有包装价格7元",
    "首重2公斤内8元，续重每公斤3元，满300元包邮，满500元不包邮",
    "请制作服务费核算工具",
    "阶梯价：达到要求后打折",
    "每月累计采购批量折扣：满20件享9折",
    "制造计费：工程开机费50元，DIP焊点0.09元",
])
def test_incomplete_or_ambiguous_terms_do_not_mint_candidate(settings, rule):
    with TestClient(create_app(settings)) as client:
        response = client.post("/api/v1/evolution/propose", json={
            "proposer_id": "emp_chen", "natural_instruction": rule,
        })
        assert response.status_code == 422, response.text
        assert "待" in response.json()["detail"]
        assert not client.app.state.runtime.arena.list_reports()
        assert not list(settings.sandbox_workspace_dir.glob("skill_prop_*.py"))
