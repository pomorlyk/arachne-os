from __future__ import annotations

from types import SimpleNamespace
from pathlib import Path

from fastapi.testclient import TestClient

from config import load_settings
from main import create_app


def _make_strict_app(tmp_path: Path, name: str = "m36_strict"):
    settings = load_settings(
        _env_file=None,
        llm_api_key="",
        enforce_bearer_auth=True,
        bootstrap_password="M36Strict#2026",
        sqlite_db_url=f"sqlite+aiosqlite:///{(tmp_path / f'{name}.db').as_posix()}",
        vault_storage_dir=tmp_path / f"{name}_vault",
        sandbox_workspace_dir=tmp_path / f"{name}_sandbox",
        connector_hmac_secret="m36-global-hmac-secret",
    )
    return create_app(settings)


def _login(client: TestClient, username: str, password: str = "M36Strict#2026") -> dict[str, str]:
    res = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


def test_m36_llm_config_and_probe_rbac(tmp_path: Path) -> None:
    app = _make_strict_app(tmp_path, "rbac")
    with TestClient(app) as client:
        # Unauthenticated calls must fail with 401
        assert client.get("/api/v1/llm/config").status_code == 401
        assert client.post("/api/v1/llm/config", json={"mode": "DETERMINISTIC"}).status_code == 401
        assert client.post("/api/v1/llm/probe", json={"mode": "DETERMINISTIC"}).status_code == 401

        # Non-executive roles must be rejected with 403
        for uid in ("emp_chen", "leader_li", "fin_wang"):
            hdrs = _login(client, uid)
            assert client.get("/api/v1/llm/config", headers=hdrs).status_code == 403
            assert (
                client.post(
                    "/api/v1/llm/config",
                    headers=hdrs,
                    json={"mode": "LIVE", "provider": "ollama", "base_url": "http://127.0.0.1:11434/v1"},
                ).status_code
                == 403
            )
            assert client.post("/api/v1/llm/probe", headers=hdrs, json={"mode": "DETERMINISTIC"}).status_code == 403

        # Manager and Boss can read config and inspect all 5 presets
        for uid in ("mgr_zhang", "boss_lin"):
            hdrs = _login(client, uid)
            res = client.get("/api/v1/llm/config", headers=hdrs)
            assert res.status_code == 200, res.text
            body = res.json()
            assert body["mode"] == "DETERMINISTIC"
            assert body["live_enabled"] is False
            assert body["has_api_key"] is False
            assert len(body["presets"]) == 5


def test_m36_llm_hot_swap_secret_masking_and_persistence_isolation(tmp_path: Path) -> None:
    app = _make_strict_app(tmp_path, "hotswap")
    secret_cloud_key = "sk-live-secret-abcdef123456"
    with TestClient(app) as client:
        boss_hdrs = _login(client, "boss_lin")
        rt = app.state.runtime

        # Hot-swap to LIVE DeepSeek without restarting server
        res_live = client.post(
            "/api/v1/llm/config",
            headers=boss_hdrs,
            json={
                "mode": "LIVE",
                "provider": "deepseek",
                "api_key": secret_cloud_key,
                "base_url": "https://api.deepseek.com/v1/",
                "model_l2_fast": "deepseek-chat",
                "model_l3_reasoner": "deepseek-reasoner",
            },
        )
        assert res_live.status_code == 200, res_live.text
        live_body = res_live.json()
        assert live_body["mode"] == "LIVE"
        assert live_body["live_enabled"] is True
        assert live_body["provider_hint"] == "deepseek"
        assert live_body["base_url"] == "https://api.deepseek.com/v1"
        assert live_body["has_api_key"] is True
        assert secret_cloud_key not in json_dump(live_body)
        assert live_body["masked_api_key"].startswith("sk-l") and live_body["masked_api_key"].endswith("3456")

        # Runtime gateway & health endpoint reflect hot-swap immediately without exposing key
        assert rt.llm_gateway.is_live_mode is True
        health = client.get("/api/v1/system/health").json()
        assert health["llm_gateway"]["live_enabled"] is True
        assert health["llm_gateway"]["mode"] == "LIVE_CLOUD_HYBRID"
        assert secret_cloud_key not in json_dump(health)

        # Ensure SimulationWorkspace clone still enforces llm_api_key="" offline isolation
        sim_step = client.post("/api/v1/simulation/step", headers=boss_hdrs)
        assert sim_step.status_code == 200, sim_step.text
        assert rt.simulation_runtime is not None
        assert rt.simulation_runtime.settings.llm_api_key == ""
        assert rt.simulation_runtime.llm_gateway.is_live_mode is False

        # Runtime transaction journal & WORM vault must never store raw API keys
        tx_journal = Path(rt.settings.sandbox_workspace_dir) / "runtime_transaction.json"
        assert not tx_journal.exists()
        assert secret_cloud_key not in rt.vault.ledger_path.read_text(encoding="utf-8")

        # Switching to local Ollama must NOT leak previous cloud sk-... key
        res_ollama = client.post(
            "/api/v1/llm/config",
            headers=boss_hdrs,
            json={
                "mode": "LIVE",
                "provider": "ollama",
                "base_url": "http://127.0.0.1:11434/v1",
                "model_l2_fast": "qwen2.5:7b",
                "model_l3_reasoner": "qwen2.5:14b",
            },
        )
        assert res_ollama.status_code == 200, res_ollama.text
        assert res_ollama.json()["provider_hint"] == "ollama"
        assert res_ollama.json()["masked_api_key"] == "ollama-local"

        # Switching back to cloud OpenAI without key must reject reusing "ollama-local"
        res_no_key = client.post(
            "/api/v1/llm/config",
            headers=boss_hdrs,
            json={
                "mode": "LIVE",
                "provider": "openai",
                "base_url": "https://api.openai.com/v1",
                "keep_existing_key": True,
            },
        )
        assert res_no_key.status_code == 422

        # Switch back to zero-config DETERMINISTIC mode cleanly
        res_det = client.post(
            "/api/v1/llm/config",
            headers=boss_hdrs,
            json={"mode": "DETERMINISTIC", "provider": "local_deterministic"},
        )
        assert res_det.status_code == 200, res_det.text
        assert res_det.json()["live_enabled"] is False
        assert res_det.json()["has_api_key"] is False
        assert rt.llm_gateway.is_live_mode is False


