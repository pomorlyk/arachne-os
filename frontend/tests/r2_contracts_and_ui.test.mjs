/**
 * Round 2 回归单测：前端弹窗与能力中心 UI 修复验证
 * 覆盖：R2-ISSUE-02/07/03/06/08/12
 */
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const entry = path.join(root, ".tmp_r2_modals_entry.ts");
const bundle = path.join(root, ".tmp_r2_modals_bundle.mjs");

fs.writeFileSync(
  entry,
  `export * from "./src/api";
export * from "./src/components/AutonomousCommandStudioModal";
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

const api = await import(pathToFileURL(bundle).href);
const originalFetch = globalThis.fetch;

test.after(() => {
  globalThis.fetch = originalFetch;
  if (api.setStoredAuthToken) api.setStoredAuthToken(null);
  try { fs.unlinkSync(entry); } catch {}
  try { fs.unlinkSync(bundle); } catch {}
});

test.afterEach(() => {
  globalThis.fetch = originalFetch;
  if (api.setStoredAuthToken) api.setStoredAuthToken(null);
});

// R2-ISSUE-07: preset_id === "" 时 apiComposeSkillPipeline 必须抛错
test("R2-ISSUE-07: apiComposeSkillPipeline 拦截 preset_id 为空", async () => {
  globalThis.fetch = async () => new Response(JSON.stringify({}), { status: 200 });
  if (api.setStoredAuthToken) api.setStoredAuthToken("tok");
  await assert.rejects(
    () => api.apiComposeSkillPipeline({
      preset_id: "",
      pipeline_title: "test",
      source_skill_ball_ids: [],
      target_slot_id: "S1",
      test_payload: {},
    }),
    /请明确选择预置模型/
  );
});

// R2-ISSUE-07: custom_dynamic_chain 是有效 preset_id，不应被拦截
test("R2-ISSUE-07: custom_dynamic_chain 是允许的 preset_id", async () => {
  const mockPipeline = {
    pipeline_id: "pipe_cdc_1",
    pipeline_title: "自由串联",
    master_ball_id: "ball_1",
    source_skill_ball_ids: ["b1", "b2"],
    summary: "候选流水线已生成",
  };
  globalThis.fetch = async () => new Response(JSON.stringify(mockPipeline), { status: 200 });
  if (api.setStoredAuthToken) api.setStoredAuthToken("tok");
  const res = await api.apiComposeSkillPipeline({
    preset_id: "custom_dynamic_chain",
    pipeline_title: "自由串联自定义工具链路",
    source_skill_ball_ids: ["b1", "b2"],
    target_slot_id: "S1",
    test_payload: {},
  });
  assert.equal(res.pipeline_id, "pipe_cdc_1");
});

// R2-ISSUE-02: wargame ruin_probability 兼容多个字段名
test("R2-ISSUE-02: normalizeWargameResponse 兼容 redline_breach_probability", async () => {
  const mockRaw = {
    simulation_id: "sim_001",
    scenario_title: "尾部风险",
    horizon_days: 60,
    monte_carlo_paths: 50,
    survival_score: 85,
    cashflow_distribution: {
      p10_cny: -1000,
      p50_cny: 500,
      p90_cny: 2000,
      max_drawdown_cny: -3000,
      redline_breach_probability: 0.12,  // 兼容字段
    },
    defense_timeline: [],
    forged_defensive_balls: [],
  };
  globalThis.fetch = async () => new Response(JSON.stringify(mockRaw), { status: 200 });
  if (api.setStoredAuthToken) api.setStoredAuthToken("tok");
  const res = await api.apiRunWargameSimulation({
    scenario_id_or_custom: "CUSTOM",
    custom_title: "尾部风险",
    custom_description: "test",
    horizon_days: 60,
    monte_carlo_paths: 50,
    auto_forge_defensive_balls: false,
  });
  assert.equal(
    Number.isFinite(res.cashflow_distribution.ruin_probability),
    true,
    "ruin_probability 应从 redline_breach_probability 兼容读取"
  );
  assert.equal(res.cashflow_distribution.ruin_probability, 0.12);
});

// R2-ISSUE-02: 记忆水晶 insight 兼容 summary/tacit_rule 字段
test("R2-ISSUE-02: apiFetchMemoryCrystals 返回空列表时不崩溃", async () => {
  globalThis.fetch = async () => new Response(JSON.stringify([]), { status: 200 });
  if (api.setStoredAuthToken) api.setStoredAuthToken("tok");
  const list = await api.apiFetchMemoryCrystals("S1");
  assert.deepEqual(list, []);
});

// R2-ISSUE-02: handoverSlotOccupant 单对象调用格式（via handover preview）
test("R2-ISSUE-02: apiExecuteZeroLossHandover 返回结构符合 ZeroLossHandoverResponse", async () => {
  globalThis.fetch = async () => new Response(JSON.stringify([
    { crystal_id: "cr_1", slot_id: "S1", slot_name: "销售岗", title: "订单规范", insight: "来自 insight", confidence: 0.9 }
  ]), { status: 200 });
  if (api.setStoredAuthToken) api.setStoredAuthToken("tok");
  const res = await api.apiExecuteZeroLossHandover({
    slot_id: "S1",
    new_occupant_name: "新员工",
    handover_mode: "PREVIEW_ONLY",
  });
  assert.ok(res.handover_id, "handover_id 应存在");
  assert.ok(Array.isArray(res.onboarding_quiz), "onboarding_quiz 应为数组");
  assert.equal(res.slot_id, "S1");
});

// R2-ISSUE-07: 确认 拟发布目标工位、创建候选模型（不挂载、不发布）、来源引用 文案完整保留
test("R2-ISSUE-07: AutonomousCommandStudioModal 保留诚实契约文案", () => {
  const src = fs.readFileSync(
    path.join(root, "src/components/AutonomousCommandStudioModal.tsx"),
    "utf-8"
  );
  assert.ok(
    src.includes("拟发布目标工位"),
    "拟发布目标工位 文案必须保留"
  );
  assert.ok(
    src.includes("创建候选模型（不挂载、不发布）"),
    "创建候选模型（不挂载、不发布）文案必须保留"
  );
  assert.ok(
    src.includes("来源引用不代表实际执行来源技能代码"),
    "来源引用不代表实际执行来源技能代码 文案必须保留"
  );
  assert.ok(
    src.includes("custom_dynamic_chain"),
    "custom_dynamic_chain 选项必须存在"
  );
  // 禁止出现的文案
  assert.ok(
    !src.includes("并实弹联立求解"),
    "禁止出现 并实弹联立求解"
  );
  assert.ok(
    !src.includes("Pipeline Ready"),
    "禁止出现 Pipeline Ready"
  );
  assert.ok(
    !src.includes("合成后挂载工位"),
    "禁止出现 合成后挂载工位"
  );
});

// R2-ISSUE-03: CapabilityCenterView 自审防护文本存在
test("R2-ISSUE-03: CapabilityCenterView 包含自审防护提示文案", () => {
  const src = fs.readFileSync(
    path.join(root, "src/components/CapabilityCenterView.tsx"),
    "utf-8"
  );
  assert.ok(
    src.includes("发起人本人不可自审"),
    "自审防护提示必须存在"
  );
  assert.ok(
    src.includes("independent_approval"),
    "independent_approval 参数必须传递"
  );
  assert.ok(
    src.includes("independent_samples"),
    "SKILL 候选复核时 independent_samples 必须传递"
  );
});

// R2-ISSUE-12: LoginGateView 密码条件修正
test("R2-ISSUE-12: LoginGateView 仅当 has_password === false 时拦截", () => {
  const src = fs.readFileSync(
    path.join(root, "src/components/LoginGateView.tsx"),
    "utf-8"
  );
  assert.ok(
    src.includes("acc.has_password === false"),
    "必须只检查 has_password === false"
  );
  assert.ok(
    !src.includes("|| provisioningRequired"),
    "不应再包含 || provisioningRequired 条件"
  );
  assert.ok(
    src.includes("经营后台 → 岗位概览"),
    "配密路径应为 经营后台 → 岗位概览"
  );
});

// R2-ISSUE-08: EnterpriseIngestSnapshotModal sandbox passed 条件
test("R2-ISSUE-08: EnterpriseIngestSnapshotModal 检查 passed === true", () => {
  const src = fs.readFileSync(
    path.join(root, "src/components/EnterpriseIngestSnapshotModal.tsx"),
    "utf-8"
  );
  assert.ok(
    src.includes("passed === true"),
    "必须明确检查 sandbox_verification.passed === true"
  );
  assert.ok(
    src.includes("经营后台 → 岗位概览"),
    "配密路径应为 经营后台 → 岗位概览"
  );
});

// R2-ISSUE-06: SwarmWarRoomModal 结构化字段
test("R2-ISSUE-06: SwarmWarRoomModal 支持 reasoning_summary 与 sandbox_output", () => {
  const src = fs.readFileSync(
    path.join(root, "src/components/SwarmWarRoomModal.tsx"),
    "utf-8"
  );
  assert.ok(src.includes("reasoning_summary"), "dag_nodes 应读取 reasoning_summary");
  assert.ok(src.includes("sandbox_output"), "skill_executions 应读取 sandbox_output");
  assert.ok(src.includes("involved_departments"), "normalizeMissionPresets 应读取 involved_departments");
  assert.ok(src.includes("proposer_cited_balls"), "Tab2 引用应读取 proposer_cited_balls");
  assert.ok(src.includes("reviewer_cited_balls"), "Tab2 引用应读取 reviewer_cited_balls");
  assert.ok(src.includes("mandatory_guardrails"), "final_verdict 约束条件应读取 mandatory_guardrails");
  assert.ok(src.includes("concession_or_demand"), "debate_transcript 应读取 concession_or_demand");
  assert.ok(!src.includes("JSON.stringify(turn)"), "debate_transcript 禁止裸打 JSON.stringify(turn)");
});

// R2-ISSUE-02: preset_id 拦截 - 完整错误消息 (R1 契约继承)
test("R2 继承 R1 契约: apiComposeSkillPipeline preset_id 空值报错", async () => {
  globalThis.fetch = async () => new Response(JSON.stringify({}), { status: 200 });
  if (api.setStoredAuthToken) api.setStoredAuthToken("tok2");
  await assert.rejects(
    () => api.apiComposeSkillPipeline({
      preset_id: "   ",
      pipeline_title: "X",
      source_skill_ball_ids: [],
      target_slot_id: "S2",
      test_payload: {},
    }),
    /请明确选择预置模型/
  );
});
