/**
 * M36 回归单测：AI 开箱即用快连弹窗、API 契约、界面精简（渐进式披露）与文档清理验收
 */
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const repoRoot = path.resolve(root, "..");
const entry = path.join(root, ".tmp_m36_entry.ts");
const bundle = path.join(root, ".tmp_m36_bundle.mjs");

fs.writeFileSync(
  entry,
  `export * from "./src/api";
export * from "./src/components/AIEngineQuickConnectModal";
export { renderToStaticMarkup } from "react-dom/server";
export { createElement } from "react";`
);

execFileSync(
  path.join(root, "node_modules/.bin/esbuild"),
  [
    entry,
    "--bundle",
    "--platform=node",
    "--format=esm",
    "--external:react",
    "--external:react-dom",
    "--loader:.css=empty",
    `--banner:js=import { createRequire } from 'node:module'; const require = createRequire(import.meta.url);`,
    `--outfile=${bundle}`,
    '--define:import.meta.env={"VITE_API_BASE_URL":"https://enterprise.example"}',
  ],
  { stdio: "pipe" }
);

const mod = await import(pathToFileURL(bundle).href);
const originalFetch = globalThis.fetch;

test.after(() => {
  globalThis.fetch = originalFetch;
  if (mod.setStoredAuthToken) mod.setStoredAuthToken(null);
  try { fs.unlinkSync(entry); } catch {}
  try { fs.unlinkSync(bundle); } catch {}
});

test.afterEach(() => {
  globalThis.fetch = originalFetch;
  if (mod.setStoredAuthToken) mod.setStoredAuthToken(null);
});

test("M36: LLM config and probe API helpers send Bearer headers and expected payloads", async () => {
  const calls = [];
  globalThis.fetch = async (url, init = {}) => {
    calls.push({ url: String(url), init });
    if (String(url).endsWith("/api/v1/llm/probe")) {
      return new Response(
        JSON.stringify({ ok: true, mode: "DETERMINISTIC_NEURAL_ENGINE", latency_ms: 1.2, model: "Local", message: "ok" }),
        { status: 200 }
      );
    }
    return new Response(
      JSON.stringify({
        mode: "DETERMINISTIC",
        live_enabled: false,
        provider_hint: "local_deterministic",
        base_url: "https://api.deepseek.com/v1",
        model_l2_fast: "deepseek-chat",
        model_l3_reasoner: "deepseek-reasoner",
        has_api_key: false,
        masked_api_key: "",
        presets: [],
      }),
      { status: 200 }
    );
  };

  mod.setStoredAuthToken("boss-m36-token");
  await mod.fetchLLMConfig();
  await mod.updateLLMConfig({
    mode: "LIVE",
    provider: "deepseek",
    api_key: "sk-unit-test-1234",
    base_url: "https://api.deepseek.com/v1",
  });
  const probeRes = await mod.probeLLMConnection({ mode: "DETERMINISTIC", provider: "local_deterministic" });

  assert.equal(calls.length, 3);
  assert.match(calls[0].url, /\/api\/v1\/llm\/config$/);
  assert.match(calls[1].url, /\/api\/v1\/llm\/config$/);
  assert.match(calls[2].url, /\/api\/v1\/llm\/probe$/);
  for (const call of calls) {
    assert.equal(call.init.headers.Authorization, "Bearer boss-m36-token");
  }
  assert.equal(JSON.parse(calls[1].init.body).provider, "deepseek");
  assert.equal(probeRes.ok, true);
});

test("M36: AIEngineQuickConnectModal renders 5 quickstart presets when open and empty when closed", () => {
  const closedHtml = mod.renderToStaticMarkup(
    mod.createElement(mod.AIEngineQuickConnectModal, {
      open: false,
      onClose: () => {},
      onConfigUpdated: async () => {},
      onToast: () => {},
    })
  );
  assert.equal(closedHtml, "");

  const openHtml = mod.renderToStaticMarkup(
    mod.createElement(mod.AIEngineQuickConnectModal, {
      open: true,
      onClose: () => {},
      onConfigUpdated: async () => {},
      onToast: () => {},
    })
  );
  for (const label of [
    "零配置内置引擎（开箱即用）",
    "DeepSeek 官方",
    "OpenAI 兼容",
    "阿里云百炼（通义千问）",
    "本地 Ollama（免云端 Key）",
    "测试连接",
    "保存并立即生效",
  ]) {
    assert.ok(openHtml.includes(label), `Missing expected text: ${label}`);
  }
});

test("M36: App progressive disclosure hides idle timeline and LoginGateView focuses password input", () => {
  const appSrc = fs.readFileSync(path.join(root, "src/App.tsx"), "utf-8");
  assert.ok(appSrc.includes("shouldShowSimTimeline"), "App 应按运行态或手动切换渐进显示全天演练时间轴");
  assert.ok(appSrc.includes("AI 引擎 · 开箱即用"), "App 顶栏应提供 AI 引擎快捷入口");

  const loginSrc = fs.readFileSync(path.join(root, "src/components/LoginGateView.tsx"), "utf-8");
  assert.ok(loginSrc.includes("passwordInputRef"), "LoginGateView 选卡后应自动聚焦密码框");
});

test("M36: Repo doc cleanup removed obsolete junk specs and keeps streamlined 5 docs + start.sh", () => {
  for (const requiredFile of [
    "README.md",
    "AGENTS.md",
    "ARACHNE_OS_MASTER_DESIGN_BIBLE.md",
    "ANTI_LAZY_GATES.md",
    "NEXT_STAGE_PRODUCTION_RELAY_SPEC.md",
    "start.sh",
  ]) {
    assert.equal(
      fs.existsSync(path.join(repoRoot, requiredFile)),
      true,
      `Missing expected root deliverable: ${requiredFile}`
    );
  }

  for (const obsoleteFile of [
    "ARCHITECTURE_AUDIT_REPORT_V3.md",
    "ARCHITECTURE_SPEC.md",
    "OVERNIGHT_MASTER_PLAN.md",
    "PARTITION_MAP.md",
    "PRODUCTION_UPGRADE_TASK_SPEC.md",
    "PROTOCOLS_AND_PROMPTS.md",
    "ROADMAP.md",
    "TASKS.md",
  ]) {
    assert.equal(
      fs.existsSync(path.join(repoRoot, obsoleteFile)),
      false,
      `Obsolete document still present: ${obsoleteFile}`
    );
  }
});