def test_m36_llm_ssrf_guard_and_probe_safety(tmp_path: Path, monkeypatch) -> None:
    app = _make_strict_app(tmp_path, "ssrf")
    with TestClient(app) as client:
        boss_hdrs = _login(client, "boss_lin")

        blocked_urls = [
            "http://127.0.0.1:8000/v1",
            "http://169.254.169.254/latest/meta-data",
            "http://192.168.1.10:11434/v1",
            "https://127.0.0.1/v1",
            "https://10.0.0.5/v1",
            "https://api.deepseek.com/v1?secret=1",
            "https://user:pass@api.deepseek.com/v1",
        ]
        for bad_url in blocked_urls:
            r_cfg = client.post(
                "/api/v1/llm/config",
                headers=boss_hdrs,
                json={"mode": "LIVE", "api_key": "sk-test-valid-len", "base_url": bad_url},
            )
            assert r_cfg.status_code == 422, f"Expected 422 for {bad_url}, got {r_cfg.status_code}"
            r_prb = client.post(
                "/api/v1/llm/probe",
                headers=boss_hdrs,
                json={"mode": "LIVE", "api_key": "sk-test-valid-len", "base_url": bad_url},
            )
            assert r_prb.status_code == 422, f"Expected 422 probe for {bad_url}"

        # Deterministic probe works out-of-the-box with zero external access
        ok_det = client.post(
            "/api/v1/llm/probe",
            headers=boss_hdrs,
            json={"mode": "DETERMINISTIC", "provider": "local_deterministic"},
        )
        assert ok_det.status_code == 200, ok_det.text
        assert ok_det.json()["ok"] is True
        assert ok_det.json()["mode"] == "DETERMINISTIC_NEURAL_ENGINE"

        # Mock AsyncOpenAI probe failure containing secret & query to verify scrubbing and HTTP 200 safe return
        import openai

        class _FakeCompletions:
            async def create(self, **kwargs):
                raise RuntimeError("Upstream 401 invalid sk-secret-abc12345 at https://api.deepseek.com/v1?token=leak")

        class _FakeClient:
            def __init__(self, **kwargs):
                self.chat = SimpleNamespace(completions=_FakeCompletions())

            async def close(self):
                return None

        monkeypatch.setattr(openai, "AsyncOpenAI", _FakeClient)
        fail_probe = client.post(
            "/api/v1/llm/probe",
            headers=boss_hdrs,
            json={
                "mode": "LIVE",
                "provider": "deepseek",
                "api_key": "sk-secret-abc12345",
                "base_url": "https://api.deepseek.com/v1",
                "model_l2_fast": "deepseek-chat",
            },
        )
        assert fail_probe.status_code == 200, fail_probe.text
        probe_data = fail_probe.json()
        assert probe_data["ok"] is False
        assert "sk-secret-abc12345" not in probe_data["message"]
        assert "token=leak" not in probe_data["message"]
        assert "sk-***" in probe_data["message"]


def test_m36_load_settings_env_auto_detection(monkeypatch) -> None:
    for key in (
        "LLM_API_KEY",
        "DEEPSEEK_API_KEY",
        "OPENAI_API_KEY",
        "LLM_BASE_URL",
        "LLM_MODEL_L2_FAST",
        "LLM_MODEL_L3_REASONER",
        "ARACHNE_ALLOW_KEYCHAIN_LLM_KEY",
    ):
        monkeypatch.delenv(key, raising=False)

    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-ds-auto-998877")
    s_ds = load_settings(_env_file=None)
    assert s_ds.llm_api_key == "sk-ds-auto-998877"
    assert s_ds.llm_base_url == "https://api.deepseek.com/v1"

    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-oa-auto-556677")
    s_oa = load_settings(_env_file=None)
    assert s_oa.llm_api_key == "sk-oa-auto-556677"
    assert s_oa.llm_base_url == "https://api.openai.com/v1"
    assert s_oa.llm_model_l2_fast == "gpt-4o-mini"
    assert s_oa.llm_model_l3_reasoner == "gpt-4o"


def json_dump(data: object) -> str:
    import json

    return json.dumps(data, ensure_ascii=False)
